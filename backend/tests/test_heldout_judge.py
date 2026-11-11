# -*- coding: utf-8 -*-
"""held-out 评测的判定逻辑测试。

三件事必须可测，否则"泛化率"就是拍脑袋：
1. 泄漏判定能否区分"同解法"与"同字段不同聚合"；
2. 判定四档（exact/result/resultset/rowcount/fail）不误判；
3. "按月聚合先截断到月"这条规则确实进了三域的系统提示词（不绑条号，
   规则条数会随提示词整理变动）。
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND.parent / "scripts"))

import pytest  # noqa: E402

import run_benchmark_heldout as H  # noqa: E402
from core.text2sql import build_system_prompt  # noqa: E402


# ─── SQL 操作形状 ──────────────────────────────────────────

def test_struct_sig_distinguishes_different_agg():
    """同字段不同聚合是两道题，形状签名必须不同"""
    a = H.struct_sig("SELECT portfolio_type, AVG(target_return) FROM portfolios GROUP BY portfolio_type")
    b = H.struct_sig("SELECT * FROM portfolios WHERE portfolio_type = '投资顾问' AND target_return > 0.1")
    assert a != b
    assert a[0] == ("AVG",)
    assert b[0] == ()


def test_struct_sig_same_shape_for_equivalent_group():
    a = H.struct_sig("SELECT payment_method, COUNT(*) AS cnt FROM bills GROUP BY payment_method")
    b = H.struct_sig("SELECT payment_status, count(*) FROM bills GROUP BY payment_status")
    assert a[0] == b[0] == ("COUNT",)   # 聚合形状一致
    # 但分组字段不同 → 完整签名仍不同，不会被判成同题
    assert a != b


def test_struct_sig_detects_limit():
    with_limit = H.struct_sig("SELECT a FROM t ORDER BY a DESC LIMIT 10")
    no_limit = H.struct_sig("SELECT a FROM t ORDER BY a DESC")
    assert with_limit[3] is True
    assert no_limit[3] is False


# ─── 泄漏分级 ──────────────────────────────────────────────

def test_leak_level_same_question():
    top = {"question": "统计各科室的就诊人数", "sql": "SELECT department_id, COUNT(*) FROM medical_encounters GROUP BY department_id"}
    lvl, qr, _ = H.leak_level("统计各科室的就诊人数", "SELECT department_id, COUNT(*) FROM medical_encounters GROUP BY department_id", top)
    assert lvl == "same_question"
    assert qr == 1.0


def test_leak_level_payment_field_diff_is_not_dup():
    """payment_method 与 payment_status 只差几个字符，但是不同题——不能被判成同题"""
    exp = "SELECT payment_method, COUNT(*) AS cnt FROM billing_transactions GROUP BY payment_method"
    top = {"question": "统计各支付状态的账单数量",
           "sql": "SELECT payment_status, COUNT(*) AS cnt FROM billing_transactions GROUP BY payment_status"}
    lvl, _, s_ratio = H.leak_level("按支付方式统计账单数量", exp, top)
    assert s_ratio < 0.5          # 标识符 Jaccard 低
    assert lvl == "none"


def test_leak_level_identical_solution_is_dup():
    """换问法但表/列/聚合全同 → 近同题"""
    exp = "SELECT COUNT(*) AS cnt FROM patient_master_index WHERE is_blacklist = 1"
    top = {"question": "看看有多少病人是黑名单用户？",
           "sql": "SELECT COUNT(*) FROM patient_master_index WHERE is_blacklist = 1"}
    lvl, _, s_ratio = H.leak_level("黑名单里的患者一共有多少", exp, top)
    assert s_ratio == 1.0
    assert lvl == "near_dup"


# ─── 判定四档 ──────────────────────────────────────────────

EXP_SQL = "SELECT a, b FROM t ORDER BY a LIMIT 2"


def test_judge_exact():
    """大小写、多余空格、结尾分号不影响 exact"""
    v, _ = H.judge(EXP_SQL, "SELECT  a, b  FROM t ORDER BY a LIMIT 2;", [(1, 2)], [(1, 2)])
    assert v == "exact"


def test_judge_resultset_ignores_row_order():
    v, _ = H.judge(EXP_SQL, "SELECT a, b FROM t ORDER BY b LIMIT 2", [(1, 2), (3, 4)], [(3, 4), (1, 2)])
    assert v == "resultset"


def test_judge_rowcount_when_columns_differ():
    v, _ = H.judge(EXP_SQL, "SELECT a FROM t LIMIT 2", [(1, 2), (3, 4)], [(1,), (3,)])
    assert v == "rowcount"


def test_judge_fail_on_unexecutable():
    v, reason = H.judge(EXP_SQL, "SELECT nope FROM t", [(1,)], None)
    assert v == "fail"
    assert "不可执行" in reason


def test_judge_fail_on_rowcount_mismatch():
    v, _ = H.judge(EXP_SQL, "SELECT a, b FROM t", [(1, 2), (3, 4)], [(1, 2)])
    assert v == "fail"


# ─── 按月聚合必须截断到月（原规则28）────────────────────────

@pytest.mark.parametrize("domain", ["finance", "healthcare", "telecom"])
def test_month_truncation_rule_in_prompt(domain):
    """三域 system prompt 都必须含"按月聚合先截断"这条规则。

    只断言语义，**不绑定条号**：规则从 28 条合并成 17 条时编号会整体前移，
    绑死 "28." 会让一次纯文本整理误报成功能回归。
    """
    prompt = build_system_prompt(domain)
    assert "按时间粒度聚合" in prompt
    assert "substr(列,1,7)" in prompt
    assert "禁止直接 `GROUP BY 该日期列`" in prompt
