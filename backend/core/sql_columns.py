"""
S4：列存在性预检 + 近似建议（修复反馈的结构化来源）

S3 的 EXPLAIN 能拦截"列不存在"，但只返回 SQLite 原始报错；本模块解析 SQL
中引用的列，与真实 schema 比对，给出"是否存在 + 近似候选列名"，让 fix_sql
的报错信息包含可执行的修正提示（"risk_level 无'高风险'值 → 试 进取/成长"、
"city 列不存在 → 你是否想用 counterparty_name/country_code"），一次修复命中率
显著高于让 LLM 盲改。

设计：轻量解析（正则 + 别名映射），不引入完整 SQL parser 依赖。
"""
import difflib
import re
from typing import Optional

from core.db import get_table_schemas

_schema_cols_cache: dict[str, dict] = {}   # domain -> {table_lower: set(cols_lower)}
_alias_to_table: Optional[dict] = None


def _domain_columns(domain: str) -> dict:
    """{table_lower: set(col_lower)}；缓存（数据域结构基本不变，上传后 clear）"""
    cached = _schema_cols_cache.get(domain)
    if cached is not None:
        return cached
    result: dict[str, set] = {}
    try:
        for s in get_table_schemas(domain):
            result[s["table_name"].lower()] = {c["name"].lower() for c in s["columns"]}
    except Exception:
        result = {}
    _schema_cols_cache[domain] = result
    return result


def clear_column_schema_cache(domain: str | None = None) -> None:
    if domain:
        _schema_cols_cache.pop(domain, None)
    else:
        _schema_cols_cache.clear()


# ── 枚举值域预检（WHERE 等值字面量是否真实存在 → 反馈实际取值供修复） ──
def _domain_column_values(domain: str) -> dict:
    """{col_lower: set(values)}（跨表合并；仅低基数枚举列有值）"""
    try:
        from core.text2sql import _load_column_values
        merged: dict[str, set] = {}
        for cols in _load_column_values(domain).values():
            for col, vals in cols.items():
                merged.setdefault(col.lower(), set()).update(str(v) for v in vals)
        return merged
    except Exception:
        return {}


_VALUE_EQ_RE = re.compile(r"([A-Za-z_]\w*)\s*(?:=|!=|<>)\s*'([^']+)'")


def check_enum_values(sql: str, domain: str) -> tuple[bool, str]:
    """
    检查 WHERE 等值匹配的字符串字面量是否存在于该列真实值域。
    仅对"已注入值域的低基数枚举列"生效（自由文本列不检查，避免误报）。
    命中不存在值 → 反馈该列全部实际取值，让自动修复精准挑选而非盲猜。
    """
    col_vals = _domain_column_values(domain)
    if not col_vals:
        return True, ""
    problems = []
    seen: set[tuple[str, str]] = set()
    for col, val in _VALUE_EQ_RE.findall(sql):
        key = (col.lower(), val)
        if key in seen:
            continue
        seen.add(key)
        vals = col_vals.get(col.lower())
        if not vals:
            continue
        if val in vals:
            continue
        shown = " / ".join(sorted(vals)[:12])
        problems.append(f"列 {col} 无取值'{val}'，实际取值：{shown}")
    if problems:
        return False, "；".join(problems[:3])
    return True, ""


# 解析辅助正则
_TABLE_RE = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_][\w]*)\s*(?:AS\s+([A-Za-z_]\w*))?", re.IGNORECASE)
_QUAL_COL_RE = re.compile(r"\b([A-Za-z_]\w*)\.([A-Za-z_]\w*)")
_BARE_COL_RE = re.compile(
    r"(?<![\w.])([A-Za-z_]\w*)(?=\s*(?:=|!=|<>|>|<|>=|<=|\bIN\b|\bLIKE\b|\bIN\b|\(|\)|,|$|\s))",
    re.IGNORECASE,
)
# 非列名的 SQL 关键字/函数（排除误报）
_KEYWORDS = set("""
select from where group by order having limit as on join inner left right outer
and or not in like between is null count sum avg min max distinct case when then else end
asc desc union all with as date strftime ifnull coalesce round cast real integer text
""".lower().split())


def check_columns(sql: str, domain: str) -> tuple[bool, str]:
    """
    校验 SQL 中"带表别名/限定符"的列引用是否存在。

    返回 (ok, hint)：ok=True 时无确定错误；ok=False 时 hint 含"不存在的列 +
    近似候选"。为避免误报（子查询/别名/表达式），只对 `alias.col` 形式且别名能
    解析到 FROM/JOIN 表时做硬校验；裸列名仅给"建议"不硬拦。
    """
    cols_by_table = _domain_columns(domain)
    if not cols_by_table:
        return True, ""

    # 别名 → 真实表
    alias_map: dict[str, str] = {}
    for m in _TABLE_RE.finditer(sql):
        table = m.group(1).lower()
        alias = (m.group(2) or m.group(1)).lower()
        if table in cols_by_table:
            alias_map[alias] = table

    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    for m in _QUAL_COL_RE.finditer(sql):
        alias, col = m.group(1).lower(), m.group(2).lower()
        table = alias_map.get(alias)
        if not table or col in ("rowid", "oid"):
            continue
        if (table, col) in seen:
            continue
        seen.add((table, col))
        real_cols = cols_by_table.get(table, set())
        if col not in real_cols and not col.isdigit():
            cand = difflib.get_close_matches(col, real_cols, n=2, cutoff=0.5)
            hint = f"表 {table} 无列 {col}"
            if cand:
                hint += f"（是否想用 {' / '.join(cand)}）"
            problems.append(hint)

    if problems:
        return False, "；".join(problems[:4])
    return True, ""
