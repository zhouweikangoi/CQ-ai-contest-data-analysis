"""意图路由单元测试：table_qa / model / report / chat 分类"""
import pytest

from core.router import classify_intent, classify_granularity


# ── 表格题意图 ──
@pytest.mark.parametrize("q", [
    "表格中哪一列被称为谓词",
    "第3列的列名是什么",
    "单元格中的数据编码是什么",
    "表中第一行叫什么",
])
def test_table_qa(q):
    assert classify_intent(q) == "table_qa"


# ── 建模意图 ──
@pytest.mark.parametrize("q", [
    "预测未来的销售趋势",
    "分析数据的周期性波动",
    "检测异常值",
    "做一次线性回归",
])
def test_model(q):
    assert classify_intent(q) == "model"


# ── 报告意图 ──
@pytest.mark.parametrize("q", [
    "生成一份决策分析报告",
    "给出改进建议",
    "总结一下经营洞察",
])
def test_report(q):
    assert classify_intent(q) == "report"


# ── 默认 SQL 查询 ──
@pytest.mark.parametrize("q", [
    "统计各客户类型的数量",
    "查询金额最高的前10笔交易",
    "各月份的订单量是多少",
])
def test_chat_default(q):
    assert classify_intent(q) == "chat"


def test_priority_table_over_model():
    """同时含表格与建模特征词时，表格优先"""
    assert classify_intent("表格中哪一列的趋势最平稳") == "table_qa"


def test_empty():
    assert classify_intent("") == "chat"
    assert classify_intent("   ") == "chat"


# ── 问题粒度（层次化回答）──
def test_granularity_broad():
    assert classify_granularity("查看全部销售数据") == "broad"
    assert classify_granularity("所有客户的整体情况") == "broad"
    assert classify_granularity("汇总一下各地区的概况") == "broad"


def test_granularity_narrow():
    assert classify_granularity("华东地区2025年销售额") == "narrow"
    assert classify_granularity("找出交易金额最大的前10笔") == "narrow"
    assert classify_granularity("总资产超过1000万的客户") == "narrow"
    assert classify_granularity("统计各客户类型的数量") == "narrow"  # 默认窄


def test_granularity_empty():
    assert classify_granularity("") == "narrow"
