"""
意图路由：根据问题关键词智能分类，路由到对应分析链路

意图类型：
- chat    → 结构化 SQL 查询（默认）
- report  → 决策报告生成
- model   → 自动数据建模

优化点：规则优先（零成本），不需要每次调用 LLM 分类
"""
import re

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
    规则分类：返回 chat / report / model

    优先级：model > report > chat
    """
    q = question.strip()
    if not q:
        return "chat"

    # 建模优先（趋势/预测类问题用建模引擎更准）
    if any(k in q for k in MODEL_KEYWORDS):
        return "model"

    # 报告类
    if any(k in q for k in REPORT_KEYWORDS):
        return "report"

    return "chat"
