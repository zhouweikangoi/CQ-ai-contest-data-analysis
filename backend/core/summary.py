"""
查询结果摘要生成：宽泛问题的层次化回答（第一层）

对查询结果生成 3-6 行概括（核心结论、关键指标、明显趋势），
并顺带生成 1-2 个个性化追问选项（规则+LLM 混合）。
"""
import json
import logging
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.llm import call_deepseek
from core.pii_mask import mask_rows

logger = logging.getLogger(__name__)

# 摘要最多参考的数据行数
SUMMARY_SAMPLE_ROWS = 30


# ─── 确定性口径护栏 ───────────────────────────────────────────
# 摘要由 LLM 写，最容易翻车的不是措辞而是数字：它会把 12,345 写成 1.2 万、
# 把 0.32 写成 32%、甚至凭空造一个"增长 18.7%"。这类错误在答辩现场无法解释。
# 护栏做一件事：把摘要里出现的数字逐一回查结果集，找不到来源的比例过高就
# **丢弃整段摘要**（降级为无摘要，由表格承载答案）——宁可少一段文字，
# 也不能把模型编的数字当成数据结论展示出去。
# 带量级单位的写法（"10.57亿"、"1.2 万"）——模型常把大数换算后再说
_NUM_UNIT_RE = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*(亿|万|千|%)?")
_UNIT_SCALE = {"千": 1e3, "万": 1e4, "亿": 1e8}
# 数字来源核对的下限：摘要里至少 2 个数字、且可溯源比例低于该阈值才判失败
_MIN_NUMBERS = 2
_MIN_SUPPORT_RATIO = 0.34
# 量级换算的容差：10.57 亿 vs 1056918070.19 属正常二次舍入
_SCALED_REL_TOL = 0.005


def _number_values(rows: list[list], total_rows: int) -> list[float]:
    """结果集中出现过的数值（原始精度），含总行数本身。"""
    vals: list[float] = [float(total_rows)]
    for row in rows:
        for v in row:
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)):
                vals.append(float(v))
                continue
            s = str(v).strip().replace(",", "")
            if not s:
                continue
            try:
                vals.append(float(s))
            except ValueError:
                continue  # 非数值文本（日期/名称）跳过
    return vals


def _number_pool(rows: list[list], total_rows: int) -> set[float]:
    """结果集中出现过的数值，按 4/2/1 位小数各存一份（容纳常见舍入写法）。"""
    pool: set[float] = set()
    for v in _number_values(rows, total_rows):
        for p in (4, 2, 1):
            pool.add(round(v, p))
    return pool


def _hit(candidate: float, scaled: bool, pool: set[float], values: list[float]) -> bool:
    """候选值是否能在结果集里找到来源。

    精确比对覆盖原值与舍入写法；只有带量级单位（万/亿/千）时才额外做相对容差
    比对——因为"10.57 亿"与 1056918070.19 的差异来自两次舍入，精确比对必然落空，
    而若对普通数字也放容差，编造的 18.7% 反而容易蒙中某个相近值。

    精度档位按量级选：小数值（|x| < 10）不取 1 位小数——否则 0.187 会与 0.2042
    在 1 位精度下同归于 0.2，凭空造出来的占比也能"溯源"成功。
    """
    precs = (4, 2, 1) if abs(candidate) >= 10 else (4, 2)
    if any(round(candidate, p) in pool for p in precs):
        return True
    if not scaled:
        return False
    return any(v and abs(candidate - v) / abs(v) <= _SCALED_REL_TOL for v in values)


def number_grounding(text: str, rows: list[list]) -> tuple[int, int]:
    """统计文本里可溯源到结果集的数字个数，返回 (可溯源, 总数)。

    判据与 `summary_numbers_grounded` 完全一致，供"不能直接丢弃文本"的场景
    （如决策报告是主交付物）只做披露而不做降级时复用。
    """
    matches = list(_NUM_UNIT_RE.finditer(text or ""))
    if not matches:
        return 0, 0

    pool = _number_pool(rows, len(rows))
    values = _number_values(rows, len(rows))
    supported = 0
    for m in matches:
        try:
            base = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = m.group(2) or ""
        cands = [base]
        if unit in _UNIT_SCALE:
            cands.append(base * _UNIT_SCALE[unit])
        if unit == "%":
            cands += [base / 100, base * 100]
        scaled = unit in _UNIT_SCALE
        if any(_hit(c, scaled, pool, values) for c in cands):
            supported += 1

    return supported, len(matches)


def summary_numbers_grounded(summary: str, rows: list[list]) -> bool:
    """摘要里的数字是否能追溯到结果集。

    三种等价写法都认：原值、百分比（0.32 ↔ 32）、百分比反向（32 ↔ 0.32），
    以及带量级单位的换算（1056918070.19 ↔ 10.57 亿）。
    摘要中数字少于 2 个时直接放行（纯定性描述没有可核对的对象）。
    """
    supported, total = number_grounding(summary, rows)
    if total < _MIN_NUMBERS:
        return True

    ratio = supported / total
    if ratio < _MIN_SUPPORT_RATIO:
        logger.warning("摘要数字无法溯源，已丢弃：%d/%d 可对上（%s）",
                       supported, total, summary[:80])
        return False
    return True

SUMMARY_SYSTEM = """你是一位数据分析助手。根据用户问题与查询结果，输出 JSON：
{"summary": "3-6 行中文概括：核心结论、关键指标（总数/均值/极值/占比）、明显的趋势或异常。不要 Markdown、不要编号、数据必须来自结果，禁止编造；数字一律照抄结果集中的原值，禁止换算成万/亿、禁止自行四舍五入（如 1056918070.19 就写 1056918070.19）",
 "options": ["1-2 个贴合本次数据的追问选项，如按某个关键维度的分析、针对突出数据的深挖；不要与选项模板重复（模板含：查看完整数据/分组统计/图表可视化/数据建模/决策建议报告）"]}
只输出 JSON，不要其他内容。"""


def _format_rows(columns: list[str], rows: list[list], limit: int = SUMMARY_SAMPLE_ROWS) -> str:
    """把查询结果格式化为文本（列名 + 前 N 行，出网前已脱敏）"""
    # 这 30 行会随提示词发给模型，标识性字段必须先掩掉（本地展示仍是原值）
    safe_rows = mask_rows(columns, rows, limit=limit)
    lines = [f"列名: {', '.join(str(c) for c in columns)}", f"总行数: {len(rows)}"]
    for row in safe_rows:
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
        # 口径护栏：数字对不上结果集就丢弃摘要（追问选项仍保留，不影响追问）
        if summary and not summary_numbers_grounded(summary, rows):
            summary = ""
        options = parsed.get("options", [])
        extra = [str(o).strip() for o in options if str(o).strip()][:2]
        return summary, extra
    except Exception:
        return "", []
