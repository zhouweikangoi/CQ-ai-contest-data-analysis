"""
用户认证核心：users.db 管理（注册/登录/token/会话持久化）

存储：backend/data/users.db（SQLite，WAL 模式）
表：
- users:          id, username UNIQUE, password_hash, salt, created_at
- tokens:         token, user_id, created_at
- conversations:  id, user_id, title, domain, created_at, updated_at
- messages:       id, conversation_id, role, question, sql, columns, rows, row_count, chart, error, created_at

安全：PBKDF2-SHA256 加盐哈希（标准库），token 随机 32 字节
"""
import hashlib
import json
import secrets
import sqlite3
import time

from config import Config

# PBKDF2 迭代次数
PBKDF2_ITERATIONS = 100_000


# ─── 数据库初始化 ─────────────────────────────────────────────

def _get_conn() -> sqlite3.Connection:
    """获取 users.db 连接（自动建表）"""
    db_path = Config.USERS_DB_PATH
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    # WAL 模式：读写并发更稳
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    _init_schema(conn)
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    """初始化表结构（幂等）"""
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS tokens (
        token TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id)
    );
    CREATE TABLE IF NOT EXISTS conversations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        domain TEXT NOT NULL DEFAULT 'finance',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id INTEGER NOT NULL,
        role TEXT NOT NULL,
        question TEXT,
        sql TEXT,
        columns TEXT,
        rows TEXT,
        row_count INTEGER DEFAULT 0,
        chart TEXT,
        error TEXT,
        summary TEXT,
        options TEXT,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_tokens_user ON tokens(user_id);
    CREATE INDEX IF NOT EXISTS idx_conv_user ON conversations(user_id, updated_at);
    CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conversation_id);
    """)
    _migrate_messages(conn)


def _migrate_messages(conn: sqlite3.Connection) -> None:
    """旧库升级：messages 表补充 summary/options 列（幂等）"""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(messages)")}
    if "summary" not in cols:
        conn.execute("ALTER TABLE messages ADD COLUMN summary TEXT")
    if "options" not in cols:
        conn.execute("ALTER TABLE messages ADD COLUMN options TEXT")
    conn.commit()


# ─── 密码哈希 ─────────────────────────────────────────────────

def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    """PBKDF2-SHA256 加盐哈希，返回 (hash, salt)"""
    if salt is None:
        salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return digest.hex(), salt


def verify_password(password: str, salt: str, expected_hash: str) -> bool:
    """校验密码"""
    digest, _ = hash_password(password, salt)
    return secrets.compare_digest(digest, expected_hash)


# ─── 用户操作 ─────────────────────────────────────────────────

def register_user(username: str, password: str) -> dict | None:
    """注册用户，成功返回用户 dict，用户名重复返回 None"""
    conn = _get_conn()
    try:
        exists = conn.execute(
            "SELECT 1 FROM users WHERE username = ?", (username,)
        ).fetchone()
        if exists:
            return None
        password_hash, salt = hash_password(password)
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        cursor = conn.execute(
            "INSERT INTO users (username, password_hash, salt, created_at) VALUES (?, ?, ?, ?)",
            (username, password_hash, salt, now),
        )
        conn.commit()
        return {"id": cursor.lastrowid, "username": username, "created_at": now}
    finally:
        conn.close()


def login_user(username: str, password: str) -> dict | None:
    """登录校验，成功返回用户 dict"""
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        if not row:
            return None
        if not verify_password(password, row["salt"], row["password_hash"]):
            return None
        return {"id": row["id"], "username": row["username"], "created_at": row["created_at"]}
    finally:
        conn.close()


# ─── Token 管理 ───────────────────────────────────────────────

def create_token(user_id: int) -> str:
    """为用户创建 token"""
    token = secrets.token_hex(32)
    conn = _get_conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO tokens (token, user_id, created_at) VALUES (?, ?, ?)",
            (token, user_id, now),
        )
        conn.commit()
        return token
    finally:
        conn.close()


def get_user_by_token(token: str) -> dict | None:
    """通过 token 获取用户（校验有效期）"""
    if not token:
        return None
    conn = _get_conn()
    try:
        row = conn.execute(
            """SELECT u.id, u.username, u.created_at, t.created_at AS token_time
               FROM tokens t JOIN users u ON t.user_id = u.id
               WHERE t.token = ?""",
            (token,),
        ).fetchone()
        if not row:
            return None
        # token 过期检查
        token_ts = time.mktime(time.strptime(row["token_time"], "%Y-%m-%d %H:%M:%S"))
        if time.time() - token_ts > Config.TOKEN_TTL_SECONDS:
            conn.execute("DELETE FROM tokens WHERE token = ?", (token,))
            conn.commit()
            return None
        return {"id": row["id"], "username": row["username"], "created_at": row["created_at"]}
    finally:
        conn.close()


def revoke_token(token: str) -> None:
    """注销 token（登出）"""
    conn = _get_conn()
    try:
        conn.execute("DELETE FROM tokens WHERE token = ?", (token,))
        conn.commit()
    finally:
        conn.close()


# ─── 会话持久化 ───────────────────────────────────────────────

def create_conversation(user_id: int, domain: str = "finance", title: str = "新会话") -> int:
    """创建会话，返回 conversation_id"""
    conn = _get_conn()
    try:
        # 会话上限检查：超限删除最旧的
        count = conn.execute(
            "SELECT COUNT(*) FROM conversations WHERE user_id = ?", (user_id,)
        ).fetchone()[0]
        if count >= Config.MAX_CONVERSATIONS_PER_USER:
            oldest = conn.execute(
                "SELECT id FROM conversations WHERE user_id = ? ORDER BY updated_at ASC LIMIT 1",
                (user_id,),
            ).fetchone()
            if oldest:
                conn.execute("DELETE FROM messages WHERE conversation_id = ?", (oldest["id"],))
                conn.execute("DELETE FROM conversations WHERE id = ?", (oldest["id"],))

        now = time.strftime("%Y-%m-%d %H:%M:%S")
        cursor = conn.execute(
            "INSERT INTO conversations (user_id, title, domain, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, title, domain, now, now),
        )
        conn.commit()
        return cursor.lastrowid
    finally:
        conn.close()


def update_conversation(conversation_id: int, title: str | None = None, domain: str | None = None) -> None:
    """更新会话（标题/域/时间）"""
    conn = _get_conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if title is not None:
            conn.execute("UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                         (title, now, conversation_id))
        elif domain is not None:
            conn.execute("UPDATE conversations SET domain = ?, updated_at = ? WHERE id = ?",
                         (domain, now, conversation_id))
        else:
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?",
                         (now, conversation_id))
        conn.commit()
    finally:
        conn.close()


def save_message(conversation_id: int, role: str, question: str = "", sql: str = "",
                 columns: list | None = None, rows: list | None = None,
                 row_count: int = 0, chart: dict | None = None, error: str = "",
                 summary: str = "", options: list | None = None) -> None:
    """保存一条消息（结果只存前 50 行摘要）"""
    conn = _get_conn()
    try:
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            """INSERT INTO messages
               (conversation_id, role, question, sql, columns, rows, row_count, chart, error, summary, options, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (conversation_id, role, question, sql,
             json.dumps(columns, ensure_ascii=False) if columns is not None else None,
             json.dumps(rows[:50], ensure_ascii=False) if rows is not None else None,
             row_count,
             json.dumps(chart, ensure_ascii=False) if chart is not None else None,
             error, summary,
             json.dumps(options, ensure_ascii=False) if options is not None else None,
             now),
        )
        # 更新会话时间
        conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
        conn.commit()
    finally:
        conn.close()


