"""报告生成的数字接地信号

背景：决策报告是「多子查询 + LLM 汇总」的产物，此前没有任何数字回查——
模型在报告里写一个不存在的增长率，前端与日志都无痕迹。对话摘要已有
`summary_numbers_grounded` 硬护栏（对不上就丢摘要），报告是主交付物不能丢，
所以改为随结果返回可溯源比例（`grounding`），由调用方决定是否提示。

这组测试锁三件事：
1. 编造数字必须被识别（ok=False）
2. 溯源底池必须是**全部**子查询结果，不能只用展示的那一个
3. 失败路径也要带 grounding 字段，避免前端读到 None 崩
"""
from __future__ import annotations

import asyncio

from core import report as report_mod


def test_grounding_accepts_numbers_from_rows():
    rows = [[100.0, 200.0]]
    g = report_mod._grounding("最大 200，最小 100。", rows)
    assert g["numbers"] == 2
    assert g["supported"] == 2
    assert g["ok"] is True


def test_grounding_rejects_fabricated_numbers():
    rows = [[100.0, 200.0]]
    g = report_mod._grounding("预计增长 87.5%，风险敞口下降 63.2%，效率提升 41.9%", rows)
    assert g["numbers"] == 3
    assert g["supported"] == 0
    assert g["ratio"] == 0.0
    assert g["ok"] is False


def test_grounding_empty_report_passes():
    g = report_mod._grounding("", [])
    assert g["numbers"] == 0
    assert g["ok"] is True


def test_generate_report_grounding_pools_all_subqueries(monkeypatch):
    """数字只出现在第 2 个子查询的结果里，也必须算可溯源。"""
    async def fake_decompose(question, domain):
        return ["子问题甲", "子问题乙"]

    async def fake_exec(question, domain, max_fix_retries=2):
        rows = [[11.0]] if "甲" in question else [[987654.0]]
        return {"sql": f"SELECT 1 -- {question}", "columns": ["c"], "rows": rows, "error": None}

    async def fake_llm(messages, **kwargs):
        return "## 结论\n关键指标为 987654，另有 11。"

    monkeypatch.setattr(report_mod, "_decompose", fake_decompose)
    monkeypatch.setattr(report_mod, "_execute_sub_query", fake_exec)
    monkeypatch.setattr(report_mod, "call_deepseek", fake_llm)

    r = asyncio.run(report_mod.generate_report("随便问问", domain="finance"))
    assert r["error"] is None
    # 展示用的 rows 只来自第一个成功的子查询
    assert r["rows"] == [[11.0]]
    # 但溯源底池含第 2 个子查询，两个数字都能对上
    assert r["grounding"]["numbers"] == 2
    assert r["grounding"]["supported"] == 2
    assert r["grounding"]["ok"] is True


def test_generate_report_marks_hallucinated_numbers(monkeypatch):
    async def fake_decompose(question, domain):
        return ["子问题甲"]

    async def fake_exec(question, domain, max_fix_retries=2):
        return {"sql": "SELECT 1", "columns": ["c"], "rows": [[5.0]], "error": None}

    async def fake_llm(messages, **kwargs):
        return "规模增长 45.6%，利润率提升 12.3%，客户数增加 78.9%。"

    monkeypatch.setattr(report_mod, "_decompose", fake_decompose)
    monkeypatch.setattr(report_mod, "_execute_sub_query", fake_exec)
    monkeypatch.setattr(report_mod, "call_deepseek", fake_llm)

    r = asyncio.run(report_mod.generate_report("随便问问", domain="finance"))
    assert r["grounding"]["ok"] is False
    assert r["grounding"]["supported"] == 0


def test_generate_report_error_path_has_grounding(monkeypatch):
    async def fake_decompose(question, domain):
        return []

    async def fake_exec(question, domain, max_fix_retries=2):
        return {"sql": "", "columns": [], "rows": [], "error": "查询失败"}

    monkeypatch.setattr(report_mod, "_decompose", fake_decompose)
    monkeypatch.setattr(report_mod, "_execute_sub_query", fake_exec)

    r = asyncio.run(report_mod.generate_report("随便问问", domain="finance"))
    assert r["error"]
    assert r["grounding"]["numbers"] == 0
    assert r["grounding"]["ok"] is True
