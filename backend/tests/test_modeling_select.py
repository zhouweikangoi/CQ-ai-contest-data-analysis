"""建模选列加固 + Excel 标题行识别测试"""
import sqlite3

import openpyxl
import pytest

from config import Config
from core.importer import import_excel
from core.modeling import (
    _decide_mode_fast,
    _find_columns,
    _is_non_metric_column,
    _is_sequence_column,
    _pick_model_column,
    analyze,
)


# ── 分析模式硬判断（确定区，零成本） ──
def test_decide_mode_fast_time_words():
    # 时间词 → timeseries（用户意图明确，即使无日期列）
    assert _decide_mode_fast(None, [], [], "预测下季度销售趋势") == "timeseries"
    assert _decide_mode_fast(None, [], [], "分析销售额的未来走势") == "timeseries"
    assert _decide_mode_fast(None, [], [], "周期性波动分析") == "timeseries"


def test_decide_mode_fast_date_column():
    cols = ["交易日期", "金额"]
    rows = [["2026-01-01", 100], ["2026-01-02", 120], ["2026-01-03", 90], ["2026-01-04", 110]]
    # 日期列唯一值多 → timeseries
    assert _decide_mode_fast("交易日期", cols, rows, "异常检测") == "timeseries"


def test_decide_mode_fast_same_date_snapshot():
    # 日期列唯一值 ≤ 2 → 同一时间点横截面快照（全班同一天考试）→ distribution
    cols = ["考试日期", "成绩"]
    rows = [["2026-06-01", 70], ["2026-06-01", 62], ["2026-06-01", 66]]
    assert _decide_mode_fast("考试日期", cols, rows, "异常检测") == "distribution"


def test_decide_mode_fast_fuzzy_zone():
    # 无日期列 + 无时间词 → 模糊区（None，交由 LLM 判型）
    cols = ["学号", "成绩"]
    rows = [[1, 70], [2, 62], [3, 66]]
    assert _decide_mode_fast(None, cols, rows, "异常检测") is None
    # 有日期列但不在列中（异常）→ 模糊区
    assert _decide_mode_fast("不存在的列", cols, rows, "异常检测") is None


# ── 非指标列名黑名单 ──
def test_non_metric_column_names():
    assert _is_non_metric_column("id")
    assert _is_non_metric_column("ID")
    assert _is_non_metric_column("序号")
    assert _is_non_metric_column("No.")
    assert _is_non_metric_column("学号")
    assert _is_non_metric_column("姓名")
    assert _is_non_metric_column("班级")
    assert not _is_non_metric_column("大学物理下")
    assert not _is_non_metric_column("成绩")
    assert not _is_non_metric_column("销售额")


# ── 序号列检测 ──
def test_sequence_column_detection():
    assert _is_sequence_column([1, 2, 3, 4, 5, 6, 7])  # 行号
    assert _is_sequence_column([100, 200, 300, 400, 500, 600])  # 学号跨度
    assert not _is_sequence_column([70, 62, 66, 86, 27, 70, 82])  # 成绩
    assert not _is_sequence_column([5, 3, 9, 2, 7, 1, 8])  # 乱序


# ── 多行采样：首行是表头文本的列不误判为数值列 ──
def test_find_columns_multi_row_sampling():
    columns = ["id", "大学物理下", "概率论与数理统计"]
    rows = [
        [1, "大学物理下", "概率论"],  # 模拟表头错位：首行是文本
        [2, 70, 62],
        [3, 29, 42],
        [4, 66, 86],
        [5, 27, 70],
    ]
    date_col, numeric = _find_columns(columns, rows)
    # id 列（黑名单外）与成绩列都是数值列
    assert "大学物理下" in numeric
    assert "概率论与数理统计" in numeric


# ── 选列：跳过 id/序号列，选中成绩列 ──
def test_pick_model_column_skips_id_and_sequence():
    # 模拟 SELECT * 带出 id（等差）+ 成绩列（非等差，真实成绩形态）
    columns = ["id", "大学物理下", "概率论与数理统计"]
    scores1 = [70, 62, 66, 86, 27, 70, 82, 55, 90, 43, 68, 74, 51, 88, 60, 77,
               45, 92, 58, 63, 71, 49, 83, 66, 54, 79, 61, 72, 47, 85, 59, 76, 50, 64]
    rows = [[i + 1, scores1[i], 100 - scores1[i]] for i in range(34)]
    col, values = _pick_model_column(columns, rows)
    assert col == "大学物理下"  # id 被跳过，选到第一个业务数值列
    assert values == [float(s) for s in scores1]


# ── 选列：全部列都是序号/非指标列 → 返回 None ──
def test_pick_model_column_all_non_metric():
    columns = ["学号", "姓名"]
    rows = [[100 + i, f"学生{i}"] for i in range(10)]
    col, values = _pick_model_column(columns, rows)
    assert col is None and values is None


