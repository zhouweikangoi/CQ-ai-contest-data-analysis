"""
意图路由：委托给能力注册表（core/capabilities.py）

意图类型与匹配规则已迁移到 backend/data/capabilities.json，本模块只保留：
- classify_intent：能力匹配的薄封装（保持既有调用点与测试不变）
- classify_granularity：问题粒度判断（宽泛/具体），用于层次化回答，与能力无关

历史：这里原本写死 4 组关键词 + 4 条正则，新增能力要同时改本文件、
/api/ask 的非流式与流式两处分支、AskResponse 与前端。现在规则是数据
（manifest 里的 match），优先级是数字（priority），执行是 handler。
"""
import re


# ─── 问题粒度（层次化回答）────────────────────────────────

# 宽泛问题特征词（结果多、需概括引导）
BROAD_KEYWORDS = [
    "全部", "所有", "整体", "概况", "总览", "汇总",
    "列出所有", "全部数据", "所有数据", "整体分析",
    "整体情况", "大致", "大概", "看看有什么",
]

# 窄问题特征（具体限定，直接给答案）
NARROW_KEYWORDS = [
    "前10", "前5", "前3", "前100", "前20", "前50",
    "最高", "最低", "最大", "最小", "第一", "前十",
]


def classify_granularity(question: str) -> str:
    """
    判断问题粒度：宽泛（broad）→ 摘要+追问；具体（narrow）→ 直接给答案

    规则：
    - 含宽泛词（全部/所有/整体/概况…）→ broad
    - 含年份/数字限定/排名限定（前10/最高/2025年）→ narrow
    - 含明确地域/单位限定（如"华东""北京"）→ narrow
    - 其余默认 narrow（宁可直接给答案，不打扰）
    """
    q = question.strip()
    if not q:
        return "narrow"

    if any(k in q for k in BROAD_KEYWORDS):
        return "broad"

    # 年份 / 数字限定 → 具体问题
    if re.search(r"(19|20)\d{2}\s*年", q):
        return "narrow"
    if any(k in q for k in NARROW_KEYWORDS):
        return "narrow"
    # 明确的数字指标限定（如"超过1000万"、"TOP 5"）
    if re.search(r"[0-9]+\.?[0-9]*\s*(万|亿|%|元|条|个|人)", q):
        return "narrow"

    return "narrow"


def classify_intent(question: str) -> str:
    """
    规则分类：table_qa / model / report / faq / chat

    规则与优先级来自 backend/data/capabilities.json（见 core/capabilities.py）。
    """
    from core.capabilities import match

    return match(question)
