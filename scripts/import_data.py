"""
比赛数据导入工具：Excel → 独立 SQLite 数据库（每域一个文件，表名无前缀）

用法：
  python import_data.py              # 导入全部行业
  python import_data.py 金融          # 仅导入金融
  python import_data.py 医疗 通信     # 导入指定行业
"""
import sqlite3
import openpyxl
import os
import sys
import re
import argparse
from pathlib import Path

# 数据源配置
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "赛题1：智能数据分析系统", "结构化数据")
INDUSTRY_FILES = {
    "金融": os.path.join(DATA_DIR, "金融", "financial_asset_management.xlsx"),
    "医疗": os.path.join(DATA_DIR, "医疗", "Healthcare_Analytics_Competition.xlsx"),
    "通信": os.path.join(DATA_DIR, "通信", "telecom_operations_db.xlsx"),
}

# 行业 → 域 key → 数据库文件名
INDUSTRY_DOMAIN = {
    "金融": "finance",
    "医疗": "healthcare",
    "通信": "telecom",
}

# 数据库输出目录
DB_DIR = os.path.join(os.path.dirname(__file__), "..", "backend", "data")


def infer_sqlite_type(values: list) -> str:
    """根据样本值推断 SQLite 列类型"""
    for v in values:
        if v is None:
            continue
        s = str(v)
        if re.match(r"^-?\d+\.\d+$", s):
            return "REAL"
        if re.match(r"^-?\d+$", s):
            continue
        if s.lower() in ("true", "false"):
            continue
        if re.match(r"\d{4}-\d{2}-\d{2}", s):
            return "TEXT"
        return "TEXT"
    return "INTEGER"


def import_industry(data_file: str, db_path: str) -> int:
    """导入一个行业的数据到独立数据库，返回导入行数"""
    if not os.path.exists(data_file):
        print(f"  ⚠ 数据文件不存在: {data_file}")
        return 0

    # 删除旧数据库重建
    if os.path.exists(db_path):
        os.remove(db_path)

    wb = openpyxl.load_workbook(data_file, read_only=True)
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    total_rows = 0

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        table_name = sheet_name  # 无前缀，直接用 sheet 名
        print(f"    导入 {table_name}... ", end="", flush=True)

        # 读表头
        headers_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
        headers = [str(h).strip() for h in headers_row]

        # 采样前 100 行推断类型
        sample_values = {h: [] for h in headers}
        row_count = 0
        for row in ws.iter_rows(min_row=2, values_only=True):
            for i, h in enumerate(headers):
                sample_values[h].append(row[i] if i < len(row) else None)
            row_count += 1
            if row_count >= 100:
                break

        col_types = {h: infer_sqlite_type(sample_values[h]) for h in headers}

        # DROP + CREATE
        cursor.execute(f'DROP TABLE IF EXISTS "{table_name}"')

        col_defs = []
        pk_set = False
        for h in headers:
            col_type = col_types[h]
            if h.endswith("_id") and col_type == "INTEGER" and not pk_set:
                col_defs.append(f'"{h}" INTEGER PRIMARY KEY')
                pk_set = True
            else:
                col_defs.append(f'"{h}" {col_type}')

        if not pk_set:
            col_defs.insert(0, "id INTEGER PRIMARY KEY AUTOINCREMENT")

        sql_create = f'CREATE TABLE "{table_name}" ({", ".join(col_defs)})'
        cursor.execute(sql_create)

        # 批量导入
        quoted_h = ", ".join(f'"{h}"' for h in headers)
        placeholders = ", ".join(["?" for _ in headers])
        sql_insert = f'INSERT OR IGNORE INTO "{table_name}" ({quoted_h}) VALUES ({placeholders})'

        batch = []
        actual_count = 0
        for row in ws.iter_rows(min_row=2, values_only=True):
            batch.append(tuple(row[i] if i < len(row) else None for i in range(len(headers))))
            if len(batch) >= 5000:
                cursor.executemany(sql_insert, batch)
                batch = []
            actual_count += 1

        if batch:
            cursor.executemany(sql_insert, batch)

        conn.commit()
        total_rows += actual_count
        print(f"{actual_count:,} 行 ✔")

    wb.close()
    conn.close()
    return total_rows


def main():
    parser = argparse.ArgumentParser(description="比赛数据导入工具（独立数据库版）")
    parser.add_argument("industries", nargs="*", default=["金融", "医疗", "通信"],
                        help="要导入的行业（默认全部）")
    args = parser.parse_args()

    industries = [i for i in args.industries if i in INDUSTRY_FILES]
    if not industries:
        print(f"错误：未找到有效行业，可选: {list(INDUSTRY_FILES.keys())}")
        sys.exit(1)

    os.makedirs(DB_DIR, exist_ok=True)
    print(f"📦 将导入: {', '.join(industries)}")
    print(f"   输出目录: {DB_DIR}")

    grand_total = 0

    for industry in industries:
        domain = INDUSTRY_DOMAIN[industry]
        db_path = os.path.join(DB_DIR, f"{domain}.db")
        print(f"\n📊 导入 {industry} → {domain}.db")
        rows = import_industry(INDUSTRY_FILES[industry], db_path)
        grand_total += rows

    # 验证
    print(f"\n{'='*50}")
    for industry in industries:
        domain = INDUSTRY_DOMAIN[industry]
        db_path = os.path.join(DB_DIR, f"{domain}.db")
        if os.path.exists(db_path):
            conn = sqlite3.connect(db_path)
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            print(f"\n{industry} ({domain}.db):")
            for (tname,) in tables:
                count = conn.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
                print(f"  {tname}: {count:,} 行")
            conn.close()
            size_mb = os.path.getsize(db_path) / 1024 / 1024
            print(f"  数据库大小: {size_mb:.1f} MB")

    print(f"\n✅ 完成：共 {grand_total:,} 行")


if __name__ == "__main__":
    main()
