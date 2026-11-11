"""RAG 动态示例注入的过滤行为测试。

三条约束必须成立，否则弱相关或过时示例会被当成权威写法注入 prompt：
1. 分数低于 RAG_MIN_SCORE 的丢弃；
2. 与静态示例同题的丢弃（避免同题两写法）；
3. 示例库中被禁用的丢弃（索引是历史快照，开关必须在检索侧兜底）。
"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import text2sql as t2s


def _hits(*items):
    return [{"question": q, "sql": s, "score": sc} for q, s, sc in items]


def _run(monkeypatch, hits, examples, max_examples=3):
    from core import rag, fewshot

    monkeypatch.setattr(rag, "is_available", lambda: True)

    async def fake_search(question, domain="", top_k=3):
        return hits

    monkeypatch.setattr(rag, "search_similar_sql", fake_search)
    monkeypatch.setattr(fewshot, "list_examples", lambda domain=None, enabled_only=True: [
        e for e in examples if (e["enabled"] or not enabled_only)
    ])
    return asyncio.run(t2s._build_rag_fewshot("测试问题", "finance", max_examples=max_examples))


EX = lambda q, s="SELECT 1 FROM t", en=True: {"question": q, "sql": s, "enabled": en}


def test_low_score_dropped(monkeypatch):
    out = _run(monkeypatch,
               _hits(("低相关题", "SELECT a FROM t", 0.20)),
               [])
    assert out == ""


def test_high_score_kept(monkeypatch):
    out = _run(monkeypatch,
               _hits(("客户资产统计", "SELECT SUM(x) FROM clients", 0.88)),
               [])
    assert "客户资产统计" in out


def test_same_question_as_static_dropped(monkeypatch):
    """RAG 命中与静态示例同题时丢弃——同题两写法是 t06 的成因。"""
    out = _run(monkeypatch,
               _hits(("统计各科室的医生人数", "SELECT COUNT(*) FROM medical_staff", 0.99)),
               [EX("统计各科室的医生人数", "SELECT COUNT(*) FROM medical_staff WHERE job_title LIKE '%医师%'")])
    assert out == ""


def test_disabled_example_dropped(monkeypatch):
    """索引里还留着已禁用示例，检索侧必须挡住。"""
    out = _run(monkeypatch,
               _hits(("找出本月通话时长前10的用户", "SELECT msisdn FROM cdr_detail", 0.97)),
               [EX("找出本月通话时长前10的用户", "SELECT msisdn FROM cdr_detail", en=False)])
    assert out == ""


def test_punctuation_variant_still_deduped(monkeypatch):
    """标点/空白差异不应绕过同题判定。"""
    out = _run(monkeypatch,
               _hits(("统计各科室的医生人数？", "SELECT 1 FROM medical_staff", 0.95)),
               [EX("统计各科室的医生人数", "SELECT 2 FROM medical_staff")])
    assert out == ""


def test_max_examples_enforced(monkeypatch):
    out = _run(monkeypatch,
               _hits(("题A", "SELECT a FROM t", 0.9),
                     ("题B", "SELECT b FROM t", 0.9),
                     ("题C", "SELECT c FROM t", 0.9),
                     ("题D", "SELECT d FROM t", 0.9)),
               [], max_examples=2)
    assert "题A" in out and "题B" in out
    assert "题C" not in out and "题D" not in out


def test_static_exact_match_skips_rag_entirely(monkeypatch):
    """当前问题本身已有静态示例答案时，整个 RAG 不注入。

    否则静态教一套、动态教另一套（如"各类产品"按 id 还是按类型），
    模型会挑位置更近的那条，正确率反而下降。
    """
    out = _run(monkeypatch,
               _hits(("另一个相似问题", "SELECT a FROM t", 0.95)),
               [EX("测试问题", "SELECT x FROM t")])
    assert out == ""


def test_threshold_is_reasonable():
    # 阈值过低会让弱相关示例混入（实测 0.13 的条目曾进入候选）
    assert 0.4 <= t2s.RAG_MIN_SCORE <= 0.6
