"""
比赛数据导入工具：Excel → SQLite（多行业支持）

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
DATA_DIR = r"E:\吴组\题一数据\结构化数据"
SCHEMA_FILE = os.path.join(DATA_DIR, "数据表结构.xlsx")
OUTPUT_DB = r"E:\python\project\CQ-ai-contest-data-analysis\backend\data\sample.db"

# 行业 → Excel 文件映射
INDUSTRY_FILES = {
    "金融": os.path.join(DATA_DIR, "金融", "financial_asset_management.xlsx"),
    "医疗": os.path.join(DATA_DIR, "医疗", "Healthcare_Analytics_Competition.xlsx"),
    "通信": os.path.join(DATA_DIR, "通信", "telecom_operations_db.xlsx"),
}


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


def parse_schemas(industry: str) -> dict:
    """从数据表结构.xlsx 提取指定行业的表结构和字段注释"""
    wb = openpyxl.load_workbook(SCHEMA_FILE, read_only=True)
    ws = wb[industry]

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


def import_industry(conn, industry: str, schemas: dict) -> int:
    """导入一个行业的数据，返回导入行数"""
    data_file = INDUSTRY_FILES[industry]
    if not os.path.exists(data_file):
        print(f"  ⚠ 数据文件不存在: {data_file}")
        return 0

    prefix = f"finance_" if industry == "金融" else (f"healthcare_" if industry == "医疗" else f"telecom_")
    wb = openpyxl.load_workbook(data_file, read_only=True)
    cursor = conn.cursor()
    total_rows = 0

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        table_name = f"{prefix}{sheet_name}"
        schema_info = schemas.get(sheet_name, {})
        table_cn = schema_info.get("cn_name", sheet_name)
        print(f"    导入 {table_name} ({table_cn})... ", end="", flush=True)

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

        # DROP if exists and CREATE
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

        # 批量导入数据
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
    return total_rows


def create_indices(conn):
    """为各表创建常用索引"""
    cursor = conn.cursor()
    index_defs = [
        # 金融
        ("idx_fin_clients_manager", "finance_clients(manager_id)"),
        ("idx_fin_portfolios_client", "finance_portfolios(client_id)"),
        ("idx_fin_transactions_portfolio", "finance_transactions(portfolio_id)"),
        ("idx_fin_transactions_product", "finance_transactions(product_id)"),
        ("idx_fin_holdings_portfolio", "finance_holdings(portfolio_id)"),
        ("idx_fin_holdings_product", "finance_holdings(product_id)"),
        ("idx_fin_risk_portfolio", "finance_risk_metrics(portfolio_id)"),
        # 医疗
        ("idx_med_encounters_patient", "healthcare_medical_encounters(patient_id)"),
        ("idx_med_encounters_dept", "healthcare_medical_encounters(department_id)"),
        ("idx_med_encounters_doctor", "healthcare_medical_encounters(doctor_id)"),
        ("idx_med_orders_encounter", "healthcare_medical_orders(encounter_id)"),
        ("idx_med_billing_encounter", "healthcare_billing_transactions(encounter_id)"),
        ("idx_med_billing_patient", "healthcare_billing_transactions(patient_id)"),
        ("idx_med_staff_dept", "healthcare_medical_staff(department_id)"),
        ("idx_med_equipment_encounter", "healthcare_medical_equipment_usage(encounter_id)"),
        # 通信
        ("idx_tel_subscriptions_customer", "telecom_subscriptions(customer_id)"),
        ("idx_tel_subscriptions_product", "telecom_subscriptions(product_id)"),
        ("idx_tel_cdr_msisdn", "telecom_cdr_detail(msisdn)"),
        ("idx_tel_bills_customer", "telecom_monthly_bills(customer_id)"),
        ("idx_tel_service_customer", "telecom_service_records(customer_id)"),
    ]

    print("  创建索引...")
    for idx_name, idx_cols in index_defs:
        try:
            cursor.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {idx_cols}")
        except Exception as e:
            print(f"    ⚠ {idx_name}: {e}")
    conn.commit()


def main():
    parser = argparse.ArgumentParser(description="比赛数据导入工具")
    parser.add_argument("industries", nargs="*", default=["金融", "医疗", "通信"],
                        help="要导入的行业（默认全部）")
    args = parser.parse_args()

    industries = [i for i in args.industries if i in INDUSTRY_FILES]
    if not industries:
        print(f"错误：未找到有效行业，可选: {list(INDUSTRY_FILES.keys())}")
        sys.exit(1)

    print(f"📦 将导入: {', '.join(industries)}")

    # 删除旧数据库（仅当导入全部行业时）
    if set(industries) == set(INDUSTRY_FILES.keys()) and os.path.exists(OUTPUT_DB):
        os.remove(OUTPUT_DB)

    conn = sqlite3.connect(OUTPUT_DB)
    grand_total = 0

    for industry in industries:
        print(f"\n📊 导入 {industry} 数据...")
        schemas = parse_schemas(industry)
        rows = import_industry(conn, industry, schemas)
        grand_total += rows

    # 创建索引
    print()
    create_indices(conn)

    # 验证
    print()
    cursor = conn.cursor()
    tables = cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    for (tname,) in tables:
        count = cursor.execute(f'SELECT COUNT(*) FROM "{tname}"').fetchone()[0]
        print(f"  {tname}: {count:,} 行")

    conn.close()

    size_mb = os.path.getsize(OUTPUT_DB) / 1024 / 1024
    print(f"\n✅ 完成：{grand_total:,} 行 → {OUTPUT_DB}")
    print(f"   数据库大小：{size_mb:.1f} MB")


if __name__ == "__main__":
    main()
