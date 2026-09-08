"""
会话管理：游客多轮对话历史存储（SQLite 持久化，带 TTL）
持久化后重启/uvicorn 重载不再丢失多轮上下文（游客 sessionId 由前端 localStorage 保持）。
"""
import sqlite3
import time
import uuid
from datetime import datetime
from pathlib import Path

from config import Config

# 会话 TTL（秒）：超过 1 小时未活跃自动清理
SESSION_TTL = 3600
# 最多保留的对话轮数（防止上下文过长）
MAX_TURNS = 3

_DB_PATH = Path(Config.CUSTOM_DOMAINS_FILE).parent / "sessions.db"


def _conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS session_turns (
            session_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            ts REAL NOT NULL
        )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sess ON session_turns(session_id, seq)")
    conn.commit()
    return conn


def new_session_id() -> str:
    """创建新会话 ID"""
    return uuid.uuid4().hex[:16]


def _format_assistant(sql: str, meta: dict | None) -> str:
    """assistant 历史条目：SQL + 结果概要（列名/行数/意图，供追问指代理解）"""
    parts = [f"SQL: {sql}"] if sql else []
    if meta:
        cols = meta.get("columns") or []
        rows = meta.get("row_count")
        intent = meta.get("intent")
        if rows is not None:
            parts.append(f"结果: {rows} 行" + (f"（列: {', '.join(cols[:8])}）" if cols else ""))
        if intent:
            parts.append(f"意图: {intent}")
    return "\n".join(parts) if parts else "SQL:"


def add_turn(session_id: str, question: str, sql: str,
             meta: dict | None = None) -> None:
    """记录一轮对话（问题 + SQL + 结果元信息），持久化并截断到最近 MAX_TURNS 轮"""
    now = time.time()
    conn = _conn()
    try:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM session_turns WHERE session_id = ?",
            (session_id,)).fetchone()
        seq = row[0] + 1
        conn.execute(
            "INSERT INTO session_turns (session_id, seq, role, content, ts) VALUES (?,?,?,?,?)",
            (session_id, seq, "user", question, now))
        content = _format_assistant(sql, meta)
        if content:
            conn.execute(
                "INSERT INTO session_turns (session_id, seq, role, content, ts) VALUES (?,?,?,?,?)",
                (session_id, seq + 1, "assistant", content, now))
            seq += 1
        # 截断：仅保留最近 MAX_TURNS*2 条（seq > max_seq - 保留数）
        keep = MAX_TURNS * 2
        conn.execute(
            "DELETE FROM session_turns WHERE session_id = ? AND seq < "
            "(SELECT COALESCE(MAX(seq), 0) - ? + 1 FROM session_turns WHERE session_id = ?)",
            (session_id, keep, session_id))
        conn.commit()
    finally:
        conn.close()


def get_history(session_id: str) -> list[dict]:
    """获取会话历史（LLM 消息格式，最多最近 MAX_TURNS 轮）；过期则视为无历史"""
    _cleanup()
    conn = _conn()
    try:
        rows = conn.execute(
            "SELECT role, content, ts FROM session_turns WHERE session_id = ? "
            "ORDER BY seq DESC LIMIT ?",
            (session_id, MAX_TURNS * 2)).fetchall()
    finally:
        conn.close()
    rows = list(reversed(rows))
    if rows and time.time() - rows[-1][2] > SESSION_TTL:
        return []
    return [{"role": r, "content": c} for r, c, _ in rows]


def clear_session(session_id: str) -> None:
    """清空会话"""
    conn = _conn()
    try:
        conn.execute("DELETE FROM session_turns WHERE session_id = ?", (session_id,))
        conn.commit()
    finally:
        conn.close()


def _cleanup() -> None:
    """清理过期会话（整会话最后活动超 TTL 即删除）"""
    now = time.time()
    conn = _conn()
    try:
        conn.execute(
            "DELETE FROM session_turns WHERE session_id IN ("
            "SELECT session_id FROM session_turns GROUP BY session_id "
            "HAVING MAX(ts) < ?)", (now - SESSION_TTL,))
        conn.commit()
    except Exception:
        pass
    finally:
        conn.close()
