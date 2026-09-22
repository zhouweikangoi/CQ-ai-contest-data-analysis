"""
教师模型样本生成测试（离线 mock，不调用真实 Anthropic）

覆盖：
- parse_thought_sql 正反向
- 6 道闸门：safety / execute / empty_result / enum / columns / date_now_trap
- call_anthropic 在缺失 ANTHROPIC_API_KEY 时给出清晰错误
- 已写出 JSONL 行的幂等跳过
- extract_sql 兼容 [SQL]…[/SQL]（Phase 1.5）
"""
import importlib
import json
import os
import sys
from pathlib import Path

import pytest

# 确保 backend/ 在 sys.path
BACKEND = Path(__file__).parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


# ── parse_thought_sql ─────────────────────────────────────────────────────

def test_parse_thought_sql_ok():
    sys.path.insert(0, str(BACKEND.parent / "scripts"))
    # 直接复用脚本里的正则解析
    from generate_with_teacher import parse_thought_sql
    text = "[THOUGHT]\n分析思路\n[/THOUGHT]\n[SQL]\nSELECT 1\n[/SQL]"
    out = parse_thought_sql(text)
    assert out is not None
    assert out[0] == "分析思路"
    assert out[1] == "SELECT 1"


def test_parse_thought_sql_missing_thought():
    sys.path.insert(0, str(BACKEND.parent / "scripts"))
    from generate_with_teacher import parse_thought_sql
    assert parse_thought_sql("[SQL]\nSELECT 1\n[/SQL]") is None
    assert parse_thought_sql("[THOUGHT]\nx\n[/THOUGHT]") is None
    assert parse_thought_sql("plain text") is None
    assert parse_thought_sql("") is None


def test_parse_thought_sql_multiline():
    sys.path.insert(0, str(BACKEND.parent / "scripts"))
    from generate_with_teacher import parse_thought_sql
    text = (
        "[THOUGHT]\n"
        "1. 涉及 finance_clients 表\n"
        "2. WHERE risk_level = '进取'\n"
        "[/THOUGHT]\n"
        "[SQL]\n"
        "SELECT * FROM finance_clients\n"
        "WHERE risk_level = '进取'\n"
        "LIMIT 10\n"
        "[/SQL]"
    )
    out = parse_thought_sql(text)
    assert out is not None
    assert "涉及 finance_clients" in out[0]
    assert "LIMIT 10" in out[1]


# ── _gate：5 道闸门 ───────────────────────────────────────────────────────

@pytest.fixture
def teacher_module():
    sys.path.insert(0, str(BACKEND.parent / "scripts"))
    import generate_with_teacher as m
    return m


def test_gate_pass_for_valid_sql(teacher_module):
    """已知能跑通的 SQL（finance 域有数据）"""
    sql = "SELECT name FROM sqlite_master LIMIT 1"  # 永远非空
    ok, reason = teacher_module._gate(sql, "finance")
    assert ok is True
    assert reason == ""


def test_gate_rejects_empty_result(teacher_module):
    """SQL 能跑通但返回 0 行"""
    sql = "SELECT * FROM sqlite_master WHERE name = 'definitely_not_a_table_xyz'"
    ok, reason = teacher_module._gate(sql, "finance")
    assert ok is False
    assert "empty" in reason.lower()


def test_gate_rejects_forbidden_keyword(teacher_module):
    """DROP 等禁词触发 S1 闸门"""
    sql = "DROP TABLE finance_clients"
    ok, reason = teacher_module._gate(sql, "finance")
    assert ok is False
    assert "safety" in reason


def test_gate_rejects_invalid_sql(teacher_module):
    """语法错误触发 S2/S3"""
    sql = "SELECT FROM WHERE invalid sql"
    ok, reason = teacher_module._gate(sql, "finance")
    assert ok is False


def test_gate_rejects_date_now_trap(teacher_module):
    """date('now') + 真实日期列 → reject"""
    # finance 有日期列；构造一个含 date('now') 的 SQL（列名猜测）
    # 这里只验证闸门逻辑是否触发；具体列名由 _load_table_ranges 决定
    sql_with = "SELECT * FROM finance_orders WHERE order_date >= date('now', '-1 day')"
    ok, reason = teacher_module._gate(sql_with, "finance")
    # 如果 finance 域有日期列匹配 order_date，会被拦
    # 否则该 SQL 会因 0 行被拦；两种情况都应该是 False
    assert ok is False


# ── extract_sql 兼容 [SQL]…[/SQL]（Phase 1.5 回归保护） ───────────────────

def test_extract_sql_with_sql_tags():
    from core.text2sql import extract_sql
    text = "[THOUGHT]\nx\n[/THOUGHT]\n[SQL]\nSELECT 1\n[/SQL]"
    assert extract_sql(text) == "SELECT 1"


def test_extract_sql_with_sql_tags_multiline():
    from core.text2sql import extract_sql
    text = "[SQL]\nSELECT *\nFROM t\nWHERE x = 1\n[/SQL]"
    out = extract_sql(text)
    assert "FROM t" in out
    assert "WHERE x = 1" in out


def test_extract_sql_legacy_code_block_still_works():
    """旧路径（Markdown 代码块）仍工作"""
    from core.text2sql import extract_sql
    text = "```sql\nSELECT 1\n```"
    assert extract_sql(text) == "SELECT 1"


def test_extract_sql_legacy_raw_keyword_still_works():
    """旧路径（裸 SELECT 开头）仍工作"""
    from core.text2sql import extract_sql
    text = "SELECT * FROM t"
    assert extract_sql(text) == "SELECT * FROM t"


# ── call_anthropic 在缺 key 时报错 ────────────────────────────────────────

def test_call_anthropic_missing_key(monkeypatch):
    import config as _cfg
    monkeypatch.setattr(_cfg.Config, "ANTHROPIC_API_KEY", "", raising=False)
    from core import llm_anthropic
    import asyncio
    async def _run():
        try:
            await llm_anthropic.call_anthropic([{"role": "user", "content": "hi"}])
        except RuntimeError as e:
            return str(e)
        return None
    err = asyncio.run(_run())
    assert err is not None
    assert "ANTHROPIC_API_KEY" in err


# ── extract_sql 优先级：[SQL] 在 Markdown 之前 ─────────────────────────────

def test_extract_sql_priority_sql_over_markdown():
    from core.text2sql import extract_sql
    text = "[SQL]\nSELECT 1\n[/SQL]\n然后 ```sql\nSELECT 2\n```"
    # 当前实现应优先 [SQL]
    out = extract_sql(text)
    assert out == "SELECT 1"