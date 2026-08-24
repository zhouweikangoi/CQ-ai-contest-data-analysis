"""数据导入测试：重复列名去重 / CSV 空表头兜底"""
import csv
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
