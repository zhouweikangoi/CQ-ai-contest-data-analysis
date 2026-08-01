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
        allowed_types = {"SELECT", "UNKNOWN"}  # WITH/EXPLAIN 可能被归类为 UNKNOWN

        if stmt_type not in allowed_types:
            # 进一步检查：WITH / EXPLAIN / PRAGMA / SHOW 开头的语句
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

    Returns: (通过?, 错误信息)
    """
    import sqlite3
    from pathlib import Path
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from config import Config

    try:
        db_path = Config.get_db_path(domain)
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        # 避免重复嵌套 EXPLAIN
        dry_sql = sql if sql.strip().upper().startswith("EXPLAIN") else f"EXPLAIN {sql}"
        conn.execute(dry_sql)
        conn.close()
        return True, ""
    except Exception as e:
        return False, f"SQL 执行校验失败: {str(e)}"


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
        return False, f"[S3] {err}"

    return True, ""