# ── Excel 标题行识别：标题+表头+数据 → 正确建表 ──
def test_import_excel_title_row_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "期中成绩.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["2025-2026学年第一学期期中考试成绩"])  # 标题行（1 个单元格）
    ws.append(["No.", "班级", "学号", "姓名", "性别", "大学物理下", "概率论与数理统计"])
    ws.append([1, 13002401, 2024211056, "漆诚鹏", "男", 70, 62])
    ws.append([2, 13002401, 2024211437, "燕佳鑫", "女", 29, 42])
    wb.save(xlsx)

    result = import_excel(str(xlsx), "test_domain")
    assert result["error"] is None, result["error"]
    assert result["tables"][0]["rows"] == 2

    db = sqlite3.connect(Config.get_db_path("test_domain"))
    cols = [r[1] for r in db.execute('PRAGMA table_info("Sheet1")')]
    first = db.execute('SELECT * FROM "Sheet1"').fetchone()
    db.close()
    # 真实表头成为列名（标题行被跳过）
    assert cols[1:] == ["No.", "班级", "学号", "姓名", "性别", "大学物理下", "概率论与数理统计"]
    # 第一行数据是真实数据（含 id 列偏移：id,No.,班级,学号,姓名,性别,大学物理下,概率论）
    assert first[6] == 70 and first[7] == 62


# ── 正常 Excel（首行即表头）不受影响 ──
def test_import_excel_normal_header_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "普通.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["姓名", "成绩"])
    ws.append(["张三", 80])
    ws.append(["李四", 90])
    wb.save(xlsx)

    result = import_excel(str(xlsx), "test_domain")
    assert result["error"] is None
    assert result["tables"][0]["rows"] == 2

    db = sqlite3.connect(Config.get_db_path("test_domain"))
    cols = [r[1] for r in db.execute('PRAGMA table_info("Sheet")')]
    db.close()
    assert cols[1:] == ["姓名", "成绩"]


# ── fix_sql 兜底：聚合 SQL 数据点太少 → 重生成明细 SQL 后建模成功 ──
def test_analyze_fix_sql_fallback(tmp_path, monkeypatch):
    """monkeypatch 模拟：初始聚合 SQL 只有 1 行 → fix_sql 返回明细 SQL → 建模成功"""
    import sqlite3 as _sqlite3

    # 建测试域库：一张 5 行明细表
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    db_path = Config.get_db_path("fix_domain")
    conn = _sqlite3.connect(db_path)
    conn.execute('CREATE TABLE "成绩" ("班级" TEXT, "姓名" TEXT, "分数" INTEGER)')
    conn.executemany('INSERT INTO "成绩" VALUES (?, ?, ?)',
                     [("1班", "A", 70), ("1班", "B", 62), ("1班", "C", 66), ("1班", "D", 86), ("1班", "E", 27)])
    conn.commit()
    conn.close()

    from core import modeling

    async def fake_generate_sql(question, domain, history=None):
        # 初始：聚合 SQL（全班 1 行）
        return {"sql": 'SELECT "班级", AVG("分数") AS avg FROM "成绩" GROUP BY "班级"', "error": None}

    async def fake_fix_sql(question, bad_sql, error_msg, domain=None, history=None, conv_history=None):
        # 修正为明细 SQL
        return {"sql": 'SELECT "分数" FROM "成绩"', "error": None}

    monkeypatch.setattr(modeling, "generate_sql", fake_generate_sql)
    monkeypatch.setattr(modeling, "fix_sql", fake_fix_sql)
    monkeypatch.setattr(modeling, "call_deepseek", lambda messages, temperature=0.3, max_tokens=512: "测试摘要")

    import asyncio
    result = asyncio.run(analyze("分析成绩的趋势变化", domain="fix_domain"))
    assert result["error"] is None, result["error"]
    assert result["modeling"].get("column") == "分数"
    assert result["modeling"].get("data_points") == 5
    # 无时间列 → timeseries 提示
    assert result["modeling"].get("note") == "该数据无时间列，趋势基于行序计算，仅供参考"


def test_analyze_fix_sql_fallback_fails(tmp_path, monkeypatch):
    """fix_sql 也失败（仍返回聚合/无效 SQL）→ 报友好错误"""
    import sqlite3 as _sqlite3

    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    db_path = Config.get_db_path("fix_domain2")
    conn = _sqlite3.connect(db_path)
    conn.execute('CREATE TABLE "成绩" ("班级" TEXT, "姓名" TEXT, "分数" INTEGER)')
    conn.executemany('INSERT INTO "成绩" VALUES (?, ?, ?)',
                     [("1班", "A", 70), ("1班", "B", 62), ("1班", "C", 66), ("1班", "D", 86), ("1班", "E", 27)])
    conn.commit()
    conn.close()

    from core import modeling

    async def fake_generate_sql(question, domain, history=None):
        return {"sql": 'SELECT "班级", AVG("分数") AS avg FROM "成绩" GROUP BY "班级"', "error": None}

    async def fake_fix_sql(question, bad_sql, error_msg, domain=None, history=None, conv_history=None):
        return {"sql": "", "error": "LLM 未返回有效 SQL"}

    monkeypatch.setattr(modeling, "generate_sql", fake_generate_sql)
    monkeypatch.setattr(modeling, "fix_sql", fake_fix_sql)
    monkeypatch.setattr(modeling, "call_deepseek", lambda messages, temperature=0.3, max_tokens=512: "测试摘要")

    import asyncio
    result = asyncio.run(analyze("分析成绩的趋势变化", domain="fix_domain2"))
    assert result["error"]  # 有错误信息（数据不足，不再静默）
