"""
比赛数据导入工具：Excel → SQLite

用法：
  python import_data.py

支持：
  - 金融（8 表，34 万行）
  - 医疗（待添加）
  - 通信（待添加）
"""
import sqlite3
import openpyxl
import os
import sys
import re
from pathlib import Path

# 数据源路径
DATA_DIR = r"E:\吴组\题一数据\结构化数据"
SCHEMA_FILE = os.path.join(DATA_DIR, "数据表结构.xlsx")
OUTPUT_DB = r"E:\python\project\CQ-ai-contest-data-analysis\backend\data\sample.db"


def infer_sqlite_type(values: list) -> str:
    """根据样本值推断 SQLite 列类型"""
    for v in values:
        if v is None:
            continue
        s = str(v)
        # 整数
        if re.match(r"^-?\d+$", s):
            continue
        # 小数
        if re.match(r"^-?\d+\.\d+$", s):
            return "REAL"
        # 布尔
        if s.lower() in ("true", "false"):
            continue
        # 看起来像日期
        if re.match(r"\d{4}-\d{2}-\d{2}", s):
            return "TEXT"
        # 非纯数字 → TEXT
        return "TEXT"
    return "INTEGER"


def parse_schemas():
    """从数据表结构.xlsx 提取表结构和字段注释"""
    wb = openpyxl.load_workbook(SCHEMA_FILE, read_only=True)
    ws = wb["金融"]

    tables = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        _, db_name, table_en, table_cn, table_desc, col_en, col_cn, col_comment = row
        if table_en not in tables:
            tables[table_en] = {
                "cn_name": table_cn,
                "description": table_desc,
                "columns": [],
            }
        tables[table_en]["columns"].append({
            "name": col_en,
            "cn_name": col_cn,
            "comment": col_comment,
        })

    wb.close()
    return tables


def create_database(data_file: str, output_db: str):
    """主函数：从 Excel 创建 SQLite 数据库"""
    schemas = parse_schemas()
    wb = openpyxl.load_workbook(data_file, read_only=True)

    # 删除旧数据库
    if os.path.exists(output_db):
        os.remove(output_db)

    conn = sqlite3.connect(output_db)
    cursor = conn.cursor()

    total_rows = 0

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        print(f"导入 {sheet_name}... ", end="", flush=True)

        # 读表头
        headers_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
        headers = [str(h).strip() for h in headers_row]

        # 读前 100 行采样来推断类型
        sample_values = {h: [] for h in headers}
        row_count = 0
        for row in ws.iter_rows(min_row=2, values_only=True):
            for i, h in enumerate(headers):
                sample_values[h].append(row[i] if i < len(row) else None)
            row_count += 1
            if row_count >= 100:
                break

        # 推断列类型
        col_types = {}
        for h in headers:
            col_types[h] = infer_sqlite_type(sample_values[h])

        # 构建 CREATE TABLE
        schema_info = schemas.get(sheet_name, {})
        table_cn = schema_info.get("cn_name", sheet_name)
        table_desc = schema_info.get("description", "")

        col_defs = []
        pk_set = False
        for h in headers:
            col_type = col_types[h]
            # 主键推断：以 _id 结尾且类型是 INTEGER
            is_pk = h.endswith("_id") or h == "id"
            if is_pk and col_type == "INTEGER" and not pk_set and h in ("id", sheet_name.rstrip("s") + "_id"):
                col_defs.append(f'"{h}" INTEGER PRIMARY KEY')
                pk_set = True
            else:
                col_defs.append(f'"{h}" {col_type}')

        if not pk_set:
            col_defs.insert(0, "id INTEGER PRIMARY KEY AUTOINCREMENT")

        # 创建表
        sql_create = f'CREATE TABLE IF NOT EXISTS "{sheet_name}" ({", ".join(col_defs)})'
        cursor.execute(sql_create)

        # 导入数据（重新遍历所有行）
        ws._cells = {}  # 重置 read_only 游标
        _headers_row = next(ws.iter_rows(min_row=1, max_row=1))
        placeholders = ", ".join(["?" for _ in headers])
        quoted_headers = ", ".join(f'"{h}"' for h in headers)
        sql_insert = f'INSERT INTO "{sheet_name}" ({quoted_headers}) VALUES ({placeholders})'

        batch = []
        actual_count = 0
        for row in ws.iter_rows(min_row=2, values_only=True):
            batch.append(tuple(row[i] if i < len(row) else None for i in range(len(headers))))
            if len(batch) >= 1000:
                cursor.executemany(sql_insert, batch)
                batch = []
            actual_count += 1

        if batch:
            cursor.executemany(sql_insert, batch)

        conn.commit()
        total_rows += actual_count
        print(f"{actual_count} 行 ✔ ({table_cn})")

        # 添加注释（如果有 schema 信息）
        if schema_info:
            for col in schema_info["columns"]:
                if col["name"] in headers:
                    comment = col.get("comment") or col.get("cn_name", "")
                    try:
                        cursor.execute(
                            f'SELECT sql FROM sqlite_master WHERE type="table" AND name="{sheet_name}"'
                        )
                    except:
                        pass

    wb.close()

    # 创建索引
    print("创建索引...")
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_clients_manager ON clients(manager_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_portfolios_client ON portfolios(client_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_transactions_portfolio ON transactions(portfolio_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_transactions_product ON transactions(product_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_holdings_portfolio ON holdings(portfolio_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_holdings_product ON holdings(product_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_risk_portfolio ON risk_metrics(portfolio_id)')
    conn.commit()

    # 验证
    for sheet_name in wb.sheetnames:
        count = cursor.execute(f'SELECT COUNT(*) FROM "{sheet_name}"').fetchone()[0]
        print(f"  {sheet_name}: {count:,} 行")

    conn.close()
    print(f"\n✅ 完成：{total_rows:,} 行数据导入 {output_db}")
    print(f"   数据库大小：{os.path.getsize(output_db) / 1024 / 1024:.1f} MB")


if __name__ == "__main__":
    data_file = os.path.join(DATA_DIR, "金融", "financial_asset_management.xlsx")
    if not os.path.exists(data_file):
        print(f"错误：找不到数据文件 {data_file}")
        sys.exit(1)

    create_database(data_file, OUTPUT_DB)
