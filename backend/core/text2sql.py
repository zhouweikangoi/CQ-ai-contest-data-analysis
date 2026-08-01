"""
Text2SQL 引擎 — 核心链路：
获取表结构 → 构建 Prompt → 调 DeepSeek API → 解析返回 SQL
"""
import json
import re
import httpx
from pathlib import Path
from typing import Optional
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import config
from core.db import get_table_schemas

# ── System Prompt ──
SYSTEM_PROMPT = """你是一个 SQL 专家。根据用户问题和提供的表结构信息，生成正确的 SQLite 查询语句。

规则：
1. 只输出 SQL 语句，不要解释，不要 Markdown 代码块标记
2. 只生成 SELECT 语句，且必须包含完整的 FROM 子句
3. 必须使用下方提供的表名，禁止自行编造表名
4. 字段名必须与提供的完全一致，禁止使用同义词替换（如不能用 customer_type 代替 client_type）
5. 如果用户问题中提到的字段不存在，选择最相近的字段
6. 如果用户没有指定时间范围，不要自行添加
7. 使用聚合函数（COUNT/SUM/AVG 等）且 SELECT 中有非聚合列时，必须加 GROUP BY
8. 只 SELECT 问题中明确提到的字段，不要 SELECT * 或返回多余列
9. WHERE 条件要精准匹配用户意图，不要添加多余的过滤条件"""


# 中文表结构元数据缓存
_schema_cn_cache: dict | None = None


def _load_schema_cn() -> dict:
    """加载中文表结构元数据（表名/列名/注释）"""
    global _schema_cn_cache
    if _schema_cn_cache is not None:
        return _schema_cn_cache
    path = Path(__file__).parent.parent / "data" / "schema_cn.json"
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            _schema_cn_cache = json.load(f)
    else:
        _schema_cn_cache = {}
    return _schema_cn_cache


def build_table_context(domain: str = "finance") -> str:
    """构建表结构上下文文本（含中文表名/列名/注释）"""
    schemas = get_table_schemas(domain)
    cn_meta = _load_schema_cn().get(domain, {})

    parts = []
    for schema in schemas:
        table_name = schema["table_name"]
        meta = cn_meta.get(table_name, {})

        # 表头：英文表名 + 中文表名 + 描述
        header = f"## 表: {table_name}"
        if meta.get("table_cn"):
            header += f"（{meta['table_cn']}）"
        if meta.get("description"):
            header += f" — {meta['description']}"

        # 字段：英文名 + 类型 + 中文名/注释
        col_lines = []
        for c in schema["columns"]:
            col_name = c["name"]
            col_meta = meta.get("columns", {}).get(col_name, {})
            line = f"{col_name} ({c['type']})"
            if col_meta.get("cn"):
                line += f" — {col_meta['cn']}"
            if col_meta.get("comment"):
                line += f"：{col_meta['comment']}"
            col_lines.append(line)

        cols_desc = "\n".join(f"  {l}" for l in col_lines)
        parts.append(
            f"{header}\n"
            f"字段:\n{cols_desc}\n"
            f"行数: {schema['row_count']}\n"
            f"注意: 必须使用完整表名 `{table_name}`"
        )
    return "\n\n".join(parts)


def _auto_fix_missing_from(sql: str, domain: str) -> str:
    """自动补全缺失的 FROM 子句"""
    schemas = get_table_schemas(domain)
    if not schemas:
        return sql

    sql_upper = sql.upper()
    select_part = sql_upper
    for kw in [" WHERE ", " GROUP ", " ORDER ", " LIMIT ", " HAVING "]:
        if kw in select_part:
            select_part = select_part.split(kw)[0]

    if select_part.startswith("SELECT "):
        select_part = select_part[7:]
    cols_in_query = [c.strip() for c in select_part.split(",")]

    best_table = None
    best_score = 0
    for schema in schemas:
        col_names = [c["name"].lower() for c in schema["columns"]]
        score = 0
        for col in cols_in_query:
            clean = col.split(" AS ")[0].split(".")[-1].strip().lower()
            if clean in col_names or clean == "*":
                score += 1
        if score > best_score:
            best_score = score
            best_table = schema["table_name"]

    if best_table and best_score > 0:
        insert_pos = len(sql)
        for kw in [" WHERE ", " GROUP ", " ORDER ", " LIMIT ", " HAVING "]:
            idx = sql_upper.find(kw)
            if 0 < idx < insert_pos:
                insert_pos = idx
        prefix = sql[:insert_pos].rstrip()
        suffix = sql[insert_pos:]
        return f"{prefix} FROM {best_table}{' ' + suffix if suffix else ''}"

    return sql


