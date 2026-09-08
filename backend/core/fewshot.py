"""
Few-shot 示例管理：从硬编码迁移到 SQLite 配置（data/few_shot.db）
- 运行时按域加载启用示例注入 prompt（可增删启停，无需改代码重发布）
- text2sql 加载：DB 优先；DB 空时回退内置 FEW_SHOT_EXAMPLES（seed 一次即入库）
- 语义校验（供测试/入库把关）：示例 SQL 结构须与 question 语义匹配
  （医生题须含医师过滤；WHERE 枚举值须真实存在于值域）
"""
import re
import sqlite3
from datetime import datetime
from pathlib import Path

_DB_PATH = Path(__file__).parent.parent / "data" / "few_shot.db"

# WHERE 等值字面量（枚举值存在性校验用）
_VALUE_EQ_RE = re.compile(r"([A-Za-z_]\w*)\s*=\s*'([^']+)'")


def _conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(_DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS few_shot (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,
            question TEXT NOT NULL,
            sql TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            note TEXT DEFAULT '',
            created_at TEXT
        )""")
    conn.commit()
    return conn


def list_examples(domain: str | None = None, enabled_only: bool = True) -> list[dict]:
    conn = _conn()
    q = "SELECT id, domain, question, sql, enabled, note FROM few_shot"
    conds, params = [], []
    if domain:
        conds.append("domain = ?")
        params.append(domain)
    if enabled_only:
        conds.append("enabled = 1")
    if conds:
        q += " WHERE " + " AND ".join(conds)
    q += " ORDER BY id"
    try:
        rows = conn.execute(q, params).fetchall()
    finally:
        conn.close()
    return [{"id": r[0], "domain": r[1], "question": r[2], "sql": r[3],
             "enabled": bool(r[4]), "note": r[5]} for r in rows]


def add_example(domain: str, question: str, sql: str, note: str = "") -> dict:
    """入库一条示例：先过语义校验，校验不过默认禁用并在 note 记录原因
    （防运行时新增的示例教坏 LLM——与 seed_from_builtin 行为一致）"""
    probs = validate_example(domain, question, sql) if domain else []
    full_note = note
    if probs:
        full_note = ("; ".join(probs) + ("；" if note else "") + note)[:200]
    enabled = 0 if probs else 1
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO few_shot (domain, question, sql, enabled, note, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (domain, question, sql.strip(), enabled, full_note,
             datetime.now().isoformat(timespec="seconds")))
        conn.commit()
        return {"ok": True, "enabled": bool(enabled),
                "warnings": probs if probs else None}
    finally:
        conn.close()


def set_enabled(example_id: int, enabled: bool) -> None:
    conn = _conn()
    try:
        conn.execute("UPDATE few_shot SET enabled=? WHERE id=?", (1 if enabled else 0, example_id))
        conn.commit()
    finally:
        conn.close()


def validate_example(domain: str, question: str, sql: str) -> list[str]:
    """
    语义校验（返回问题列表；空=通过）：
    1. WHERE 等值枚举值须存在于该列值域（列有值域时，复用 sql_columns 预检）
    2. 问题含"医生"且引用 medical_staff → SQL 须含医师过滤（防示例教坏 LLM）
    """
    problems: list[str] = []
    try:
        from core.sql_columns import check_enum_values
        ok, hint = check_enum_values(sql, domain)
        if not ok:
            problems.append(hint)
    except Exception:
        pass
    if "医生" in question and "medical_staff" in sql and "医师" not in sql:
        problems.append("question 含'医生'但 SQL 未过滤 job_title 含'医师'（会把全部员工当医生）")
    return problems


def render_examples(domain: str) -> str:
    """渲染指定域（+ 通用）的启用 few-shot 为 prompt 文本；无启用示例返回 ''"""
    rows = list_examples(enabled_only=True)
    items = [r for r in rows if r["domain"] == domain or not r["domain"]]
    if not items:
        return ""
    parts = ["# 示例（模仿其写法，表名/字段以真实结构为准）："]
    for i, r in enumerate(items, 1):
        head = f"# 示例{i}" + (f"（{r['note']}）" if r.get("note") else "")
        parts.append(f"{head}\n问题: {r['question']}\nSQL: {r['sql']}\n")
    return "\n".join(parts)


def seed_from_builtin() -> int:
    """把内置 FEW_SHOT_EXAMPLES 解析入库（按 FROM 表推断域 + 语义校验）。
    仅当表为空时执行；语义校验失败的示例默认禁用。返回入库条数。"""
    import sqlite3
    from core.text2sql import FEW_SHOT_EXAMPLES
    conn = _conn()
    try:
        if conn.execute("SELECT COUNT(*) FROM few_shot").fetchone()[0]:
            return 0
        # 表 → 域映射
        t2d: dict[str, str] = {}
        for dom in ("finance", "healthcare", "telecom"):
            c = sqlite3.connect(f"file:data/{dom}.db?mode=ro", uri=True)
            for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                t2d[t.lower()] = dom
            c.close()
        n = 0
        for block in FEW_SHOT_EXAMPLES.strip().split("# 示例"):
            if "SQL:" not in block:
                continue
            qm = re.search(r"^\s*问题[:：]\s*(.+)", block, re.MULTILINE)
            sm = block.split("SQL:")[-1].strip().splitlines()
            if not (qm and sm):
                continue
            question = qm.group(1).strip()
            sql = sm[0].strip().rstrip(";")
            tables = [t.lower() for t in re.findall(
                r"(?:FROM|JOIN)\s+([A-Za-z_]\w*)", sql, re.IGNORECASE)]
            domain = next((t2d[t] for t in tables if t in t2d), "")
            probs = validate_example(domain, question, sql) if domain else []
            note = "; ".join(probs)[:200]
            if not note and "医生" in question and "medical_staff" in sql:
                note = "医生须按 job_title 含'医师'过滤，科室统计 JOIN 科室表取名称"
            conn.execute(
                "INSERT INTO few_shot (domain, question, sql, enabled, note, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (domain, question, sql, 0 if probs else 1,
                 note, datetime.now().isoformat(timespec="seconds")))
            n += 1
        conn.commit()
        return n
    finally:
        conn.close()
