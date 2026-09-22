"""
在线多跳（hop-2）测试（离线 mock LLM / RAG）

覆盖：
- multi_hop.py 的 build_augmented_query / build_hop2_messages / retrieve_hop2_examples
- text2sql.multi_hop_sql 主入口的 success / failure 路径
- Config.ENABLE_MULTI_HOP=0 时不会被触发（行为不变）
"""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

BACKEND = Path(__file__).parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


# ── build_augmented_query ──────────────────────────────────────────────────

def test_augmented_query_basic():
    from core.multi_hop import build_augmented_query
    out = build_augmented_query(
        "客户的风险等级",
        "SELECT * FROM finance_clients WHERE risk_level = '高风险'",
        "no such column: risk_lvl",
    )
    assert "客户的风险等级" in out
    assert "首次 SQL" in out
    assert "no such column" in out


def test_augmented_query_empty_inputs():
    from core.multi_hop import build_augmented_query
    out = build_augmented_query("q", "", "")
    assert out == "q"


# ── build_hop2_messages ───────────────────────────────────────────────────

def test_hop2_messages_with_examples():
    from core.multi_hop import build_hop2_messages
    msgs = build_hop2_messages(
        question="客户的总资产",
        first_sql="SELECT * FROM wrong_table",
        reason="no such table: wrong_table",
        domain="finance",
        rag_examples=[
            {"question": "客户的总资产排名", "sql": "SELECT total_asset FROM finance_clients ORDER BY 2 DESC"},
        ],
    )
    assert len(msgs) == 2
    assert msgs[0]["role"] == "system"
    assert "资深" in msgs[0]["content"] or "数据分析师" in msgs[0]["content"]
    assert msgs[1]["role"] == "user"
    assert "客户的总资产" in msgs[1]["content"]
    assert "首次尝试的 SQL" in msgs[1]["content"]
    assert "客户的总资产排名" in msgs[1]["content"]  # RAG 示例被注入


def test_hop2_messages_without_examples():
    from core.multi_hop import build_hop2_messages
    msgs = build_hop2_messages(
        question="q", first_sql="SELECT 1", reason="x",
        domain="finance", rag_examples=[],
    )
    user = msgs[1]["content"]
    assert "RAG 未检索到相似题" in user


# ── retrieve_hop2_examples：mock rag.search_similar_sql ────────────────────

def test_retrieve_hop2_filters_zero_score():
    from core import multi_hop as mh
    fake_results = [
        {"question": "Q1", "sql": "SELECT 1", "score": 0.7},
        {"question": "Q2", "sql": "SELECT 2", "score": 0.0},  # 应被过滤
        {"question": "Q3", "sql": "SELECT 3", "score": 0.3},
    ]
    with patch("core.rag.is_available", return_value=True), \
         patch("core.rag.search_similar_sql", new=AsyncMock(return_value=fake_results)):
        out = asyncio.run(mh.retrieve_hop2_examples(
            "q", "SELECT x", "reason", "finance", top_k=5))
    ids = [r["question"] for r in out]
    assert "Q2" not in ids
    assert "Q1" in ids and "Q3" in ids


def test_retrieve_hop2_no_rag_returns_empty():
    from core import multi_hop as mh
    with patch("core.rag.is_available", return_value=False):
        out = asyncio.run(mh.retrieve_hop2_examples(
            "q", "SELECT x", "reason", "finance", top_k=5))
    assert out == []


# ── multi_hop_sql 主入口 ──────────────────────────────────────────────────

def test_multi_hop_sql_success():
    """mock LLM 返回 [SQL]…[/SQL]；hop-2 解析成功"""
    from core.text2sql import multi_hop_sql

    fake_llm_output = "[SQL]\nSELECT 1\n[/SQL]"
    with patch("core.text2sql._call_deepseek", new=AsyncMock(return_value=fake_llm_output)), \
         patch("core.multi_hop.retrieve_hop2_examples", new=AsyncMock(return_value=[])):
        out = asyncio.run(multi_hop_sql(
            "客户总数", "SELECT bad", "no such column: x", "finance"))
    assert out["error"] is None
    assert out["sql"].strip() == "SELECT 1"


def test_multi_hop_sql_llm_error_returns_error():
    from core.text2sql import multi_hop_sql
    with patch("core.text2sql._call_deepseek",
               new=AsyncMock(side_effect=Exception("rate limit"))):
        out = asyncio.run(multi_hop_sql(
            "q", "SELECT bad", "err", "finance"))
    assert out["sql"] == ""
    assert "multi_hop" in out["error"]


def test_multi_hop_sql_empty_response():
    from core.text2sql import multi_hop_sql
    with patch("core.text2sql._call_deepseek", new=AsyncMock(return_value="")), \
         patch("core.multi_hop.retrieve_hop2_examples", new=AsyncMock(return_value=[])):
        out = asyncio.run(multi_hop_sql(
            "q", "SELECT bad", "err", "finance"))
    assert out["sql"] == ""
    assert out["error"]


# ── ENABLE_MULTI_HOP=0 行为不变 ───────────────────────────────────────────

def test_config_multi_hop_default_off():
    """默认应当 OFF（不影响现有测试）"""
    from config import Config
    assert Config.ENABLE_MULTI_HOP is False