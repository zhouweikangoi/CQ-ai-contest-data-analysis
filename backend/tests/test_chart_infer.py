"""图表类型推断单元测试"""
import pytest

from core.chart_infer import infer_chart_type


def test_empty_input():
    assert infer_chart_type([], []) is None
    assert infer_chart_type(["a"], []) is None


def test_single_cat_numeric_pie():
    """1 字符串列 + 1 数值列、类别 ≤8 → 饼图"""
    columns = ["name", "value"]
    rows = [["A", 10], ["B", 20], ["C", 30]]
    chart = infer_chart_type(columns, rows)
    assert chart["type"] == "pie"
    assert chart["config"]["nameField"] == "name"
    assert chart["config"]["valueField"] == "value"


def test_single_cat_numeric_bar():
    """1 字符串列 + 1 数值列、类别 >8 → 柱状图"""
    rows = [[f"c{i}", i] for i in range(12)]
    chart = infer_chart_type(["name", "value"], rows)
    assert chart["type"] == "bar"
    assert chart["config"]["xField"] == "name"
    assert chart["config"]["yField"] == "value"


def test_date_numeric_line():
    """日期列 + 数值列 → 折线图（时序）"""
    rows = [["2024-01-01", 100], ["2024-02-01", 120], ["2024-03-01", 90]]
    chart = infer_chart_type(["月份", "金额"], rows)
    assert chart["type"] == "line"
    assert chart["config"]["xField"] == "月份"
    assert chart["config"]["yFields"] == ["金额"]


def test_multi_numeric_bar():
    """1 字符串列 + 多数值列 → 多系列柱状图（最多 3 组）"""
    rows = [["A", 1, 2, 3, 9], ["B", 4, 5, 6, 9]]
    chart = infer_chart_type(["name", "v1", "v2", "v3", "v4"], rows)
    assert chart["type"] == "bar"
    assert chart["config"]["yFields"] == ["v1", "v2", "v3"]


def test_numeric_only_no_chart():
    """纯数值结果（如 COUNT）不画图"""
    assert infer_chart_type(["count"], [[1], [2], [3]]) is None
    assert infer_chart_type(["a", "b"], [[1, 2], [3, 4]]) is None


def test_column_name_hint():
    """列名含关键词（count）即按数值列处理，即使数据非数字"""
    chart = infer_chart_type(["name", "count"], [["A", "x"], ["B", "y"]])
    assert chart["type"] == "pie"


def test_data_based_type_inference():
    """列名无提示时按数据内容推断：数字串 → 数值列"""
    chart = infer_chart_type(["c1", "c2"], [["a", "1"], ["b", "2"], ["c", "3"]])
    assert chart["type"] == "pie"
    assert chart["config"]["valueField"] == "c2"
