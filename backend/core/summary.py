"""
查询结果摘要生成：宽泛问题的层次化回答（第一层）

对查询结果生成 3-6 行概括（核心结论、关键指标、明显趋势），
并顺带生成 1-2 个个性化追问选项（规则+LLM 混合）。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.llm import call_deepseek

# 摘要最多参考的数据行数
SUMMARY_SAMPLE_ROWS = 30

SUMMARY_SYSTEM = """你是一位数据分析助手。根据用户问题与查询结果，输出 JSON：
{"summary": "3-6 行中文概括：核心结论、关键指标（总数/均值/极值/占比）、明显的趋势或异常。不要 Markdown、不要编号、数据必须来自结果，禁止编造",
 "options": ["1-2 个贴合本次数据的追问选项，如按某个关键维度的分析、针对突出数据的深挖；不要与选项模板重复（模板含：查看完整数据/分组统计/图表可视化/数据建模/决策建议报告）"]}
只输出 JSON，不要其他内容。"""


def _format_rows(columns: list[str], rows: list[list], limit: int = SUMMARY_SAMPLE_ROWS) -> str:
    """把查询结果格式化为文本（列名 + 前 N 行）"""
    lines = [f"列名: {', '.join(str(c) for c in columns)}", f"总行数: {len(rows)}"]
    for row in rows[:limit]:
        lines.append(" | ".join(str(v) for v in row))
    return "\n".join(lines)


def _parse_llm_json(text: str) -> dict:
    """容错解析 LLM 返回的 JSON（去代码块/截断）"""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```")[1] if "```" in text[3:] else text
        if text.startswith("json"):
            text = text[4:]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # 截断容错：尝试找第一个 { 到最后一个 }
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                return {}
    return {}


async def generate_summary_and_options(
    question: str, columns: list[str], rows: list[list],
) -> tuple[str, list[str]]:
    """
    生成查询摘要 + 个性化追问选项

    Returns: (summary, extra_options)；失败返回 ("", [])，调用方降级为规则选项
    """
    if not rows or not columns:
        return "", []
    try:
        data_text = _format_rows(columns, rows)
        messages = [
            {"role": "system", "content": SUMMARY_SYSTEM},
            {"role": "user", "content": f"# 用户问题\n{question}\n\n# 查询结果\n{data_text}\n\n请输出 JSON。"},
        ]
        raw = (await call_deepseek(messages, temperature=0.3, max_tokens=400)).strip()
        parsed = _parse_llm_json(raw)
        summary = str(parsed.get("summary", "")).strip()
        options = parsed.get("options", [])
        extra = [str(o).strip() for o in options if str(o).strip()][:2]
        return summary, extra
    except Exception:
        return "", []
