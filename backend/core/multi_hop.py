"""
在线多跳检索（hop-2）辅助：拼装含首轮 SQL + 失败信号的二次 prompt

设计：
- 输入：用户问题、首轮 SQL、失败原因、数据域
- 输出：构造好的 messages 列表（OpenAI 风格），可直接喂给 call_llm
- 复用 build_table_context / render_field_candidates / search_similar_sql
- 重用 fix_sql 的精神（提示 LLM 分析失败原因），但用 5 条 RAG 示例而非内置示例

触发条件（见 api/ask.py）：
- validate_sql 失败且 fix_sql ≥ 2 次
- check_columns 失败（防御）
- execute_query 返回 0 行且现有 0-row 修复仍 0 行

上限：1 跳（_multi_hop_attempted 标志位）
"""
import logging
from typing import Optional

from core.text2sql import build_table_context
from core.sql_columns import render_field_candidates
from core import rag

logger = logging.getLogger(__name__)


def build_augmented_query(question: str, first_sql: str, reason: str) -> str:
    """
    构造 hop-2 的检索查询：原问题 + 首轮 SQL 摘要 + 失败原因
    用于 RAG 检索（让历史相似题更精准地被找到）
    """
    parts = [question]
    if first_sql:
        parts.append(f"首次 SQL: {first_sql[:200]}")
    if reason:
        parts.append(f"错误: {reason[:200]}")
    return "  # ".join(parts)


HOP2_SYSTEM = """你是资深中文数据分析师。用户的首轮 SQL 失败，需要你分析原因并生成新 SQL。

约束：
1. 只使用 schema 中真实存在的表名/列名
2. 静态历史快照数据；禁止 date('now') 过滤
3. 求"每个X的最新一条"用 GROUP BY + JOIN
4. 只输出 SQL，不要解释
"""


HOP2_USER_TEMPLATE = """[Schema]
{schema}

[字段候选（question 中显式提及的列，按命中率）]
{field_cands}

[相似历史题（增强证据，top {n_examples}）]
{rag_examples}

# 用户问题
{question}

# 首次尝试的 SQL（未通过校验/未返回有效结果）
{first_sql}

# 失败原因
{reason}

请分析失败原因，结合上方面结构与字段值域，重新生成 SQL：
- 字段不存在 → 改用字段清单中最接近的字段
- WHERE 取值不在值域 → 改用值域中真实存在的取值
- 返回 0 行 → 检查时间口径/取值口径/字段映射

只输出 SQL，不要解释。
"""


def build_hop2_messages(
    question: str,
    first_sql: str,
    reason: str,
    domain: str,
    *,
    rag_examples: list[dict],
) -> list[dict]:
    """
    拼装 hop-2 的 messages 列表
    rag_examples: rag.search_similar_sql 的输出 [{question, sql, score}, ...]
    """
    table_context = build_table_context(domain, question)
    try:
        field_cands = render_field_candidates(question, domain) or "（无显式字段候选）"
    except Exception:
        field_cands = "（schema linker 暂不可用）"

    if rag_examples:
        example_lines = []
        for i, ex in enumerate(rag_examples, 1):
            example_lines.append(f"--- 示例 {i} ---")
            example_lines.append(f"问题: {ex.get('question', '')}")
            example_lines.append(f"SQL: {ex.get('sql', '')}")
        rag_text = "\n".join(example_lines)
    else:
        rag_text = "（RAG 未检索到相似题）"

    user = HOP2_USER_TEMPLATE.format(
        schema=table_context,
        field_cands=field_cands,
        rag_examples=rag_text,
        n_examples=len(rag_examples),
        question=question,
        first_sql=first_sql or "（无）",
        reason=reason or "（无）",
    )
    return [
        {"role": "system", "content": HOP2_SYSTEM},
        {"role": "user", "content": user},
    ]


async def retrieve_hop2_examples(
    question: str,
    first_sql: str,
    reason: str,
    domain: str,
    *,
    top_k: int = 5,
) -> list[dict]:
    """
    用 augmented query 从 RAG 索引拉 hop-2 few-shot
    失败时返回空列表（调用方继续走默认 few-shot）
    """
    if not rag.is_available():
        return []
    aug = build_augmented_query(question, first_sql, reason)
    try:
        results = await rag.search_similar_sql(aug, domain=domain, top_k=top_k)
        # 过滤 0 分项
        return [r for r in results if float(r.get("score", 0)) > 0]
    except Exception as e:
        logger.warning("hop-2 RAG 检索失败: %s", e)
        return []