"""
LLM 端到端冒烟（默认跳过）：LLM_SMOKE=1 python -m pytest tests/test_llm_smoke.py -q
真实调 DeepSeek，验证"提问 → SQL 生成 → 执行"主链路的关键特征。
适合提交前手动回归；CI/日常不跑（费 API）。
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

pytestmark = pytest.mark.skipif(
    os.getenv("LLM_SMOKE") != "1", reason="LLM 冒烟需 LLM_SMOKE=1（费 API，手动跑）")

from api.ask import AskRequest  # noqa: E402
from core.llm import call_deepseek  # noqa: E402

# (域, 问题, SQL 必须含的特征)
CASES = [
    ("finance", "统计不同客户类型的客户数量", "client_type"),
    ("finance", "各产品类型的交易总金额", "product_type"),
    ("finance", "统计各风险等级的客户数量", "risk_level"),
    ("finance", "最近30天的交易笔数", None),  # 应被自适应修复（非 date('now') 0 行）
    ("healthcare", "统计各科室的医生人数", "医师"),
    ("healthcare", "各类就诊类型的数量", "encounter_type"),
    ("telecom", "各产品类型的订购数量", "product_type"),
]


def test_llm_reachable():
    """DeepSeek API 可达"""
    import asyncio
    r = asyncio.run(call_deepseek([{"role": "user", "content": "说'好'一个字"}], max_tokens=5))
    assert "好" in r


@pytest.mark.parametrize("domain,question,feature", CASES,
                         ids=[f"{d}-{q[:10]}" for d, q, _ in CASES])
def test_ask_end_to_end(domain, question, feature):
    """提问 → 无 error；SQL 含关键特征；结果非空或带 notice（0 行场景有提示）"""
    import asyncio
    from api.ask import ask
    resp = asyncio.run(ask(AskRequest(question=question, domain=domain)))
    assert not resp.error, f"error: {resp.error}"
    sql = resp.sql or ""
    assert sql, "未生成 SQL"
    if feature:
        assert feature in sql, f"SQL 缺特征 {feature}: {sql}"
    rows = resp.rows or []
    if not rows:
        assert resp.notice, f"0 行结果但无 notice（静默假结论）: {sql}"
