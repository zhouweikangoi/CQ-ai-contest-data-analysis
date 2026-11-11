"""非结构化表格问答：预测/趋势外推路由 + 数值系列筛选（离线，不调 LLM）"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.table_qa import (  # noqa: E402
    _forecast_answer,
    _forecast_periods,
    _is_forecast_question,
    _looks_like_time_axis,
    _numeric_series,
)


# ── 预测问题识别 ──

def test_forecast_question_detection():
    assert _is_forecast_question("预测2025年天主教徒的数量和占比")
    assert _is_forecast_question("接下来5集的收视率趋势将会如何？")
    assert _is_forecast_question("未来5年硬币发行价格的预期趋势是什么？")
    assert not _is_forecast_question("2012年的负债资产比率是多少？")
    assert not _is_forecast_question("表格中第1列的列名是什么？")


# ── 期数换算：优先按题干的目标年份 ──

def test_periods_from_target_year():
    df = pd.DataFrame({"year": [2005, 2006, 2007, 2008], "v": [1, 2, 3, 4]})
    periods, note = _forecast_periods("如果这一趋势持续下去，2015年的比例会是多少？", df)
    assert periods == 7  # 2015 - 2008
    assert "2015" in note


def test_periods_from_chinese_and_digits():
    df = pd.DataFrame({"year": [2010, 2011], "v": [1, 2]})
    assert _forecast_periods("未来5年发行价格趋势", df)[0] == 5
    assert _forecast_periods("预测未来三年的销量", df)[0] == 3
    assert _forecast_periods("下一个选举周期的预期总票数", df)[0] == 1
    assert _forecast_periods("总体趋势如何", df)[0] == 3  # 默认


# ── 时间轴识别（避免把 year 当指标外推） ──

def test_time_axis_detection():
    assert _looks_like_time_axis("year", [2001.0, 2002.0, 2003.0])
    assert _looks_like_time_axis("Election", [1983.0, 1986.0, 1989.0])
    assert _looks_like_time_axis("期号", [1.0, 2.0, 3.0])
    assert not _looks_like_time_axis("sales", [100.0, 120.0, 90.0])
    assert not _looks_like_time_axis("points", [0.0, 96.0, 32.0])


def test_numeric_series_excludes_time_axis():
    df = pd.DataFrame({"year": [2018, 2019, 2020, 2021], "sales": [10, 20, 30, 40]})
    cols = [c for c, _ in _numeric_series(df)]
    assert cols == ["sales"]


# ── 外推答案 ──

def test_forecast_answer_shape_and_no_time_axis_noise():
    df = pd.DataFrame({
        "year": [2005, 2006, 2007, 2008, 2009],
        "pass percentage": [67.75, 72.37, 68.62, 75.54, 78.35],
    })
    ans = _forecast_answer(df, "根据及格率的趋势，预测2011年的及格率。")
    assert ans and "pass percentage" in ans
    assert "上升" in ans and "外推" in ans
    assert "2011" in ans                      # 期数换算到目标年份
    assert "year 上升" not in ans             # 时间轴未被当指标


def test_forecast_returns_none_without_numeric_series():
    df = pd.DataFrame({"名称": ["甲", "乙", "丙", "丁"], "备注": ["a", "b", "c", "d"]})
    assert _forecast_answer(df, "预测未来的趋势") is None


# ── 表格定位类问题：确定性解析（列名查找 / 按内容取邻格） ──
# 背景：table_query 有 20 题模型答"无法确定"，实测其中仅 6 题可解析，
#       其余 14 题的表是两列 key-value 结构，目标值就在表格边缘（邻格不存在）

def test_locate_column_by_name():
    from core.table_qa import _locate_answer
    df = pd.DataFrame({"subject": ["a"], "predicate": ["b"], "object": ["c"]})
    assert _locate_answer(df, "在表格中，哪一列名为“object”？") == "object"
    assert _locate_answer(df, "表格中名为“predicate”的列是什么？") == "predicate"


def test_locate_neighbor_right_and_below():
    from core.table_qa import _locate_answer
    df = pd.DataFrame({
        "Country": ["United States", "India", "Brazil"],
        "Downloads": ["28.5", "17.5", "12"],
        "Note": ["x", "y", "z"],
    })
    # 右邻
    assert _locate_answer(df, "表格中内容为“India”的单元格右边的单元格里是什么？") == "17.5"
    # 下邻
    assert _locate_answer(df, "“United States”单元格的正下方单元格里是什么内容？") == "India"


def test_locate_above_falls_back_to_header():
    from core.table_qa import _locate_answer
    df = pd.DataFrame({"0": ["companyName"], "1": ["acme"]})
    # 第一行取"上面"→ 该列的表头就是它的上方单元格
    assert _locate_answer(df, "表格中内容为“companyName”的单元格上面单元格的内容是什么？") == "0"


def test_locate_returns_none_when_neighbor_missing():
    from core.table_qa import _locate_answer
    # 两列 key-value 表：目标在最后一列 → 右边没有格子（数据集缺陷，无法解析）
    df = pd.DataFrame({"0": ["result", "score"], "1": ["won", "224"]})
    assert _locate_answer(df, "内容为“won”的单元格右边的单元格里写的是什么？") is None
    # 目标在最后一行 → 下面没有格子
    df2 = pd.DataFrame({"Country": ["India", "Brazil"], "Downloads": ["17.5", "12"]})
    assert _locate_answer(df2, "“Brazil”单元格的正下方单元格里是什么内容？") is None


def test_locate_ignores_unrelated_questions():
    from core.table_qa import _locate_answer
    df = pd.DataFrame({"a": [1, 2], "b": [3, 4]})
    assert _locate_answer(df, "统计各产品的销量总和") is None  # 无定位特征 → 交回常规链路


# ── 表格解析：HTML 分支不能静默降级 ──

def test_parse_table_html_is_parsed_not_flattened():
    """HTML 表格必须解析成多列。

    缺 lxml 时 pd.read_html 抛 ImportError，被 parse_table 的 `except: pass` 吞掉，
    随后整段 HTML 被当 markdown 解析成「一列、内容是整段 HTML」——题面问
    「第 2 列叫什么」必然答错，而链路不报错。这是 2026-11 审计发现的真实缺陷，
    requirements.txt 已显式声明 lxml；本测试同时充当依赖完整性闸门。
    """
    from core.table_qa import parse_table
    html = (
        "```html\n<table><thead><tr><th>0</th><th>1</th></tr></thead>"
        "<tbody><tr><td>name</td><td>kenta</td></tr></tbody></table>\n```"
    )
    df = parse_table(html)
    assert len(df.columns) == 2, f"HTML 未正确解析，得到 {len(df.columns)} 列：{list(df.columns)[:2]}"
    assert list(df.columns) == ["0", "1"]
    assert df.iloc[0, 0] == "name"


def test_parse_table_markdown_keeps_empty_header_placeholder():
    """markdown 双管道空表头要补 col_N，不能被吞成一列"""
    from core.table_qa import parse_table
    md = "| | 销量 | 金额 |\n|---|---|---|\n| A | 10 | 100 |\n| B | 20 | 200 |"
    df = parse_table(md)
    assert len(df.columns) == 3
    assert df.columns[0] == "col_0"
    assert list(df.iloc[0]) == ["A", "10", "100"]


def test_preview_handles_nan_cells(monkeypatch):
    """预览接口不能因空格子 500。

    表格空单元格被 pandas 读成 NaN，NaN 不是合法 JSON，Starlette 序列化时
    直接 ValueError，前端只看到「加载题目预览失败」。真实踩到过：
    GET /api/table-qa/preview?task=table_query&id=10f2c873196f424 → 500。
    """
    import asyncio
    import json

    from api import table_qa as api_tq

    html = ("<table><thead><tr><th>a</th><th>b</th><th>c</th></tr></thead>"
            "<tbody><tr><td>1</td><td></td><td>2.5</td></tr></tbody></table>")
    monkeypatch.setattr(api_tq, "load_task_questions",
                        lambda task: [{"id": "x1", "question": "问"}])
    monkeypatch.setattr(api_tq, "get_table_text", lambda task, qid: html)

    r = asyncio.run(api_tq.question_preview(task="table_query", id="x1"))
    # 与 Starlette 同等严格（allow_nan=False），NaN 存在即抛错
    txt = json.dumps(r, ensure_ascii=False, allow_nan=False)
    assert "NaN" not in txt
    assert r["table_preview"]["rows"][0][1] is None
    assert r["table_preview"]["rows"][0][2] == 2.5
    assert r["table_preview"]["columns"] == ["a", "b", "c"]
