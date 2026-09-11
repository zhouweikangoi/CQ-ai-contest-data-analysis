"""
LLM 语义回归（SEMANTIC_REGRESSION=1 启用）——补"LLM 生成质量无自动回归"的洞

与"链路冒烟"（test_llm_smoke，断言可执行/有结果）不同，本层断言**结果集的
语义特征**（不比对 SQL 文本），可抓"医师过滤丢失、值幻觉、粒度漂移"这类
prompt/few-shot 改动引入的语义回归。

非确定性处理：每题跑 2 次，两次都失败才判失败（一次通过=LLM 抖动，
真漂移=稳定错误，必然两次全挂）→ 低误报。
成本：约 12 题 × 2 次 LLM 调用，发版前/改动 prompt 或 few-shot 后必跑。
"""
import asyncio
import os
import re
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

pytestmark = pytest.mark.skipif(
    os.getenv("SEMANTIC_REGRESSION") != "1",
    reason="语义回归需 SEMANTIC_REGRESSION=1（费 API，改 prompt/few-shot 后手动跑）")

from config import Config  # noqa: E402
from api.ask import ask, AskRequest  # noqa: E402


def _total_staff() -> int:
    # 绝对路径（不依赖 cwd）
    c = sqlite3.connect(f"file:{Config.get_db_path('healthcare')}?mode=ro", uri=True)
    n = c.execute("SELECT COUNT(*) FROM medical_staff").fetchone()[0]
    c.close()
    return n


def _run(question: str, domain: str):
    return asyncio.run(ask(AskRequest(question=question, domain=domain)))


# ── 每题：问题 / 域 / 结果特征断言函数（抛 AssertionError 即失败） ──
CASES = []


def _assert_doctor(res):
    """各科室医生人数：必须过滤医师（总数 < 全院员工），且非 0"""
    assert not res.error, res.error
    rows = res.rows or []
    assert rows, "结果空"
    total = sum(r[1] for r in rows if len(r) > 1 and isinstance(r[1], (int, float)))
    staff = _total_staff()
    assert 0 < total < staff, f"医生数 {total} 未落在 (0, {staff}) —— 医师过滤疑似丢失"


def _assert_risk_level(res):
    """各风险等级分布：应恰为库中真实枚举（≤6 行、无 0 行假结论）"""
    assert not res.error, res.error
    assert (res.row_count or 0) > 0, "0 行假结论"
    assert len(res.rows or []) <= 6


def _assert_monthly(res):
    """每月交易笔数：首列须是 YYYY-MM 时间形态"""
    assert not res.error, res.error
    rows = res.rows or []
    assert rows, "结果空"
    ok = all(re.match(r"^\d{4}-\d{2}$", str(r[0])) for r in rows[:5])
    assert ok, f"首列非月份格式: {rows[0]}"


def _assert_ratio(res):
    """占比/率类：结果值 ∈ [0,100]（比率 0.25 或百分数 25.32 都是有效表达，
    且必须 > 0，排除 0 行假结论）"""
    assert not res.error, res.error
    rows = res.rows or []
    assert rows, "结果空"
    v = float(rows[0][0])
    assert 0 < v <= 100, f"占比 {v} 不在 (0,100]"


def _assert_top5(res):
    """前 5 名：行数≤5 且数值列降序"""
    assert not res.error, res.error
    rows = res.rows or []
    assert 0 < len(rows) <= 5, f"行数 {len(rows)} 越界"
    idx = (res.columns or []).index("total_assets") if "total_assets" in (res.columns or []) else None
    if idx is not None and len(rows) >= 2:
        vals = [float(r[idx]) for r in rows]
        assert vals == sorted(vals, reverse=True), f"未降序: {vals}"


def _assert_blood(res):
    """血型分布：值须属于真实血型集合（防值/列幻觉）；None 分组值合法"""
    assert not res.error, res.error
    rows = res.rows or []
    assert rows, "结果空"
    real = {"A", "B", "O", "AB", None, "", "unknown"}
    bad = [r[0] for r in rows if r[0] not in real and str(r[0]) not in real]
    assert not bad, f"非真实血型值: {bad[:4]}"


def _assert_join_type(res):
    """各产品类型订购数量：列含 product_type 且行数=真实类型数（≤8）"""
    assert not res.error, res.error
    assert "product_type" in (res.columns or []), f"列缺失: {res.columns}"
    assert 0 < (res.row_count or 0) <= 8


CASES = [
    ("healthcare", "统计各科室的医生人数", _assert_doctor),
    ("finance", "统计各风险等级的客户数量", _assert_risk_level),
    ("finance", "每月的交易笔数", _assert_monthly),
    ("finance", "机构客户占总客户的比例", _assert_ratio),
    ("finance", "总资产最高的前5名客户", _assert_top5),
    ("healthcare", "按血型统计患者数量", _assert_blood),
    ("telecom", "各产品类型的订购数量", _assert_join_type),
    ("finance", "各币种的产品数量分布", _assert_risk_level),
    ("bank_marketing", "各婚姻状况的平均年龄", _assert_risk_level),
    ("bank_marketing", "营销成功率是多少", _assert_ratio),
]


@pytest.mark.parametrize("domain,question,checker", CASES,
                         ids=[f"{d}-{q[:10]}" for d, q, _ in CASES])
def test_semantic_regression(domain, question, checker):
    """结果特征断言；跑 2 次容忍 LLM 抖动，两次全挂=语义漂移"""
    last_err = None
    for _ in range(2):
        try:
            checker(_run(question, domain))
            return
        except AssertionError as e:
            last_err = e
    pytest.fail(f"语义回归失败（2 次均错）: {question} -> {last_err}")
