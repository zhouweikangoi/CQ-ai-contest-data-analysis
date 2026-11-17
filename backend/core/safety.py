"""
SQL 安全校验链（安全层 S1→S2→S3）

S1: 正则预检 — 禁止危险关键词
S2: sqlparse 语法校验 — 验证语法树
S3: dry-run 试运行 — EXPLAIN 验证执行可行性
"""
import re
import sqlparse
from typing import Tuple


# ── S1: 禁止的关键词 ──
FORBIDDEN_KEYWORDS = [
    r"\bDROP\b",
    r"\bDELETE\b",
    r"\bINSERT\b",
    r"\bUPDATE\b",
    r"\bALTER\b",
    r"\bTRUNCATE\b",
    r"\bCREATE\b",
    r"\bGRANT\b",
    r"\bREVOKE\b",
    r"\bATTACH\b",
    r"\bDETACH\b",
    r"\bVACUUM\b",
    r"\bREINDEX\b",
]


def s1_regex_check(sql: str) -> Tuple[bool, str]:
    """
    S1: 正则预检 — 检查是否包含禁止关键词

    Returns: (通过?, 错误信息)
    """
    sql_upper = sql.upper()
    for kw in FORBIDDEN_KEYWORDS:
        if re.search(kw, sql_upper):
            clean_kw = kw.replace(r'\b', '')
            return False, f"禁止的操作: {clean_kw}"
    return True, ""


def s2_sqlparse_check(sql: str) -> Tuple[bool, str]:
    """
    S2: sqlparse 语法校验 — 验证语法正确性

    Returns: (通过?, 错误信息)
    """
    try:
        parsed = sqlparse.parse(sql)
        if not parsed or not parsed[0].tokens:
            return False, "无法解析 SQL 语句"

        # 检查第一个语句类型是否为 SELECT / WITH / EXPLAIN / PRAGMA
        stmt = parsed[0]
        stmt_type = stmt.get_type()
        if stmt_type not in {"SELECT"}:
            # UNKNOWN（WITH/EXPLAIN/PRAGMA/SHOW 可能被归类为 UNKNOWN）需验证前缀白名单
            sql_stripped = sql.strip().upper()
            allowed_prefixes = ("SELECT", "WITH", "EXPLAIN", "PRAGMA", "SHOW")
            if not any(sql_stripped.startswith(p) for p in allowed_prefixes):
                return False, f"不支持的语句类型: {stmt_type}"

        return True, ""
    except Exception as e:
        return False, f"SQL 语法解析失败: {str(e)}"


def s3_dry_run(sql: str, domain: str = "") -> Tuple[bool, str]:
    """
    S3: dry-run — 用 EXPLAIN 验证 SQL 执行可行性

    走 `get_connection` 而不是自己 `sqlite3.connect`：直连域没有本地库文件，
    原先的硬编码路径会把一个连得通、有 6 张表的远程库判成「文件打开失败」，
    进而让整条校验链失败、退化成「请尝试换一种问法」。
    EXPLAIN 只做计划不做执行，PG / MySQL / SQLite 三种方言都支持。

    Returns: (通过?, 错误信息)
    """
    from core.db import get_connection

    conn = None
    try:
        conn = get_connection(domain, readonly=True)
        # 避免重复嵌套 EXPLAIN
        dry_sql = sql if sql.strip().upper().startswith("EXPLAIN") else f"EXPLAIN {sql}"
        conn.execute(dry_sql)
        return True, ""
    except Exception as e:
        return False, f"SQL 执行校验失败: {str(e)}"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def validate_sql(sql: str, domain: str = "") -> Tuple[bool, str]:
    """
    完整的安全校验链 S1 → S2 → S3

    Returns: (通过?, 错误信息)
    """
    # S1
    ok, err = s1_regex_check(sql)
    if not ok:
        return False, f"[S1] {err}"

    # S2
    ok, err = s2_sqlparse_check(sql)
    if not ok:
        return False, f"[S2] {err}"

    # S3
    ok, err = s3_dry_run(sql, domain)
    if not ok:
        # no such column → 追加近似列建议，让 fix_sql 拿到可执行提示
        # （一次修复命中率远高于让 LLM 盲改列名）
        m = re.search(r"no such column:?\s*([\w.]+)", err, re.IGNORECASE)
        if m:
            hint = _column_hint(domain, m.group(1))
            if hint:
                err = f"{err}（{hint}）"
        # 语法错误 → 常见根因是"字段名含空格/括号/点号却没加双引号"，
        # 给出确定性提示（实测：成绩域「通用学术英语 1」→ near "1"）
        elif re.search(r"syntax error|near \"", err, re.IGNORECASE):
            qh = _quote_hint(domain, sql)
            if qh:
                err = f"{err}（{qh}）"
        return False, f"[S3] {err}"

    return True, ""


def _quote_hint(domain: str, sql: str) -> str:
    """SQL 里出现"需要双引号却没引用"的字段名 → 返回可执行提示（best-effort）"""
    try:
        from core.db import get_table_schemas
        from core.text2sql import _needs_quoting
        hits: list[str] = []
        for s in get_table_schemas(domain):
            for c in s["columns"]:
                name = c["name"]
                if _needs_quoting(name) and name in sql and f'"{name}"' not in sql:
                    hits.append(f'"{name}"')
        if hits:
            return "字段名含空格/括号/点号，必须在 SQL 中加双引号：" + "、".join(hits[:3])
    except Exception:
        pass
    return ""


def _column_hint(domain: str, bad_col: str) -> str:
    """对报错列名给'近似候选列'提示（best-effort，任何异常返回空串不阻断）"""
    try:
        import difflib
        from core.sql_columns import _domain_columns
        bare = bad_col.split(".")[-1].lower()
        for table, cols in _domain_columns(domain).items():
            cand = difflib.get_close_matches(bare, list(cols), n=2, cutoff=0.5)
            if cand:
                return f"是否想用 {'/'.join(cand)}（表 {table}）"
    except Exception:
        pass
    return ""
