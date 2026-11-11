"""
asof 降级与相对时间口径披露的单元测试（不调 LLM）

覆盖：
- 登记域未被重传 → 手调基准日优先（get_domain_asof）
- clear_column_values_cache（上传路径）→ 登记域降级为动态扫描
- get_query_asof 按 SQL 引用的表推定（查询级锚定）
- rewrite_date_now 在降级域上按查询表锚定改写
- relative_time_notice 触发与抑制（绝对日期/新鲜数据/无日期锚点/无相对词）
"""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import text2sql as t2s  # noqa: E402

SQL_ANCHORED = ("SELECT COUNT(*) FROM transactions "
                "WHERE trade_time >= date('2025-11-28', '-30 days')")


@pytest.fixture(autouse=True)
def _reset_demotion():
    """每个用例前后恢复未降级初态（正常流程只有进程重启才回到该态）"""
    t2s._asof_demoted.clear()
    t2s._asof_cache.clear()
    yield
    t2s._asof_demoted.clear()
    t2s._asof_cache.clear()


def test_registered_domain_uses_handtuned_asof():
    assert t2s.get_domain_asof("finance") == "2025-11-28"
    assert t2s.get_domain_asof("telecom") == "2025-12-16"
    assert t2s.get_query_asof("SELECT * FROM transactions", "finance") == "2025-11-28"


def test_clear_cache_demotes_registered_domain():
    t2s.clear_column_values_cache("finance")  # 模拟上传路径的数据重传
    # 降级后手调值失效，走全表扫描（settlement_date 2025-12-01）
    assert t2s.get_domain_asof("finance") == "2025-12-01"
    # 其他域不受影响
    assert t2s.get_domain_asof("telecom") == "2025-12-16"


def test_query_asof_anchors_to_sql_tables():
    t2s.clear_column_values_cache("finance")
    q1 = t2s.get_query_asof(
        "SELECT * FROM transactions WHERE trade_time >= date('now', '-30 days')", "finance")
    q2 = t2s.get_query_asof("SELECT * FROM clients", "finance")
    # transactions.settlement_date=2025-12-01；clients.register_date=2025-11-30
    assert q1 == "2025-12-01"
    assert q2 == "2025-11-30"


def test_rewrite_date_now_query_scoped():
    sql = "SELECT * FROM clients WHERE register_date >= date('now', '-30 days')"
    t2s.clear_column_values_cache("finance")
    fixed, n = t2s.rewrite_date_now(sql, "finance")
    assert fixed == ("SELECT * FROM clients "
                     "WHERE register_date >= date('2025-11-30', '-30 days')")
    assert n == 1

    # 未降级域仍用手调值
    t2s._asof_demoted.clear()
    t2s._asof_cache.clear()
    fixed, n = t2s.rewrite_date_now(sql, "finance")
    assert fixed == ("SELECT * FROM clients "
                     "WHERE register_date >= date('2025-11-28', '-30 days')")


def test_relative_time_notice_fires():
    notice = t2s.relative_time_notice("最近30天的交易笔数", "finance", SQL_ANCHORED)
    assert "2025-11-28" in notice
    assert "基准" in notice


def test_relative_time_notice_suppressed():
    # 无相对时间词
    assert t2s.relative_time_notice("交易笔数是多少", "finance", SQL_ANCHORED) == ""
    # 问题自带绝对日期 → 无歧义
    assert t2s.relative_time_notice("2024年3月的交易笔数", "finance", SQL_ANCHORED) == ""
    # SQL 无日期锚点（纯 COUNT）→ 披露无意义
    assert t2s.relative_time_notice("现在有多少客户", "finance",
                                    "SELECT COUNT(*) FROM clients") == ""


def test_relative_time_regex_no_false_positive():
    # "当前状态"是列名语境，不是相对时间
    assert t2s._RELATIVE_TIME_RE.search("查看客户当前状态") is None
    assert t2s._RELATIVE_TIME_RE.search("最近一个月的消费") is not None
    assert t2s._RELATIVE_TIME_RE.search("本月坏账金额") is not None
    assert t2s._RELATIVE_TIME_RE.search("距今超过3年的组合") is not None


def test_relative_time_notice_fresh_data(monkeypatch):
    today = date.today().isoformat()
    monkeypatch.setattr(t2s, "get_query_asof", lambda s, d: today)
    monkeypatch.setattr(t2s, "get_domain_asof", lambda d: today)
    # 数据新鲜（≤7天）→ 两种解释重合，不提示
    assert t2s.relative_time_notice("最近30天的交易", "finance", SQL_ANCHORED) == ""
    monkeypatch.setattr(t2s, "get_query_asof", lambda s, d: "2024-01-01")
    monkeypatch.setattr(t2s, "get_domain_asof", lambda d: "2024-01-01")
    # 无 sql 时按域级 asof 披露
    assert "2024-01-01" in t2s.relative_time_notice("最近30天的交易", "finance")


# ── 时间口径识别已放宽：早期只认 date('...') 与日期字面量，漏掉这些真实写法 ──

@pytest.mark.parametrize("sql", [
    # strftime 按年月分组（没有字面量日期，却完全落在时间口径上）
    "SELECT strftime('%Y-%m', trade_time) AS ym, COUNT(*) FROM transactions GROUP BY ym",
    # 时间列最大值做锚点（最常见的"最近 N 天"写法）
    "SELECT COUNT(*) FROM transactions WHERE trade_time >= "
    "(SELECT MAX(trade_time) FROM transactions)",
    # CURRENT_DATE 关键字
    "SELECT COUNT(*) FROM clients WHERE register_date <= CURRENT_DATE",
    # julianday 差值
    "SELECT julianday('now') - julianday(register_date) FROM clients",
    # BETWEEN 时间区间
    "SELECT COUNT(*) FROM transactions WHERE trade_time BETWEEN '2025-01-01' AND '2025-06-30'",
])
def test_time_anchor_detected_for_common_sql_shapes(sql):
    assert t2s._SQL_TIME_ANCHOR_RE.search(sql), f"未识别为时间口径: {sql}"


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM clients",                      # 纯计数
    "SELECT * FROM products WHERE is_active = 1",         # 状态过滤
    "SELECT risk_level, COUNT(*) FROM clients GROUP BY risk_level",  # 维度分组
])
def test_time_anchor_not_false_positive(sql):
    assert not t2s._SQL_TIME_ANCHOR_RE.search(sql), f"误判为时间口径: {sql}"
