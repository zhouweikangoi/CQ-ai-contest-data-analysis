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
    ("finance", "机构客户占比",
     "SELECT CAST(SUM(CASE WHEN client_type = '机构' THEN 1 ELSE 0 END) AS REAL) / COUNT(*) AS ratio FROM clients"),
    ("finance", "各币种产品数",
     "SELECT currency, COUNT(*) AS cnt FROM products GROUP BY currency"),
    ("finance", "信用评级分布",
     "SELECT credit_rating, COUNT(*) AS cnt FROM counterparties GROUP BY credit_rating"),
    ("healthcare", "按血型统计患者数",
     "SELECT blood_type, COUNT(*) AS cnt FROM patient_master_index GROUP BY blood_type"),
    ("healthcare", "各医嘱类型执行量",
     "SELECT order_type, COUNT(*) AS cnt FROM medical_orders GROUP BY order_type"),
    ("healthcare", "设备总使用时长（分钟）",
     "SELECT equipment_id, SUM(duration_minutes) AS total_min FROM medical_equipment_usage GROUP BY equipment_id"),
    ("healthcare", "各费用项目类型总额",
     "SELECT item_type, SUM(net_amount) AS total FROM billing_transactions GROUP BY item_type"),
    ("healthcare", "男女患者数量",
     "SELECT gender, COUNT(*) AS cnt FROM patient_master_index GROUP BY gender"),
    ("telecom", "用户类型分布",
     "SELECT customer_type, COUNT(*) AS cnt FROM customers GROUP BY customer_type"),
    ("telecom", "5G 套餐订购数",
     "SELECT COUNT(*) AS cnt FROM subscriptions s JOIN products p ON s.product_id = p.product_id WHERE p.product_name LIKE '%5G%'"),
    ("telecom", "各账期账单总额",
     "SELECT billing_month, SUM(base_plan_fee) AS total FROM monthly_bills GROUP BY billing_month"),
    ("telecom", "服务渠道分布",
     "SELECT service_channel, COUNT(*) AS cnt FROM service_records GROUP BY service_channel"),
    ("telecom", "通信类型详单量",
     "SELECT call_type, COUNT(*) AS cnt FROM cdr_detail GROUP BY call_type"),
    ("bank_marketing", "各职业客户数",
     "SELECT job, COUNT(*) AS cnt FROM bank_marketing GROUP BY job"),
    ("bank_marketing", "营销成功率（y=yes 占比）",
     "SELECT CAST(SUM(CASE WHEN y = 'yes' THEN 1 ELSE 0 END) AS REAL) / COUNT(*) AS rate FROM bank_marketing"),
    ("bank_marketing", "各婚姻状况平均年龄",
     "SELECT marital, AVG(age) AS avg_age FROM bank_marketing GROUP BY marital"),
    ("bank_marketing", "各联系方式营销量",
     "SELECT contact, COUNT(*) AS cnt FROM bank_marketing GROUP BY contact"),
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


# ── 4. 多轮结构化历史（结果元信息注入，供指代理解） ──

def test_session_history_has_result_meta():
    """add_turn 带 meta 时，历史 assistant 含结果行数/列名（不只 SQL）"""
    from core.session import add_turn, get_history, new_session_id
    sid = new_session_id()
    add_turn(sid, "统计各风险等级的客户数量",
             "SELECT risk_level, COUNT(*) AS cnt FROM clients GROUP BY risk_level",
             {"row_count": 5, "columns": ["risk_level", "cnt"], "intent": "chat"})
    h = get_history(sid)
    assert len(h) == 2
    assert "SQL:" in h[1]["content"]
    assert "5 行" in h[1]["content"] and "risk_level" in h[1]["content"]


# ── 5. 游客会话持久化（SQLite 落库，重启不丢） ──

def test_session_persistence_truncation():
    from core import session
    sid = session.new_session_id()
    for i in range(5):
        session.add_turn(sid, f"q{i}", f"SELECT {i}", {"row_count": i, "columns": ["a"], "intent": "chat"})
    h = session.get_history(sid)
    assert len(h) == session.MAX_TURNS * 2
    assert h[0]["content"] == "q2"  # 保留最近 3 轮
    assert "结果:" in h[-1]["content"]  # 结构化 meta
    session.clear_session(sid)
    assert session.get_history(sid) == []


