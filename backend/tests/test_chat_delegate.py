"""/api/chat 与 /api/ask 的一致性（影子链路已消除）

背景：/api/chat 曾是 /api/ask 的平行实现——同一条 Text2SQL 链路抄了两份，
但只有 /ask 在迭代（元问题门控、演示回放、两档执行超时、慢 SQL 改写、摘要与
相对时间披露）。于是同一问题在两个端点会给出不同答案，答辩被问一句就是硬伤。
现在 chat 只做参数映射，逻辑全部委托 /ask。
"""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.ask import router as ask_router  # noqa: E402
from api.chat import router as chat_router  # noqa: E402

app = FastAPI()
app.include_router(chat_router, prefix="/api")
app.include_router(ask_router, prefix="/api")
client = TestClient(app)


@pytest.fixture(autouse=True)
def _no_demo_replay(monkeypatch):
    """回放若开启会短路到录制内容，掩盖真实链路差异"""
    monkeypatch.delenv("DEMO_MODE", raising=False)


# ── 1. 元问题门控在 chat 上同样生效 ──

def test_chat_gets_meta_answer_not_sql():
    """曾经 chat 会把"有多少张表"送去 LLM 生成 SQL，现在应与 /ask 一致"""
    r = client.post("/api/chat", json={"question": "这个数据库有多少张表", "domain": "finance"})
    data = r.json()
    assert data["intent"] == "meta"
    assert "张表" in data["answer"]
    assert data["sql"] == ""          # 不执行 SQL
    assert data["error"] is None

    # 与 /ask 同一问题逐字段一致（answer 为主）
    a = client.post("/api/ask", json={"question": "这个数据库有多少张表", "domain": "finance"}).json()
    assert a["intent"] == data["intent"]
    assert a["answer"] == data["answer"]


# ── 2. faq 分支一致 ──

def test_chat_faq_matches_ask():
    c = client.post("/api/chat", json={"question": "你有什么功能", "domain": "finance"}).json()
    a = client.post("/api/ask", json={"question": "你有什么功能", "domain": "finance"}).json()
    assert c["intent"] == "faq" == a["intent"]
    assert c["answer"] == a["answer"]


# ── 3. 兼容性：旧字段仍在，缺失域仍 400 ──

def test_chat_keeps_legacy_fields():
    data = client.post("/api/chat", json={"question": "你好", "domain": "finance"}).json()
    for key in ("sql", "columns", "rows", "chart", "error", "conversation_id"):
        assert key in data


def test_chat_missing_domain_returns_400():
    r = client.post("/api/chat", json={"question": "统计客户数", "domain": "no_such_domain"})
    assert r.status_code == 400
    assert "不存在" in r.json()["detail"]


def test_chat_empty_question_returns_400():
    r = client.post("/api/chat", json={"question": "  ", "domain": "finance"})
    assert r.status_code == 400