def list_conversations(user_id: int, limit: int = 50, offset: int = 0) -> list[dict]:
    """用户会话列表（按更新时间倒序，支持分页）"""
    conn = _get_conn()
    try:
        rows = conn.execute(
            """SELECT c.id, c.title, c.domain, c.created_at, c.updated_at,
                      (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
               FROM conversations c WHERE c.user_id = ?
               ORDER BY c.updated_at DESC
               LIMIT ? OFFSET ?""",
            (user_id, limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_conversation_messages(conversation_id: int, user_id: int) -> list[dict] | None:
    """获取会话消息列表（校验归属），不存在返回 None"""
    conn = _get_conn()
    try:
        conv = conn.execute(
            "SELECT id FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        ).fetchone()
        if not conv:
            return None
        rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC",
            (conversation_id,),
        ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            # JSON 字段反序列化
            for field in ("columns", "rows", "chart", "options"):
                if item.get(field):
                    try:
                        item[field] = json.loads(item[field])
                    except (json.JSONDecodeError, TypeError):
                        item[field] = None
            result.append(item)
        return result
    finally:
        conn.close()


def delete_conversation(conversation_id: int, user_id: int) -> bool:
    """删除会话（级联删消息），返回是否成功"""
    conn = _get_conn()
    try:
        conv = conn.execute(
            "SELECT id FROM conversations WHERE id = ? AND user_id = ?",
            (conversation_id, user_id),
        ).fetchone()
        if not conv:
            return False
        conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        conn.commit()
        return True
    finally:
        conn.close()


# ── 管理员接口 ────────────────────────────────────────────

def admin_list_conversations(limit: int = 100, offset: int = 0, search: str = "") -> list[dict]:
    """管理员：所有会话列表（不限用户）"""
    conn = _get_conn()
    try:
        sql = """SELECT c.id, c.user_id, u.username, c.title, c.domain,
                        c.created_at, c.updated_at,
                        (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS message_count
                 FROM conversations c
                 JOIN users u ON c.user_id = u.id"""
        params: list = []
        if search:
            sql += " WHERE c.title LIKE ? OR u.username LIKE ?"
            params.extend([f"%{search}%", f"%{search}%"])
        sql += " ORDER BY c.updated_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def admin_list_users(limit: int = 100) -> list[dict]:
    """管理员：所有用户列表"""
    conn = _get_conn()
    try:
        rows = conn.execute(
            """SELECT u.id, u.username, u.created_at,
                      (SELECT COUNT(*) FROM conversations c WHERE c.user_id = u.id) AS conv_count
               FROM users u ORDER BY u.created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def admin_get_messages(conversation_id: int) -> list[dict]:
    """管理员：获取会话消息（不校验归属）"""
    conn = _get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC",
            (conversation_id,),
        ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            for field in ("columns", "rows", "chart", "options"):
                if item.get(field):
                    try:
                        item[field] = json.loads(item[field])
                    except (json.JSONDecodeError, TypeError):
                        item[field] = None
            result.append(item)
        return result
    finally:
        conn.close()
