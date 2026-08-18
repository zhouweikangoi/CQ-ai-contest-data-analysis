"""
查询结果摘要生成：宽泛问题的层次化回答（第一层）

对查询结果生成 3-6 行概括（核心结论、关键指标、明显趋势），
配合追问选项实现"摘要 → 明细"的层次化交互。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.llm import call_deepseek

# 摘要最多参考的数据行数
SUMMARY_SAMPLE_ROWS = 30

SUMMARY_SYSTEM = """你是一位数据分析助手。根据用户问题与查询结果，生成一段简短概括：
1. 只输出 3-6 行中文概括，不要 Markdown、不要编号、不要表格
2. 包含：核心结论、关键指标（总数/均值/极值/占比）、明显的趋势或异常
3. 数据必须来自查询结果，禁止编造；数据不足时如实说明
4. 结尾不要询问用户"""


def _format_rows(columns: list[str], rows: list[list], limit: int = SUMMARY_SAMPLE_ROWS) -> str:
    """把查询结果格式化为文本（列名 + 前 N 行）"""
    lines = [f"列名: {', '.join(str(c) for c in columns)}", f"总行数: {len(rows)}"]
    for row in rows[:limit]:
        lines.append(" | ".join(str(v) for v in row))
    return "\n".join(lines)


async def generate_summary(question: str, columns: list[str], rows: list[list]) -> str:
    """
    生成查询结果摘要；失败返回空字符串（调用方降级为直接展示明细）

    Args:
        question: 用户原始问题
        columns: 结果列名
        rows: 结果行（全量）

    Returns: 3-6 行中文摘要，失败为 ""
    """
    if not rows or not columns:
        return ""
    try:
        data_text = _format_rows(columns, rows)
        messages = [
            {"role": "system", "content": SUMMARY_SYSTEM},
            {"role": "user", "content": f"# 用户问题\n{question}\n\n# 查询结果\n{data_text}\n\n请概括。"},
        ]
        return (await call_deepseek(messages, temperature=0.3, max_tokens=300)).strip()
    except Exception:
        return ""