# ── 6. 列范围/格式提示（治"猜值导致 0 行"：相对时间 / 超范围值 / JSON 格式） ──
# 背景：全量 680 题测评发现 13 个 0 行结果，其中
#   - 相对时间题用 date('now') 过滤（数据是静态快照，now 远超数据范围）
#   - billing_cycle 猜成 31（实际 1~28）
#   - asset_allocation 猜成 "股票":8（实际 {"股票": 0.8}）
# 数值都应为 JSON 表示（80% → 0.8），故注入真实格式样例

def _all_hints(domain: str) -> dict:
    from core.text2sql import _load_table_ranges, clear_column_values_cache, get_table_schemas
    clear_column_values_cache(domain)
    merged: dict = {}
    for s in get_table_schemas(domain):
        merged.update(_load_table_ranges(domain, s["table_name"], s["columns"]))
    return merged


def test_date_columns_inject_data_time_range():
    hints = _all_hints("telecom")
    recharge = hints.get("last_recharge_date", "")
    assert "数据时间范围" in recharge, "日期列必须注入数据时间范围"
    assert "2025" in recharge  # 数据集中在 2025 年


def test_money_columns_not_misjudged_as_date():
    # 回归：avg_monthly_spend 含 "monthly" 曾被误判为日期列并注入"数据时间范围"
    hints = _all_hints("telecom")
    for col, hint in hints.items():
        if "spend" in col or "amount" in col or "fee" in col or "assets" in col:
            assert "数据时间范围" not in hint, f"{col} 是金额列，不应带时间范围说明"


def test_integer_enum_column_injects_range():
    hints = _all_hints("telecom")
    # 整数枚举列（如账期 1~28、在网月数）应注入区间，避免模型猜超范围值
    ranged = [c for c, h in hints.items() if "~" in h and "时间范围" not in h]
    assert ranged, "应至少有一个整数列注入取值区间"


def test_json_column_injects_format_sample():
    hints = _all_hints("finance")
    sample = hints.get("asset_allocation", "")
    assert '"股票"' in sample and "0.8" in sample, "JSON 列应注入真实格式样例"


def test_build_table_context_contains_range_hint():
    from core.text2sql import build_table_context, clear_column_values_cache
    clear_column_values_cache("telecom")
    ctx = build_table_context("telecom", "列出最近3个月有活动的用户")
    assert "字段参考" in ctx
    assert "数据时间范围" in ctx


# ── 7. SQL 执行超时（两档预算：快速失败触发改写 / 宽松兜底保交付） ──
# 背景：金融"预警组合最新一期"题的相关子查询实测要 87~99 秒；而 risk_metrics
# 只有 10 万行、全表聚合仅 0.03s——慢的根因是写法（外层每行重跑一次子查询），
# 不是数据量。超时必须真正中断（SQLite 无 query_timeout pragma），并且要能把
# 慢查询与普通错误区分开去走"语义等价改写"。

def test_execute_query_timeout_raises_query_timeout_error():
    """超预算的慢查询必须在短时间内被中断（笛卡尔积不设超时会跑几分钟）"""
    import time
    from core.db import QueryTimeoutError

    t0 = time.time()
    with pytest.raises(QueryTimeoutError) as ei:
        execute_query("SELECT COUNT(*) FROM risk_metrics a, risk_metrics b",
                      domain="finance", timeout=0.05)
    assert time.time() - t0 < 10, "progress handler 未及时中断"
    assert "被中断" in str(ei.value)


def test_execute_query_custom_budget_does_not_break_normal_query():
    """自定义预算不影响正常查询（避免误伤）"""
    r = execute_query("SELECT COUNT(*) FROM clients", domain="finance", timeout=30)
    assert r["rows"] and r["rows"][0][0] > 0


def test_two_tier_budgets_configured():
    """两档预算：最终执行必须比快速失败宽松（否则"正确但慢"会被误判失败）"""
    from config import Config
    assert Config.SQL_TIMEOUT_SECONDS > 0
    assert Config.SQL_TIMEOUT_EXECUTE_SECONDS > Config.SQL_TIMEOUT_SECONDS


