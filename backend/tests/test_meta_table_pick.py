"""元问题按表名定位：中文表名 / 英文表名 / 去「表」简称都要认

真实案例：问"客户表有哪些字段"，早期实现只按 table_name='clients' 匹配，
必然落空，于是退化成"答清单前 3 张表"——第一张是 managers（客户经理表）。
用户看到"managers：11 个字段"只会得出一个结论：这系统连我问哪张表都没听懂。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.meta_qa import _pick_tables, answer_meta  # noqa: E402

SCHEMAS = [
    {"table_name": "managers", "columns": [{"name": "manager_id"}], "row_count": 500},
    {"table_name": "clients", "columns": [{"name": "client_id"}], "row_count": 15000},
    {"table_name": "transactions", "columns": [{"name": "trade_id"}], "row_count": 100000},
]
CN = {
    "managers": {"table_cn": "客户经理表"},
    "clients": {"table_cn": "客户表"},
    "transactions": {"table_cn": "交易流水表"},
}


def test_english_table_name():
    hit = _pick_tables("clients 表有多少行", SCHEMAS, CN)
    assert [s["table_name"] for s in hit] == ["clients"]


def test_chinese_table_name():
    hit = _pick_tables("客户表有哪些字段", SCHEMAS, CN)
    assert [s["table_name"] for s in hit] == ["clients"]


def test_chinese_name_without_suffix():
    hit = _pick_tables("交易流水有多少条记录", SCHEMAS, CN)
    # "交易流水" 是"交易流水表"去后缀的简称
    assert [s["table_name"] for s in hit] == ["transactions"]


def test_no_table_named_returns_all():
    assert len(_pick_tables("这个数据库有多少张表", SCHEMAS, CN)) == 3


def test_answer_uses_picked_table_not_first():
    out = answer_meta("客户表有哪些字段", "finance")
    assert out is not None
    assert out.startswith("clients")
    assert "managers" not in out
