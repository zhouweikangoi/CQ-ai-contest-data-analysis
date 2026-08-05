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
