"""摘要数字溯源护栏（确定性，不调 LLM）

问题：摘要由大模型写，最容易翻车的不是措辞而是数字——把 12,345 写成 1.2 万、
把 0.32 写成 32%、甚至凭空造一个"增长 18.7%"。这类错误在答辩现场无法解释，
且用户无从判断真假。护栏把摘要里的数字逐一回查结果集，对不上比例过高就整段
丢弃（降级为无摘要，答案由表格承载）。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.summary import summary_numbers_grounded  # noqa: E402

COLS = ["risk_level", "cnt", "ratio"]
ROWS = [
    ["低风险", 3063, 0.2042],
    ["中风险", 6021, 0.4014],
    ["高风险", 5916, 0.3944],
]


# ── 1. 数字来自结果集 → 放行 ──

def test_grounded_numbers_pass():
    s = "高风险客户 5916 户，占比约 39.4%；中低风险合计 9084 户。"
    assert summary_numbers_grounded(s, ROWS) is True


def test_thousand_separator_and_percent_forms():
    # 千分位写法、百分数 ↔ 小数互转都应认得出
    assert summary_numbers_grounded("中风险 6,021 户，占三成（40.14%）。", ROWS) is True


def test_total_row_count_counts_as_source():
    # "3 行"这类基于总行数的表述应视为有来源
    assert summary_numbers_grounded("共 3 类风险等级，合计 15000 户。", ROWS) is True


# ── 2. 数字无来源 → 丢弃 ──

def test_fabricated_numbers_rejected():
    s = "客户总数同比上升 18.7%，新增 4321 户，高风险占比 27.3%。"
    assert summary_numbers_grounded(s, ROWS) is False


def test_mostly_fabricated_rejected():
    s = "低风险 3063 户，但整体增长 45.2%，环比提升 12.8%。"
    assert summary_numbers_grounded(s, ROWS) is False


# ── 3. 边界：纯定性描述不拦 ──

def test_purely_qualitative_summary_passes():
    assert summary_numbers_grounded("高风险客户数量最多，低风险最少。", ROWS) is True


def test_single_number_not_enough_to_judge():
    # 只有一个数字（可能是"前三大"这类序数）时不判定，避免误杀
    assert summary_numbers_grounded("风险等级分布较为均衡，共 3 个类别。", ROWS) is True


def test_empty_summary_passes():
    assert summary_numbers_grounded("", ROWS) is True


# ── 4. 量级换算（亿/万）应认得出 ──

BIG = [["泰*", 1056918070.1977], ["华*", 973014881.7439]]


def test_scaled_yi_recognized():
    # 模型把 1056918070.19 说成 "10.57 亿"属于合法二次舍入，不能误杀
    s = "资产总额区间为 9.73 亿至 10.57 亿元，头部集中度较高。"
    assert summary_numbers_grounded(s, BIG) is True


def test_scaled_wan_recognized():
    rows = [["A", 123456.0], ["B", 98000.0]]
    assert summary_numbers_grounded("两类合计约 12.35 万与 9.8 万。", rows) is True


def test_scaled_fabrication_still_rejected():
    # 量级容差不能放宽到"随便写个亿级数字都能过"
    assert summary_numbers_grounded("整体增长 3.5 亿，环比新增 2.1 亿。", BIG) is False


def test_plain_number_without_unit_keeps_strict_matching():
    # 没写单位的普通数字仍走精确比对（18.7 不能因容差而蒙中）
    assert summary_numbers_grounded("同比增长 18.7%，环比 12.8%。", ROWS) is False
