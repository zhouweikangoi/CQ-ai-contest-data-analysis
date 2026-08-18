"""
意图路由：根据问题关键词智能分类，路由到对应分析链路

意图类型：
- table_qa → 非结构化表格问答（命中表格特征词，从题库匹配）
- chat    → 结构化 SQL 查询（默认）
- report  → 决策报告生成
- model   → 自动数据建模

优化点：规则优先（零成本），不需要每次调用 LLM 分类
"""
import re

# 表格题特征词（命中后走题库匹配）
TABLE_KEYWORDS = [
    "表格", "列名", "第1列", "第2列", "第3列", "第4列", "第5列",
    "列被称为", "列的名称", "单元格", "数据编码", "数据从", "行名称",
    "字段名", "表中", "表内",
]

# 建模类关键词
MODEL_KEYWORDS = [
    "趋势", "预测", "异常", "建模", "回归", "未来", "走势",
    "拐点", "波动", "周期性", "平稳性", "预测值",
]

# 报告类关键词
REPORT_KEYWORDS = [
    "报告", "建议", "决策", "汇报", "总结", "洞察",
    "分析报告", "行动项", "改进方案",
]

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
    规则分类：返回 table_qa / model / report / chat

    优先级：table_qa > model > report > chat
    """
    q = question.strip()
    if not q:
        return "chat"

    # 表格题优先（特征词明显指向表格内容理解）
    if any(k in q for k in TABLE_KEYWORDS):
        return "table_qa"

    # 建模
    if any(k in q for k in MODEL_KEYWORDS):
        return "model"

    # 报告
    if any(k in q for k in REPORT_KEYWORDS):
        return "report"

    return "chat"