def extract_sql(text: str) -> str:
    """从 LLM 输出中提取纯 SQL（容错层 L1：正则提取）"""
    text = text.strip()

    # 去掉 Markdown 代码块
    code_block_patterns = [
        r"```sql\s*(.*?)\s*```",
        r"```\s*(.*?)\s*```",
    ]
    for pattern in code_block_patterns:
        match = re.search(pattern, text, re.DOTALL | re.IGNORECASE)
        if match:
            return match.group(1).strip()

    # 如果整段文本以 SQL 关键词开头，视为完整的多行 SQL 语句
    sql_keywords = ("SELECT", "WITH", "EXPLAIN")
    if any(text.upper().startswith(kw) for kw in sql_keywords):
        return text

    # 兜底：从混合文本中逐行查找 SQL 语句（收集连续行直到语句结束）
    lines = text.split("\n")
    sql_lines = []
    collecting = False
    for line in lines:
        stripped = line.strip()
        if not collecting:
            if any(stripped.upper().startswith(kw) for kw in sql_keywords):
                collecting = True
                sql_lines.append(stripped)
        else:
            # 空行或非 SQL 延续行 → 结束收集
            if not stripped or stripped.startswith("#"):
                break
            sql_lines.append(stripped)

    if sql_lines:
        return " ".join(sql_lines)

    return text


async def generate_sql(question: str, domain: str = "finance", max_retries: int = 2) -> dict:
    """
    核心链路：用户问题 → LLM → SQL

    Returns: {"sql": str, "error": str | None}
    """
    table_context = build_table_context(domain)

    user_prompt = f"""{table_context}

# 用户问题
{question}"""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    last_error = None

    for attempt in range(max_retries + 1):
        try:
            raw_sql = await _call_deepseek(messages)
            sql = extract_sql(raw_sql)

            # 清理常见问题
            sql = sql.rstrip(";").strip()

            if sql:
                # SQL 完整性检查：缺 FROM 时自动补全
                if "FROM" not in sql.upper():
                    sql = _auto_fix_missing_from(sql, domain)
                return {"sql": sql, "error": None}
            else:
                last_error = "LLM 未返回有效 SQL"
                # 重试时加入错误提示
                if attempt < max_retries:
                    messages.append({
                        "role": "user",
                        "content": f"你上次的回复未包含有效 SQL。请只输出 SQL 语句。\n上次回复: {raw_sql[:200]}"
                    })

        except Exception as e:
            last_error = f"API 调用失败: {str(e)}"
            if attempt >= max_retries:
                break

    return {"sql": "", "error": last_error or "SQL 生成失败"}


async def fix_sql(
    question: str,
    bad_sql: str,
    error_msg: str,
    domain: str = "finance",
    history: list[dict] | None = None,
) -> dict:
    """
    修正链路：将校验失败的 SQL 及错误信息反馈给 LLM，要求修正

    Args:
        question: 用户原始问题
        bad_sql: 当前有错误的 SQL
        error_msg: 错误信息
        domain: 数据域
        history: 之前的修正历史 [{"sql": ..., "error": ...}, ...]，
                 让 LLM 知道哪些方法已经试过，避免重复犯错

    Returns: {"sql": str, "error": str | None}
    """
    table_context = build_table_context(domain)

    # 构建修正历史上下文
    history_text = ""
    if history:
        parts = []
        for i, h in enumerate(history, 1):
            parts.append(f"第 {i} 次尝试的 SQL:\n{h['sql']}\n报错: {h['error']}")
        history_text = "\n\n# 之前已尝试过的修正（请勿重复）\n" + "\n".join(parts)

    user_prompt = f"""{table_context}

# 用户问题
{question}

# 当前 SQL（有错误）
{bad_sql}

# 执行时的报错信息
{error_msg}{history_text}

请根据报错信息和上方表结构，修正 SQL 语句。
{"注意：上方列出了之前已尝试过的修正方案，请勿生成相同的内容。" if history else ""}
只输出修正后的完整 SQL 语句，不要解释。"""

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    try:
        raw_sql = await _call_deepseek(messages)
        sql = extract_sql(raw_sql).rstrip(";").strip()

        if sql and "FROM" not in sql.upper():
            sql = _auto_fix_missing_from(sql, domain)

        if sql:
            return {"sql": sql, "error": None}
        return {"sql": "", "error": "LLM 修正后仍未返回有效 SQL"}
    except Exception as e:
        return {"sql": "", "error": f"SQL 修正失败: {str(e)}"}


async def _call_deepseek(messages: list[dict]) -> str:
    """调用 DeepSeek API（复用共享模块）"""
    from core.llm import call_deepseek
    return await call_deepseek(messages)