def test_column_minimality_rule_present():
    """规则 6③/④（最小列集、不为"显示名称"而 JOIN 维度表）是 f06/t08/t11 从
    "行数一致"升到"完全匹配"的唯一原因（45 题 exact 71.1% → 77.8%，零退步）。
    这三题一旦回落，说明规则被删或措辞被稀释，故用断言锁住关键措辞与反例。

    配套判据（见技术文档 7.13）：改动后逐题 diff 只许向上；出现一升一降即视为
    "规则写的是特例而非规律"，应撤回。"""
    from core.text2sql import SYSTEM_PROMPT

    # 两条指令本身
    assert "不要为了" in SYSTEM_PROMPT and "JOIN" in SYSTEM_PROMPT
    assert "只返回点名的名称列" in SYSTEM_PROMPT
    # 三条反例（模型靠"哪种写法是错的"识别口径，去掉反例等于只给方向不给边界）
    for case in ("每个客户经理管理的客户数量", "欠费金额最高的10个客户", "各科室医生人数"):
        assert case in SYSTEM_PROMPT, f"缺少反例：{case}"


def test_preaggregate_join_rewrite_fast_and_correct():
    """慢相关子查询的安全改写模板：先分组聚合再 JOIN（不是把 WHERE 挪进
    窗口函数 PARTITION——那会改变语义，实测同一题 15 行 → 355 行）"""
    sql = (
        "SELECT c.client_name, p.portfolio_code, rm.max_drawdown "
        "FROM risk_metrics rm "
        "JOIN (SELECT portfolio_id, MAX(calc_date) AS mx FROM risk_metrics "
        "      GROUP BY portfolio_id) m "
        "  ON rm.portfolio_id = m.portfolio_id AND rm.calc_date = m.mx "
        "JOIN portfolios p ON rm.portfolio_id = p.portfolio_id "
        "JOIN clients c ON p.client_id = c.client_id "
        "WHERE rm.is_alert = 1")
    r = execute_query(sql, domain="finance", timeout=10)
    assert r["rows"], "改写后应返回结果（原相关子查询写法要 87~99s，会超快速预算）"


def test_rewrite_slow_sql_prompt_requires_semantic_equivalence(monkeypatch):
    """慢查询改写：提示词必须要求语义等价；原样返回视为改写失败（走宽松兜底）"""
    import asyncio
    from api.ask import _rewrite_slow_sql

    seen = {}

    async def fake_fix_same(question, bad_sql, error_msg, domain="finance", **kw):
        seen["msg"] = error_msg
        return {"sql": bad_sql, "error": None}  # 原样返回 → 改写无效

    monkeypatch.setattr("core.text2sql.fix_sql", fake_fix_same)
    assert asyncio.run(_rewrite_slow_sql("q", "SELECT 1", "超时", "finance")) == ""
    # 提示词必须交代实测踩过的三个语义陷阱：过滤条件下推、窗口函数丢并列行
    assert "等价" in seen["msg"] and "一致" in seen["msg"]
    assert "外层" in seen["msg"] and "不能把外层" in seen["msg"], "必须禁止把外层条件下推"
    assert "ROW_NUMBER" in seen["msg"], "必须警告窗口函数会丢并列行"

    async def fake_fix_new(question, bad_sql, error_msg, domain="finance", **kw):
        return {"sql": "SELECT 2", "error": None}

    monkeypatch.setattr("core.text2sql.fix_sql", fake_fix_new)
    assert asyncio.run(_rewrite_slow_sql("q", "SELECT 1", "超时", "finance")) == "SELECT 2"


def test_rewrite_slow_sql_swallows_fix_errors(monkeypatch):
    """改写链路自身异常不能冒泡（调用方要能继续走宽松预算兜底）"""
    import asyncio
    from api.ask import _rewrite_slow_sql

    async def boom(*a, **kw):
        raise RuntimeError("LLM 不可用")

    monkeypatch.setattr("core.text2sql.fix_sql", boom)
    assert asyncio.run(_rewrite_slow_sql("q", "SELECT 1", "超时", "finance")) == ""
