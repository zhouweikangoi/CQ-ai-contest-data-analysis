"""演示回放（DEMO_MODE）的单元测试 —— 不调 LLM、不连数据库。

覆盖：
- 问题归一化：标点/空白/全角/大小写/尾部语气词，且不误合并实质不同的问句
- 录制键：跨进程稳定（录制脚本与运行期必须算出同一个 key，否则"录了却命不中"）
- 三档模式：off / auto / replay，非法值降级为 off
- 命中：/ask 与 /ask/stream 都返回录制内容，conversation_id 被清空（不落库）
- 未命中：replay 模式明确报错并**阻止联网**；auto 模式放行真实链路
- 表格题库：按题号命中
"""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.ask import router as ask_router
from api.table_qa import router as table_qa_router
from core import demo_replay as dr

SSE_TWO_EVENTS = [
    'event: intent\ndata: {"intent": "chat"}\n\n',
    'event: result\ndata: {"intent": "chat", "sql": "SELECT 1", '
    '"columns": ["c"], "rows": [[1]], "row_count": 1, "conversation_id": 99}\n\n',
    'event: done\ndata: {}\n\n',
]

RECORDED = {
    "_meta": {"count": 2},
    "items": {
        "finance::统计各风险等级的客户数量": {
            "domain": "finance",
            "question": "统计各风险等级的客户数量",
            "kind": "ask",
            "sse": SSE_TWO_EVENTS,
            "ask": {"intent": "chat", "sql": "SELECT 1", "columns": ["c"],
                    "rows": [[1]], "row_count": 1, "conversation_id": 99},
        },
        "tabqa::table_query::id:q1": {
            "domain": "finance",
            "question": "表格中第1列的列名是什么？",
            "kind": "table_qa",
            "table_qa": {"answer": "客户编号", "route": "direct",
                         "question_id": "q1", "question": "表格中第1列的列名是什么？"},
        },
    },
}


@pytest.fixture
def app_client(tmp_path, monkeypatch):
    """临时录制文件 + 独立 app（只挂 ask / table_qa 路由）"""
    p = tmp_path / "demo_replay.json"
    p.write_text(json.dumps(RECORDED, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("DEMO_REPLAY_PATH", str(p))
    monkeypatch.setenv("DEMO_MODE", "replay")
    # 回放节奏在测试里压到 0，避免每条事件 sleep
    monkeypatch.setattr(dr, "_DELAY_DEFAULT_MS", 0)
    monkeypatch.setattr(dr, "_DELAY_SQL_TOKEN_MS", 0)
    dr._cache, dr._cache_mtime = None, -1.0
    app = FastAPI()
    app.include_router(ask_router, prefix="/api")
    app.include_router(table_qa_router, prefix="/api")
    yield TestClient(app)
    dr._cache, dr._cache_mtime = None, -1.0


# ── 归一化 ──

def test_normalize_ignores_typos_not_meaning():
    a = dr.normalize("统计各风险等级的客户数量")
    assert a == dr.normalize("统计各风险等级的客户数量？")
    assert a == dr.normalize("  统计各风险等级的客户数量。 ")
    assert a == dr.normalize("统计各风险等级的客户数量呢")
    assert a == dr.normalize("统计各风险等级的客户数量，")
    # 全角字母数字 → 半角
    assert dr.normalize("查ＡＢＣ１２３") == dr.normalize("查abc123")


def test_normalize_keeps_different_questions_apart():
    assert dr.normalize("统计各风险等级的客户数量") != dr.normalize("统计各行业的客户数量")
    assert dr.key_of("finance", "客户数量") != dr.key_of("telecom", "客户数量")


def test_key_is_stable_across_processes():
    """录制脚本与运行期必须得到同一个 key（硬编码期望值，防归一化逻辑漂移）"""
    assert dr.key_of("finance", "统计各风险等级的客户数量？") == \
        "finance::统计各风险等级的客户数量"
    assert dr.key_table_qa("table_query", "q1", "随便什么题") == \
        "tabqa::table_query::id:q1"


# ── 模式 ──

@pytest.mark.parametrize("val,expect", [
    ("off", "off"), ("", "off"), ("0", "off"), ("false", "off"),
    ("auto", "auto"), ("replay", "replay"), ("REPLAY", "replay"),
    ("banana", "off"),
])
def test_mode_parsing(monkeypatch, val, expect):
    monkeypatch.setenv("DEMO_MODE", val)
    assert dr.mode() == expect


# ── 命中 ──

def test_ask_replays_recorded_body(app_client):
    r = app_client.post("/api/ask", json={"question": "统计各风险等级的客户数量",
                                          "domain": "finance"})
    assert r.status_code == 200
    body = r.json()
    assert body["sql"] == "SELECT 1"
    assert body["rows"] == [[1]]
    # 回放不落库，绝不能把录制时的旧会话 id 透出去
    assert body["conversation_id"] is None


def test_ask_stream_replays_sse(app_client):
    r = app_client.post("/api/ask/stream", json={"question": "统计各风险等级的客户数量？",
                                                 "domain": "finance"})
    assert r.status_code == 200
    text = r.text
    assert "event: intent" in text and "event: result" in text and "event: done" in text
    # 顺序保持录制时的先后
    assert text.index("event: intent") < text.index("event: result") < text.index("event: done")


def test_domain_isolation(app_client):
    """同一个问题在别的域下不应命中原域的录制（避免跨域答错）"""
    r = app_client.post("/api/ask", json={"question": "统计各风险等级的客户数量",
                                          "domain": "telecom"})
    body = r.json()
    assert not body["sql"]
    assert "未收录" in (body.get("error") or "")


def test_table_qa_replay_by_id(app_client):
    r = app_client.post("/api/table-qa", json={"task": "table_query", "question_id": "q1"})
    assert r.json()["answer"] == "客户编号"


# ── 未命中 ──

def test_replay_mode_blocks_network_on_miss(app_client):
    """replay 模式未命中必须明确报错（而不是悄悄去调模型）"""
    r = app_client.post("/api/ask", json={"question": "一个没录过的问题", "domain": "finance"})
    body = r.json()
    assert body["error"] and "未收录" in body["error"]
    assert "统计各风险等级的客户数量" in body["error"]  # 提示可用问题


def test_replay_mode_stream_miss_emits_error(app_client):
    r = app_client.post("/api/ask/stream", json={"question": "一个没录过的问题",
                                                 "domain": "finance"})
    assert "event: error" in r.text and "未收录" in r.text


def test_auto_mode_miss_falls_through(tmp_path, monkeypatch):
    """auto 模式：未命中不应被拦，而是交给真实链路（这里只验证 lookup 放行）"""
    p = tmp_path / "demo.json"
    p.write_text(json.dumps(RECORDED, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("DEMO_REPLAY_PATH", str(p))
    monkeypatch.setenv("DEMO_MODE", "auto")
    dr._cache, dr._cache_mtime = None, -1.0
    assert dr.lookup("finance", "一个没录过的问题") is None
    assert dr.lookup("finance", "统计各风险等级的客户数量") is not None


def test_off_mode_disables_replay(app_client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "off")
    assert dr.lookup("finance", "统计各风险等级的客户数量") is None


def test_status_reports_count(app_client):
    st = dr.status()
    assert st["mode"] == "replay" and st["recorded"] == 2
