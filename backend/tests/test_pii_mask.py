# -*- coding: utf-8 -*-
"""出网脱敏测试：列名判定、各类掩码、幂等性、以及四条链路是否真的接上了。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pandas as pd
import pytest

from core import pii_mask as pm


# ─── 列名判定 ──────────────────────────────────────────────

@pytest.mark.parametrize("col,kind", [
    ("client_name", "name"),
    ("client_name".upper(), "name"),
    ("姓名", "name"),
    ("客户名称", "name"),
    ("联系人", "name"),
    ("contact_name", "name"),
    ("phone", "phone"),
    ("mobile_no", "phone"),
    ("联系电话", "phone"),
    ("contact_info", "info"),
    ("email", "email"),
    ("id_card", "id"),
    ("身份证号", "id"),
    ("bank_card", "bank"),
    ("address", "addr"),
    ("家庭住址", "addr"),
])
def test_kind_of_hits(col, kind):
    assert pm.kind_of(col) == kind


@pytest.mark.parametrize("col", [
    "client_id", "total_assets", "risk_level", "table_name",
    "product_name", "amount", "trade_time", "status", "",
])
def test_kind_of_ignores(col):
    assert pm.kind_of(col) is None


# ─── 单值掩码 ──────────────────────────────────────────────

def test_mask_name_cjk():
    assert pm.mask_value("张三", "name") == "张*"
    assert pm.mask_value("欧阳锋", "name") == "欧*"


def test_mask_name_ascii():
    assert pm.mask_value("Zhang San", "name") == "Zh***"


def test_mask_phone():
    assert pm.mask_value("13800138000", "phone") == "138****8000"
    assert pm.mask_value("138-0013-8000", "phone") == "138****8000"


def test_mask_email():
    assert pm.mask_value("zhangsan@example.com", "email") == "z***@example.com"


def test_mask_id_keeps_length():
    out = pm.mask_value("110101199001011234", "id")
    assert out == "1101**********1234"
    assert len(out) == 18


def test_mask_addr():
    assert pm.mask_value("北京市海淀区中关村大街1号", "addr") == "北京市海淀区***"


def test_mask_info_json_keeps_structure():
    out = pm.mask_value('{"phone": "13800138000", "email": "a@b.com"}', "info")
    assert "13800138000" not in out and "a@b.com" not in out
    assert out.startswith("{") and "phone" in out


def test_mask_is_idempotent():
    once = pm.mask_value("张三", "name")
    assert pm.mask_value(once, "name") == once
    phone = pm.mask_value("13800138000", "phone")
    assert pm.mask_value(phone, "phone") == phone


def test_non_string_and_empty_untouched():
    assert pm.mask_value(123, "name") == 123
    assert pm.mask_value(None, "name") is None
    assert pm.mask_value("", "name") == ""


# ─── 结果集 ───────────────────────────────────────────────

COLS = ["client_id", "client_name", "contact_info", "total_assets"]
ROWS = [
    [1, "张三", "13800138000", 1000.5],
    [2, "李四", "lisi@example.com", 2000.0],
]


def test_mask_rows_masks_only_pii():
    out = pm.mask_rows(COLS, ROWS)
    assert out[0][0] == 1 and out[0][3] == 1000.5      # 数值列不动
    assert out[0][1] == "张*"
    assert "13800138000" not in str(out)


def test_mask_rows_keeps_real_rows_intact():
    assert ROWS[0][1] == "张三"      # 原数据不被就地改写


def test_mask_rows_limit_and_width():
    out = pm.mask_rows(COLS, ROWS, limit=1)
    assert len(out) == 1
    assert len(out[0]) == len(COLS)


def test_mask_rows_extra_cells_preserved():
    rows = [["张三", "13800138000", "EXTRA"]]
    out = pm.mask_rows(["姓名", "电话"], rows)
    assert out[0][2] == "EXTRA"


def test_mask_rows_no_pii_returns_input():
    rows = [[1, 2.5]]
    assert pm.mask_rows(["client_id", "total_assets"], rows) is rows


def test_mask_dataframe():
    df = pd.DataFrame({"client_name": ["张三"], "total_assets": [1000.5]})
    out = pm.mask_dataframe(df)
    assert out.iloc[0]["client_name"] == "张*"
    assert out.iloc[0]["total_assets"] == 1000.5
    assert df.iloc[0]["client_name"] == "张三"      # 原 df 不变


def test_mask_text_table():
    text = "姓名 | 电话 | 金额\n张三 | 13800138000 | 100"
    out = pm.mask_text_table(text)
    assert "张三" not in out and "13800138000" not in out
    assert "100" in out


def test_mask_text_table_no_pii_untouched():
    text = "项目 | 金额\n电力 | 100"
    assert pm.mask_text_table(text) is text


# ─── 接线：四条链路是否真的脱敏 ───────────────────────────

def test_summary_format_rows_masks():
    from core.summary import _format_rows
    text = _format_rows(COLS, ROWS)
    assert "张三" not in text and "13800138000" not in text
    assert "1000.5" in text          # 数值仍可被模型引用
    assert "总行数: 2" in text


def test_table_qa_schema_prompt_masks():
    from core.table_qa import _build_schema_prompt
    df = pd.DataFrame({"姓名": ["张三"], "得分": [90]})
    text = _build_schema_prompt(df, "t")
    assert "张三" not in text
    assert "90" in text


def test_report_prompt_masked():
    """报告链路的 rows_text 必须已脱敏（这是真正发给模型的文本）。"""
    from core.report import build_report_prompt

    sub = [{"question": "客户资产", "error": None, "columns": COLS, "rows": ROWS}]
    body = build_report_prompt("客户资产分析", sub)
    assert "张三" not in body and "13800138000" not in body
    assert "1000.5" in body
    assert "共 2 行" not in body      # 未超限时不加省略行
