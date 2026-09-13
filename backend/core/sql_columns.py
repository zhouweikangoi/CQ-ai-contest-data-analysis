"""
S4：列存在性预检 + 近似建议（修复反馈的结构化来源）

S3 的 EXPLAIN 能拦截"列不存在"，但只返回 SQLite 原始报错；本模块解析 SQL
中引用的列，与真实 schema 比对，给出"是否存在 + 近似候选列名"，让 fix_sql
的报错信息包含可执行的修正提示（"risk_level 无'高风险'值 → 试 进取/成长"、
"city 列不存在 → 你是否想用 counterparty_name/country_code"），一次修复命中率
显著高于让 LLM 盲改。

设计：轻量解析（正则 + 别名映射），不引入完整 SQL parser 依赖。

另含（同文件共存）：确定性字段匹配器 match_fields / render_field_candidates /
find_ratio_hint —— 把用户问题里的中文说法与列（中文名/注释）显式配对，用于
schema linking 与"字段模糊"的提示/提醒（steps 2/3）。
"""
import difflib
import json
import re
from pathlib import Path
from typing import Optional

if __package__ in (None, ""):
    # 支持 `python core/sql_columns.py` 直接运行文件末尾的自检块；
    # 被 import 时不动 sys.path
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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


# ════════════════════════════════════════════════════════════════════
# 确定性字段匹配器（schema linking）—— 问题中文说法 ↔ 列（中文名/注释）
# ════════════════════════════════════════════════════════════════════
# design caring：
# - 完全匹配：列的 中文名/注释 是问题的子串（exact=True，高置信 0.90）。
# - 模糊匹配：与问题共享 ≥2 个不同 2gram，且排除 `_id` 键列（防 PK/FK 刷屏），
#   置信封顶 0.75。
# - 占比列对：问题含"占比/率/比例"时，在数值列里找 (某个可用数, 总数) 成对
#   列，提示同表 CAST 相除，避免模型跨表计数（h13 病灶题的确定性救场）。
# 阈值保守：无清晰信号就返回空（渲染为空串，不刷"我猜的"噪音）。

_CN_RUN_RE = re.compile(r"[\u4e00-\u9fff]{2,}")
_FRACTION_PREFIX = {
    "available", "used", "occupied", "current", "active", "paid",
    "remaining", "in_use", "left", "stock",
}
_TOTAL_PREFIX = {"total", "all", "whole", "overall", "capacity"}

EXACT_SCORE = 0.9
FUZZY_CEIL = 0.75


def _bigrams(text: str) -> set[str]:
    """中文 2gram（无需分词库）"""
    grams: set[str] = set()
    for chunk in _CN_RUN_RE.findall(text):
        for i in range(len(chunk) - 1):
            grams.add(chunk[i:i + 2])
    return grams


_schema_cn_cache: dict | None = None


def _load_schema_cn(domain: str) -> dict:
    global _schema_cn_cache
    if _schema_cn_cache is None:
        path = Path(__file__).parent.parent / "data" / "schema_cn.json"
        _schema_cn_cache = json.load(open(path, "r", encoding="utf-8")) if path.exists() else {}
    return _schema_cn_cache.get(domain, {})


def match_fields(question: str, domain: str, top_k: int = 6) -> list[dict]:
    """返回与问题最相关的候选字段（问题词 → 表.列），按置信度降序。

    每条: {
        "concept": 问题里匹配到的列中文名/注释（模糊命中为空串）,
        "table": 表名, "column": 列名, "cn": 列中文名,
        "exact": bool, "score": 0~1,
    }
    """
    cn_meta = _load_schema_cn(domain)
    q_bigrams = _bigrams(question)

    candidates: list[dict] = []
    for schema in get_table_schemas(domain):
        table = schema["table_name"]
        meta = cn_meta.get(table, {})
        for c in schema["columns"]:
            col = c["name"]
            col_meta = meta.get("columns", {}).get(col, {})
            cn = (col_meta.get("cn") or "").strip()
            comment = (col_meta.get("comment") or "").strip()
            if not cn and not comment:
                continue  # 无中文标签，字典匹配无从谈起

            # 完全命中：该列中文名/注释是问题的子串（问题确实点名了这个字段）
            concept = ""
            if cn and cn in question:
                concept = cn
            elif comment and comment in question:
                concept = comment
            exact = bool(concept)

            if exact:
                score = EXACT_SCORE
            else:
                # 键列（xxx_id）几乎不是"语义相近字段"，仅靠字面重合会被大量 PK/FK 刷屏
                if col.lower().endswith("_id"):
                    continue
                label = f"{cn} {comment}".strip()
                overlap = len(q_bigrams & _bigrams(label))
                # 要求至少 2 个不同 2gram，避免"客户/金额"这类单共用词刷噪音
                if overlap < 2:
                    continue
                score = min(FUZZY_CEIL, 0.25 + 0.08 * overlap)

            candidates.append({
                "concept": concept if exact else "",
                "table": table,
                "column": col,
                "cn": cn,
                "exact": exact,
                "score": round(score, 3),
            })

    # exact 优先，其次按分数降序；同一列同一表去重保留最高分
    seen: set[tuple[str, str]] = set()
    dedup: list[dict] = []
    for item in sorted(candidates, key=lambda x: (x["exact"], round(x["score"], 3)),
                       reverse=True):
        key = (item["table"], item["column"])
        if key in seen:
            continue
        seen.add(key)
        dedup.append(item)
    return dedup[:top_k]


