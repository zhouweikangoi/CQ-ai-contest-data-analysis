"""
SQL 正确性回归（真实三域库只读）：
1. 值域注入：_load_column_values / build_table_context 含"字段值域"
2. 0 行检测：is_empty_result（含聚合 0 值）
3. 黄金 SQL：修复/测评中确认的正确 SQL，直接对真实库执行断言非空
   ——防表结构/数据变化导致既有能力失效
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.db import execute_query
from core.text2sql import _load_column_values, build_table_context
from api.ask import is_empty_result


# ── 1. 值域注入（防枚举幻觉的核心机制） ──

def test_column_values_finance():
    v = _load_column_values("finance")
    risk = v["clients"]["risk_level"]
    assert "进取" in risk and "高风险" not in risk  # 真实值，非口语
    assert "股票型" in v["products"]["product_type"]


def test_column_values_healthcare():
    v = _load_column_values("healthcare")
    titles = v["medical_staff"]["job_title"]
    assert any("医师" in t for t in titles)


def test_table_context_contains_value_ranges():
    ctx = build_table_context("finance", "统计各风险等级的客户数量")
    assert "字段值域" in ctx
    assert "risk_level = " in ctx


# ── 2. 0 行检测（聚合 0 值也算空，触发自适应修复） ──

def test_is_empty_result():
    assert is_empty_result([])
    assert is_empty_result([[0]])
    assert is_empty_result([[None]])
    assert is_empty_result([["0.0"]])
    assert not is_empty_result([[5]])
    assert not is_empty_result([["a"]])
    assert not is_empty_result([[1, 2]])


# ── 3. 黄金 SQL：修复过程中验证过的正确查询（真实库只读执行） ──

GOLDEN_SQL = [
    # (域, 问题, SQL, 关键断言：行数>0)
    ("finance", "统计不同客户类型的客户数量",
     "SELECT client_type, COUNT(*) AS cnt FROM clients GROUP BY client_type"),
    ("finance", "各产品类型的交易总金额",
     "SELECT p.product_type, SUM(t.transaction_amount) AS total_amount FROM transactions t "
     "JOIN products p ON t.product_id = p.product_id GROUP BY p.product_type"),
    ("finance", "2024年注册的客户数量",
     "SELECT COUNT(*) AS cnt FROM clients WHERE register_date >= '2024-01-01' AND register_date < '2025-01-01'"),
    ("finance", "总资产最高的前5名客户",
     "SELECT client_name, total_assets FROM clients ORDER BY total_assets DESC LIMIT 5"),
    ("finance", "统计各风险等级的客户数量",
     "SELECT risk_level, COUNT(*) AS cnt FROM clients GROUP BY risk_level"),
    ("finance", "股票型产品中管理费超过1%的产品数量",
     "SELECT COUNT(*) AS cnt FROM products WHERE product_type = '股票型' AND management_fee > 0.01"),
    ("finance", "客户的平均总资产",
     "SELECT AVG(total_assets) FROM clients"),
    ("finance", "每月的交易笔数（时间聚合）",
     "SELECT strftime('%Y-%m', trade_date) AS month, COUNT(*) AS cnt FROM transactions "
     "GROUP BY strftime('%Y-%m', trade_date)"),
    ("healthcare", "统计各科室的医生人数（医师过滤 + JOIN 科室名）",
     "SELECT d.name, COUNT(*) AS cnt FROM medical_staff s JOIN departments_wards d "
     "ON s.department_id = d.dept_ward_id WHERE s.job_title LIKE '%医师%' GROUP BY d.name"),
    ("healthcare", "各类就诊类型的数量",
     "SELECT encounter_type, COUNT(*) AS cnt FROM medical_encounters GROUP BY encounter_type"),
    ("telecom", "各产品类型的订购数量",
     "SELECT p.product_type, COUNT(*) AS cnt FROM subscriptions s JOIN products p "
     "ON s.product_id = p.product_id GROUP BY p.product_type"),
    ("finance", "客户总数",
     "SELECT COUNT(*) AS cnt FROM clients"),
]


@pytest.mark.parametrize("domain,question,sql", GOLDEN_SQL,
                         ids=[f"{d}-{q[:12]}" for d, q, _ in GOLDEN_SQL])
def test_golden_sql_executes(domain, question, sql):
    """黄金 SQL 必须能在真实库执行且返回非空结果（防数据/结构变化破坏能力）"""
    r = execute_query(sql, domain=domain)
    assert r["columns"], f"无列返回: {sql}"
    assert not is_empty_result(r["rows"]), f"黄金 SQL 返回 0 行（可能数据/结构变化）: {sql}"


def test_golden_sql_doctor_count_positive():
    """医生统计应 >0 且不等于全院员工（防止退回不过滤的旧行为）"""
    r = execute_query(
        "SELECT COUNT(*) FROM medical_staff WHERE job_title LIKE '%医师%'",
        domain="healthcare")
    doctors = r["rows"][0][0]
    all_staff = execute_query("SELECT COUNT(*) FROM medical_staff", domain="healthcare")["rows"][0][0]
    assert doctors > 0
    assert doctors < all_staff
