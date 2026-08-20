"""系统功能咨询（faq）意图端到端测试：问"你有什么功能" → 文字回答，不执行 SQL"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.ask import router as ask_router, FAQ_ANSWER

app = FastAPI()
app.include_router(ask_router, prefix="/api")

client = TestClient(app)


def test_ask_faq_returns_text_answer():
    """非流式：faq 直接返回功能介绍文本，不产生 SQL/结果行"""
    resp = client.post("/api/ask", json={"question": "你有什么功能", "domain": "finance"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["intent"] == "faq"
    assert data["answer"] == FAQ_ANSWER
    assert "数据分析" in data["answer"]
    assert not data["sql"]
    assert not data["rows"]
    assert data["error"] is None


def test_ask_faq_greeting():
    """问候语也走 faq"""
    resp = client.post("/api/ask", json={"question": "你好", "domain": "finance"})
    data = resp.json()
    assert data["intent"] == "faq"
    assert data["answer"]


def test_ask_stream_faq_no_sql():
    """SSE 流式：faq 只发 intent + result(answer) + done，无 sql_token/result SQL"""
    with client.stream(
        "POST", "/api/ask/stream", json={"question": "你有什么功能", "domain": "finance"}
    ) as r:
        assert r.status_code == 200
        body = "".join(r.iter_text())

    assert 'event: intent' in body
    assert '"intent": "faq"' in body
    assert 'event: result' in body
    assert '"answer"' in body
    assert 'event: done' in body
    # 绝不出现 SQL 生成/执行相关事件
    assert "sql_token" not in body
    assert "sql_done" not in body
