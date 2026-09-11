"""数据导入测试：重复列名去重 / CSV 空表头兜底"""
import csv
import re
import sqlite3
from pathlib import Path

import openpyxl

from config import Config
from core.importer import import_csv, import_excel, _dedupe_headers


# ── 列名去重单元测试 ──
def test_dedupe_headers_basic():
    assert _dedupe_headers(["姓名", "补考", "补考"]) == ["姓名", "补考", "补考_2"]
    assert _dedupe_headers(["a", "a", "a"]) == ["a", "a_2", "a_3"]
    assert _dedupe_headers(["a", "b", "c"]) == ["a", "b", "c"]
    assert _dedupe_headers([]) == []


def test_dedupe_headers_unique_suffix():
    """已带序号后缀的列不受影响"""
    assert _dedupe_headers(["补考", "补考_2", "补考"]) == ["补考", "补考_2", "补考_3"]


# ── Excel 重复列名导入 ──
def test_import_excel_duplicate_columns(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "成绩表.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "成绩"
    ws.append(["姓名", "补考", "补考", "总分"])
    ws.append(["张三", 60, 70, 130])
    ws.append(["李四", 55, 80, 135])
    wb.save(xlsx)

    result = import_excel(str(xlsx), "test_domain")
    assert result["error"] is None, result["error"]
    assert result["tables"][0]["rows"] == 2

    db = sqlite3.connect(Config.get_db_path("test_domain"))
    cols = [r[1] for r in db.execute('PRAGMA table_info("成绩")')]
    db.close()
    # 无主键时自动加 id 列，其后才是数据列（重复列名已去重）
    assert cols[1:] == ["姓名", "补考", "补考_2", "总分"]


# ── CSV 重复列名 + 空表头导入 ──
def test_import_csv_duplicate_and_empty_header(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    csv_path = tmp_path / "数据.csv"
    with open(csv_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["姓名", "补考", "补考", ""])
        w.writerow(["张三", 60, 70, 999])

    result = import_csv(str(csv_path), "test_domain")
    assert result["error"] is None, result["error"]
    assert result["tables"][0]["rows"] == 1

    db = sqlite3.connect(Config.get_db_path("test_domain"))
    cols = [r[1] for r in db.execute('PRAGMA table_info("数据")')]
    rows = db.execute('SELECT * FROM "数据"').fetchall()
    db.close()
    # 空表头补 col_3，重复列名补考_2，数据按位置对齐不错位
    assert cols[1:] == ["姓名", "补考", "补考_2", "col_3"]
    assert rows[0][4] == 999  # 原第 4 列数据仍在 col_3（含 id 列偏移）


# ── 幽灵列裁剪（Excel 右侧空列/格式残留会让 openpyxl 撑到几千列，
#    原样建表会报 SQLite "too many columns on Sheet1"——用户上传实测踩过） ──

def test_import_excel_ghost_columns_trimmed(tmp_path, monkeypatch):
    """远端只有格式、没有值的列应被裁掉，导入正常"""
    from openpyxl.styles import Font

    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "wide.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["姓名", "年龄", "城市"])
    ws.append(["张三", 20, "重庆"])
    ws.append(["李四", 31, "北京"])
    ws.cell(row=1, column=4000).font = Font(bold=True)  # 幽灵列：只有样式
    wb.save(xlsx)

    result = import_excel(str(xlsx), "ghost")
    assert result["error"] is None, result["error"]
    conn = sqlite3.connect(Config.get_db_path("ghost"))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(Sheet1)")]
    rows = conn.execute("SELECT * FROM Sheet1").fetchall()
    conn.close()
    assert cols == ["id", "姓名", "年龄", "城市"]
    assert len(rows) == 2  # 采样行没丢


def test_import_excel_too_wide_gives_friendly_error(tmp_path, monkeypatch):
    """真·超宽表：给出中文友好提示，而不是暴露 SQLite 原始报错"""
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "toowide.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    for c in range(1, 1201):
        ws.cell(row=1, column=c).value = f"col{c}"
    ws.append(["x"] * 1200)
    wb.save(xlsx)

    result = import_excel(str(xlsx), "toowide")
    assert result["error"] is not None
    assert "超过单表上限" in result["error"]
    assert "too many columns" not in result["error"].lower()


def test_import_csv_ghost_columns_trimmed(tmp_path, monkeypatch):
    """CSV 行尾多余逗号产生的空列应被裁掉"""
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    csv_path = tmp_path / "trailing.csv"
    csv_path.write_text(
        "姓名,年龄,城市,,,,\n张三,20,重庆,,,,\n李四,31,北京,,,,\n", encoding="utf-8"
    )
    result = import_csv(str(csv_path), "ghostcsv")
    assert result["error"] is None, result["error"]
    conn = sqlite3.connect(Config.get_db_path("ghostcsv"))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(trailing)")]
    rows = conn.execute("SELECT * FROM trailing").fetchall()
    conn.close()
    assert cols == ["id", "姓名", "年龄", "城市"]
    assert len(rows) == 2


# ── 脏输入加固（人编辑过的 Excel/CSV 比程序生成的脏得多） ──

def test_import_excel_real_datetime_cells(tmp_path, monkeypatch):
    """真·日期单元格（openpyxl 返回 datetime/date）应存成规范文本，
    不依赖 sqlite3 的默认日期适配器（Python 3.12 起已弃用，将来会直接报错）"""
    import datetime

    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "dates.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["姓名", "入职日期", "打卡时间"])
    ws.append(["张三", datetime.date(2024, 3, 15), datetime.datetime(2024, 3, 15, 9, 30)])
    ws.append(["李四", datetime.date(2023, 12, 1), datetime.datetime(2023, 12, 1, 18, 5)])
    wb.save(xlsx)

    result = import_excel(str(xlsx), "dirty")
    assert result["error"] is None, result["error"]
    conn = sqlite3.connect(Config.get_db_path("dirty"))
    rows = conn.execute("SELECT 姓名, 入职日期, 打卡时间 FROM Sheet1 ORDER BY 姓名").fetchall()
    conn.close()
    assert rows[0] == ("张三", "2024-03-15", "2024-03-15 09:30:00")
    assert rows[1] == ("李四", "2023-12-01", "2023-12-01 18:05:00")


def test_import_excel_excel_serial_dates(tmp_path, monkeypatch):
    """列名有日期语义但值是 Excel 序列号（45000 之类）→ 转成 YYYY-MM-DD"""
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "serial.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["姓名", "入职日期"])
    for name, serial in [("张三", 45000), ("李四", 45100), ("王五", 45200)]:
        ws.append([name, serial])
    wb.save(xlsx)

    result = import_excel(str(xlsx), "serial")
    assert result["error"] is None, result["error"]
    conn = sqlite3.connect(Config.get_db_path("serial"))
    vals = [r[0] for r in conn.execute("SELECT 入职日期 FROM Sheet1 ORDER BY id")]
    conn.close()
    assert all(re.match(r"^\d{4}-\d{2}-\d{2}$", v) for v in vals), vals
    assert vals[0] == "2023-03-15"  # 45000 → 1899-12-30 + 45000 天


def test_import_excel_multilevel_header(tmp_path, monkeypatch):
    """两级表头（合并单元格分组）→ 合并列名 '分组_子列'"""
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "twolevel.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["", "2024年", "", "2025年", ""])       # 合并单元格：只有首格有值
    ws.append(["产品", "销量", "收入", "销量", "收入"])
    ws.append(["A", 10, 100, 12, 130])
    wb.save(xlsx)

    result = import_excel(str(xlsx), "twolevel")
    assert result["error"] is None, result["error"]
    conn = sqlite3.connect(Config.get_db_path("twolevel"))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(Sheet1)")]
    row = conn.execute("SELECT * FROM Sheet1").fetchone()
    conn.close()
    assert "2024年_销量" in cols and "2025年_收入" in cols
    assert "产品" in cols                        # 空分组列保留子表头
    assert row[cols.index("2024年_销量")] == 10   # 数据未错位


def test_import_excel_sparse_header_not_mistaken_as_multilevel(tmp_path, monkeypatch):
    """普通表头有空洞（空格 <50%）不应被误判为两级表头（回归保护）"""
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    xlsx = tmp_path / "sparse.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["姓名", "", "城市", "金额"])   # 1/4 空洞 → 不是两级表头
    ws.append(["张三", "备注A", "重庆", 100])
    wb.save(xlsx)

    result = import_excel(str(xlsx), "sparse")
    assert result["error"] is None, result["error"]
    conn = sqlite3.connect(Config.get_db_path("sparse"))
    cols = [r[1] for r in conn.execute("PRAGMA table_info(Sheet1)")]
    conn.close()
    assert cols == ["id", "姓名", "col_1", "城市", "金额"]  # 保持原逻辑：空表头补 col_N


def test_import_csv_gbk_encoding(tmp_path, monkeypatch):
    """Excel 另存的 GBK 编码 CSV 应能正常导入（原先会 UnicodeDecodeError）"""
    monkeypatch.setattr(Config, "DB_DIR", str(tmp_path))
    csv_path = tmp_path / "gbk.csv"
    csv_path.write_bytes("姓名,城市\n张三,重庆\n李四,北京\n".encode("gbk"))

    result = import_csv(str(csv_path), "gbkcsv")
    assert result["error"] is None, result["error"]
    conn = sqlite3.connect(Config.get_db_path("gbkcsv"))
    rows = conn.execute("SELECT 姓名, 城市 FROM gbk ORDER BY id").fetchall()
    conn.close()
    assert rows == [("张三", "重庆"), ("李四", "北京")]