def find_ratio_hint(question: str, domain: str) -> str:
    """问题含占比/率时，在数值列中找 (某个可用数, 总数) 成对列，提示同表相除。

    只做确定性启发：按列名去掉前置量词（available_/used_/total_ 等）后的"主干"
    归组，若同一主干同时存在"某个数"和"总数"两列，即为可算占比的列对。
    找不到就返回空串，不猜测。
    """
    if not any(k in question for k in ("占比", "比率", "比例", "百分比", "率")):
        return ""

    def _is_numeric(t: Optional[str]) -> bool:
        up = (t or "").upper()
        return "INT" in up or "REAL" in up or "FLOAT" in up or "DECIMAL" in up

    hints: list[str] = []
    for schema in get_table_schemas(domain):
        table = schema["table_name"]
        by_stem: dict[str, dict] = {}
        for c in schema["columns"]:
            if not _is_numeric(c.get("type")):
                continue
            parts = c["name"].lower().split("_")
            if not parts:
                continue
            first = parts[0]
            stem = "_".join(parts[1:])
            if not stem:
                continue
            kind = ("num" if first in _FRACTION_PREFIX
                    else "den" if first in _TOTAL_PREFIX else None)
            if kind is None:
                continue
            by_stem.setdefault(stem, {}).setdefault(kind, c["name"])

        for stem, grp in by_stem.items():
            num, den = grp.get("num"), grp.get("den")
            if num and den and num != den:
                hints.append(
                    f"表 {table}: {num} / {den}"
                    f"（同表两列，占比用 CAST({num} AS REAL) / {den} 计算，"
                    f"不要跨表计数）"
                )
    return "\n".join(hints)


def render_field_candidates(question: str, domain: str, top_k: int = 6) -> str:
    """构建注入 Prompt 的"字段候选"块（step2）。无候选返回空串。"""
    cands = match_fields(question, domain, top_k=top_k)
    if not cands:
        return ""

    lines = ["# 字段候选（问题中的说法 → 数据中最相关的字段；优先选用 exact 候选）:"]
    for c in cands:
        tag = "确定" if c["exact"] else "近似"
        concept = c["concept"] or "（未点名，仅字面相近）"
        note = ""
        if c["column"].lower().endswith("_count"):
            note = "  [存量计数列：当可由明细子表按外键 COUNT 求得时，优先 COUNT(*)]"
        lines.append(
            f"  [{tag}] \"{concept}\" → {c['table']}.{c['column']}"
            f" ({c['cn']}) 置信 {c['score']:.2f}{note}"
        )
    ratio = find_ratio_hint(question, domain)
    if ratio:
        lines.append("占比提示：")
        for line in ratio.splitlines():
            lines.append(f"  · {line}")
    return "\n".join(lines)


def ambiguity_notice(question: str, domain: str, sql: str | None = None) -> str:
    """判断"问题的说法在数据里没有精确一致的字段，但最终 SQL 用到了最相近的列"，
    返回给用户的说明提醒；否则返回空串。

    只在"无 exact 命中、且有近似列被实际选用"时触发，且只引用候选中的 top 列，
    阈值保守——h13 这类有精确命中的不加提醒，避免每题都提示"我猜的"。
    """
    cands = match_fields(question, domain)
    if not cands or any(c["exact"] for c in cands):
        return ""
    fuzzies = [c for c in cands if not c["exact"]]
    if not fuzzies:
        return ""
    if sql:
        used = [c for c in fuzzies if c["column"] in sql]
        if not used:
            return ""
        target = used[0]
    else:
        target = fuzzies[0]
    cn = target.get("cn") or target.get("column")
    return (f"提示：问题中的说法与数据字段没有完全一致的名称，"
            f"已按最接近的字段 {target['table']}.{target['column']}（{cn}）统计。")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # backend 入 path
    cases = [
        ("healthcare", "统计各科室可用床位占比"),
        ("finance", "找出欠费金额最高的10个客户"),
        ("telecom", "找出所有在北京的用户"),
    ]
    for domain, q in cases:
        print(f"\n=== [{domain}] {q} ===")
        print(render_field_candidates(q, domain))