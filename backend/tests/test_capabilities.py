"""
能力注册表单测（离线，不调网络、不碰 LLM）

覆盖：
1. manifest 正确加载，5 条声明（4 个可执行能力 + 1 个默认能力）
2. 匹配规则与优先级（与旧 router.classify_intent 行为一致）
3. manifest 缺失/损坏时回退到内置兜底清单，不影响识别
4. dispatch：默认能力返回 None、未知名返回 None、faq 信封正确
5. handler 加载失败 / 执行超时 → fatal 错误结果（不抛异常到接口层）
6. 落库摘要 persist 的形状与旧实现一致
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import capabilities as caps
from core.capabilities import (
    CapabilityContext,
    CapabilityResult,
    FAQ_ANSWER,
    TABLE_QA_NO_MATCH,
)


@pytest.fixture(autouse=True)
def _fresh_registry(monkeypatch):
    """每个用例都从磁盘重新加载一次，避免跨用例污染"""
    monkeypatch.delenv("CAPABILITIES_PATH", raising=False)
    caps.reload()
    yield
    caps.reload()


# ── 1. 清单加载 ──

def test_manifest_loaded():
    items = caps.describe()
    names = [c["name"] for c in items]
    assert names == ["table_qa", "model", "report", "faq", "chat"]
    assert caps.fallback_name() == "chat"
    assert caps.manifest_path().name == "capabilities.json"


def test_manifest_is_valid_json():
    path = Path(__file__).parent.parent / "data" / "capabilities.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["fallback"] == "chat"
    assert len(data["capabilities"]) == 5


def test_only_chat_is_fallback():
    fallbacks = [c["name"] for c in caps.describe() if c["fallback"]]
    assert fallbacks == ["chat"]


# ── 2. 匹配与优先级 ──

@pytest.mark.parametrize("q,expect", [
    ("表格中哪一列被称为谓词", "table_qa"),
    ("预测未来的销售趋势", "model"),
    ("生成一份决策分析报告", "report"),
    ("你有什么功能", "faq"),
    ("你好", "faq"),
    ("统计各客户类型的数量", "chat"),
    ("", "chat"),
])
def test_match(q, expect):
    assert caps.match(q) == expect


def test_priority_table_over_model():
    """同一句话同时含表格与建模特征词 → 表格优先（priority 10 < 20）"""
    assert caps.match("表格中哪一列的趋势最平稳") == "table_qa"


def test_pattern_based_faq_does_not_swallow_data_question():
    # 无"你/系统"锚定 → 数据查询
    assert caps.match("这个产品的功能是什么") == "chat"


def test_disabled_capability_is_skipped(monkeypatch, tmp_path):
    """enabled=false 的能力不参与匹配"""
    data = json.loads((Path(__file__).parent.parent / "data" / "capabilities.json")
                      .read_text(encoding="utf-8"))
    for c in data["capabilities"]:
        if c["name"] == "model":
            c["enabled"] = False
    p = tmp_path / "caps.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("CAPABILITIES_PATH", str(p))
    caps.reload()
    assert caps.match("预测未来的销售趋势") == "chat"


# ── 3. 兜底 ──

def test_missing_manifest_falls_back(monkeypatch, tmp_path):
    monkeypatch.setenv("CAPABILITIES_PATH", str(tmp_path / "nope.json"))
    caps.reload()
    assert caps.match("你有什么功能") == "faq"
    assert caps.match("表格中哪一列被称为谓词") == "table_qa"
    assert caps.match("统计各客户类型的数量") == "chat"


def test_broken_manifest_falls_back(monkeypatch, tmp_path):
    p = tmp_path / "broken.json"
    p.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("CAPABILITIES_PATH", str(p))
    caps.reload()
    assert caps.match("生成一份决策分析报告") == "report"


# ── 4. dispatch 基本行为 ──

def _run(intent, question="你好", **kw):
    return asyncio.run(caps.dispatch(intent, CapabilityContext(question=question, **kw)))


def test_dispatch_returns_none_for_default_capability():
    assert _run("chat", "统计各客户类型的数量") is None


def test_dispatch_returns_none_for_unknown_intent():
    assert _run("no_such_capability") is None


def test_dispatch_faq_envelope():
    r = _run("faq", "你有什么功能")
    assert isinstance(r, CapabilityResult)
    assert r.intent == "faq"
    assert r.fatal is False
    assert r.document == {"intent": "faq", "answer": FAQ_ANSWER}
    assert r.persist == {"question": FAQ_ANSWER}


# ── 5. 失败兜底 ──

def test_handler_load_failure_is_fatal_not_raise(monkeypatch, tmp_path):
    data = json.loads((Path(__file__).parent.parent / "data" / "capabilities.json")
                      .read_text(encoding="utf-8"))
    for c in data["capabilities"]:
        if c["name"] == "faq":
            c["handler"] = "core.no_such_module:_run"
    p = tmp_path / "caps.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("CAPABILITIES_PATH", str(p))
    caps.reload()

    r = _run("faq", "你好")
    assert r is not None and r.fatal is True
    assert r.document["intent"] == "faq"
    assert "暂不可用" in r.document["error"]
    assert r.persist == {"error": r.document["error"]}


def test_handler_timeout_is_fatal(monkeypatch, tmp_path):
    data = json.loads((Path(__file__).parent.parent / "data" / "capabilities.json")
                      .read_text(encoding="utf-8"))
    for c in data["capabilities"]:
        if c["name"] == "faq":
            c["handler"] = "fake:slow"
            c["timeout"] = 0.05
    p = tmp_path / "caps.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("CAPABILITIES_PATH", str(p))
    caps.reload()

    async def slow(ctx):
        await asyncio.sleep(1)
        return CapabilityResult("faq", {"intent": "faq", "answer": "never"})

    caps._HANDLERS["fake:slow"] = slow
    r = _run("faq", "你好")
    assert r is not None and r.fatal is True
    assert "超时" in r.document["error"]


# ── 6. 落库摘要形状 ──

def test_table_qa_no_match_persist(monkeypatch):
    monkeypatch.setattr("core.table_qa.match_question", lambda q: None)
    r = asyncio.run(caps._run_table_qa(CapabilityContext(question="表格里第3列是什么")))
    assert r.fatal is True
    assert r.document["error"] == TABLE_QA_NO_MATCH
    assert r.persist == {"question": "", "error": TABLE_QA_NO_MATCH}


def test_table_qa_matched_persist(monkeypatch):
    monkeypatch.setattr("core.table_qa.match_question",
                        lambda q: {"task": "t", "id": "q1", "question": "原题"})

    async def fake_answer(task, qid, question):
        return {"answer": "谓词", "error": None}

    monkeypatch.setattr("core.table_qa.answer_question", fake_answer)
    r = asyncio.run(caps._run_table_qa(CapabilityContext(question="表格里第3列是什么")))
    assert r.fatal is False
    assert r.document == {"intent": "table_qa", "answer": "谓词",
                          "matched_question": "原题", "error": None}
    assert r.persist == {"question": "谓词", "error": ""}


def test_model_persist_shape(monkeypatch):
    async def fake_analyze(question, domain="finance"):
        return {"summary": "上升", "modeling": {"r2": 0.9},
                "sql": "SELECT 1", "columns": ["a"], "rows": [[1], [2]], "error": None}

    monkeypatch.setattr("core.modeling.analyze", fake_analyze)
    r = asyncio.run(caps._run_model(CapabilityContext(question="预测趋势")))
    assert r.document["intent"] == "model"
    assert r.document["modeling"] == {"r2": 0.9}
    assert r.persist == {"sql": "SELECT 1", "columns": ["a"], "rows": [[1], [2]],
                         "row_count": 2, "error": ""}


def test_report_persist_shape(monkeypatch):
    async def fake_report(question, domain="finance"):
        return {"report": "报告正文", "sql": "SELECT 1",
                "columns": ["a"], "rows": [[1]], "error": None}

    monkeypatch.setattr("core.report.generate_report", fake_report)
    r = asyncio.run(caps._run_report(CapabilityContext(question="生成报告")))
    assert r.document["intent"] == "report"
    assert r.document["report"] == "报告正文"
    assert r.persist == {"sql": "SELECT 1", "columns": ["a"], "rows": [[1]],
                         "row_count": 1, "error": ""}


# ── 7. 与旧 router 的兼容 ──

def test_router_delegates_to_registry():
    from core.router import classify_intent

    assert classify_intent("预测未来的销售趋势") == caps.match("预测未来的销售趋势")
    assert classify_intent("") == "chat"
