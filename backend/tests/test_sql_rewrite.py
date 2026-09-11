"""
确定性 SQL 改写回归：
"每组最新一条"的相关子查询 → 行值 IN 聚合（语义严格等价，不调 LLM）。

背景：金融 #277 / 医疗 #167 两条提交 SQL 实测 25s 超时（原 SQL 150s 都跑不完），
根因是相关子查询被逐行重复执行。LLM 改写不可靠（会把外层条件下推进聚合子查询，
同一题 15 行变 355 行；也会用 ROW_NUMBER 丢并列行），因此用确定性改写。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.db import execute_query
from core.sql_rewrite import rewrite_latest_per_group

# 提交文件里的原慢 SQL（金融 #277，外层过滤条件必须留在最外层）
SLOW_FINANCE = (
    "SELECT c.client_name, p.portfolio_code, rm.max_drawdown "
    "FROM risk_metrics rm JOIN portfolios p ON rm.portfolio_id = p.portfolio_id "
    "JOIN clients c ON p.client_id = c.client_id "
    "WHERE rm.is_alert = 1 AND rm.calc_date = ("
    "SELECT MAX(calc_date) FROM risk_metrics WHERE portfolio_id = rm.portfolio_id)")

# 医疗 #167（三表 JOIN + 相关子查询）
SLOW_HEALTHCARE = (
    "SELECT e.patient_id, e.encounter_date, d.name AS department_name, "
    "s.staff_name AS doctor_name FROM medical_encounters e "
    "JOIN departments_wards d ON e.department_id = d.dept_ward_id "
    "JOIN medical_staff s ON e.doctor_id = s.staff_id "
    "WHERE e.encounter_date = ("
    "SELECT MAX(encounter_date) FROM medical_encounters WHERE patient_id = e.patient_id)")


def test_rewrite_finance_latest_snapshot_equivalent():
    """#277：改写后必须与原语义一致（15 行），且不再含相关子查询形态"""
    new, n = rewrite_latest_per_group(SLOW_FINANCE)
    assert n == 1
    assert "IN (SELECT portfolio_id, MAX(calc_date)" in new
    assert "rm.is_alert = 1" in new, "外层过滤条件必须原样保留在最外层"
    assert "= (SELECT" not in new, "相关子查询形态必须被消除"

    r = execute_query(new, domain="finance", timeout=10)
    assert len(r["rows"]) == 15, "语义被改变（下推过滤会变成 355 行）"


def test_rewrite_healthcare_latest_visit_equivalent():
    """#167：改写后与原语义一致（47495 行，RANK 独立复核过）"""
    new, n = rewrite_latest_per_group(SLOW_HEALTHCARE)
    assert n == 1
    assert "(e.patient_id, e.encounter_date) IN (" in new

    # 用 COUNT 包一层：execute_query 会自动追加 LIMIT 1000（结果集截断）
    r = execute_query(f"SELECT COUNT(*) FROM ({new})", domain="healthcare", timeout=10)
    assert r["rows"][0][0] == 47495


def test_rewrite_is_idempotent():
    """幂等：改写结果再次传入不应再变（执行路径会重复调用）"""
    once, n1 = rewrite_latest_per_group(SLOW_FINANCE)
    twice, n2 = rewrite_latest_per_group(once)
    assert n1 == 1 and n2 == 0 and once == twice


def test_rewrite_preserves_extra_subquery_conditions():
    """子查询自带的条件必须保留在聚合内部（它属于子查询语义）"""
    sql = ("SELECT * FROM t x WHERE x.a = "
           "(SELECT MAX(b) FROM u WHERE k = x.k AND flag = 1)")
    new, n = rewrite_latest_per_group(sql)
    assert n == 1
    assert "WHERE flag = 1 GROUP BY k" in new


def test_rewrite_skips_ambiguous_forms():
    """无法证明等价的形态一律不动（宁可不优化也不能改错语义）"""
    cases = [
        # 未限定外层列 → 关联关系不明确
        "SELECT * FROM t WHERE a = (SELECT MAX(b) FROM u WHERE k = a)",
        # 子表有别名但子查询内用表名限定 → 前缀不匹配
        "SELECT * FROM t x WHERE x.a = (SELECT MAX(u.b) FROM u uu WHERE uu.k = x.k)",
        # 聚合列引用外层别名 → 不是子表聚合
        "SELECT * FROM t x WHERE x.a = (SELECT MAX(x.b) FROM u WHERE k = x.k)",
        # 两条关联条件 → 超出可证明范围
        "SELECT * FROM t x WHERE x.a = (SELECT MAX(b) FROM u WHERE k = x.k AND k2 = x.k)",
        # 子查询 WHERE 含括号（函数/嵌套）→ 直接跳过
        "SELECT * FROM t x WHERE x.a = (SELECT MAX(b) FROM u WHERE k = x.k AND f(g) = 1)",
        # 普通查询
        "SELECT COUNT(*) FROM clients",
    ]
    for sql in cases:
        new, n = rewrite_latest_per_group(sql)
        assert n == 0 and new == sql, f"不应改写: {sql}"


def test_rewrite_handles_min_and_aliased_subtable():
    """MIN 与子表别名（带前缀引用）也应支持"""
    sql = ("SELECT * FROM t x WHERE x.a = "
           "(SELECT MIN(uu.b) FROM u uu WHERE uu.k = x.k)")
    new, n = rewrite_latest_per_group(sql)
    assert n == 1
    assert "MIN(uu.b)" in new and "GROUP BY uu.k" in new
