"""
Text2SQL 引擎 — 核心链路：
获取表结构 → 构建 Prompt → 调 DeepSeek API → 解析返回 SQL
"""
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
2. 只生成 SELECT 语句
3. 必须使用下方提供的完整表名（含前缀），字段名也必须与提供的一致
4. 如果用户问题中提到的字段不存在，选择最相近的字段
5. 如果用户没有指定时间范围，不要自行添加"""


def build_table_context(domain: str = "finance") -> str:
    """构建表结构上下文文本"""
    schemas = get_table_schemas(domain)
    parts = []
    for schema in schemas:
        cols_desc = ", ".join(
            f"{c['name']} ({c['type']})" for c in schema["columns"]
        )
        parts.append(
            f"## 表: {schema['table_name']}\n"
            f"字段: {cols_desc}\n"
            f"行数: {schema['row_count']}\n"
            f"注意: 必须使用完整表名 `{schema['table_name']}`"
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

    # 如果 LLM 返回了多行，取看起来像 SQL 的那一行
    lines = text.split("\n")
    for line in lines:
        line = line.strip()
        if any(line.upper().startswith(kw) for kw in ("SELECT", "WITH", "EXPLAIN")):
            return line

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


async def _call_deepseek(messages: list[dict]) -> str:
    """调用 DeepSeek API（通过代理）"""
    proxy = config.HTTP_PROXY if config.HTTP_PROXY else None
    async with httpx.AsyncClient(timeout=30.0, proxy=proxy) as client:
        resp = await client.post(
            f"{config.DEEPSEEK_BASE_URL}/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {config.DEEPSEEK_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": "deepseek-chat",
                "messages": messages,
                "temperature": 0.1,  # 低温度 → 更确定性的 SQL
                "max_tokens": 1024,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]
