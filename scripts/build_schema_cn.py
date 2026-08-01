"""
解析 数据表结构.xlsx → backend/data/schema_cn.json

输出格式：
{
  "finance": {
    "clients": {
      "table_cn": "客户表",
      "description": "存储客户基本信息...",
      "columns": {"client_id": {"cn": "客户ID", "comment": "主键..."}, ...}
    },
    ...
  },
  ...
}
"""
import json
import sys
from pathlib import Path

import openpyxl

SCHEMA_FILE = Path(r"E:\吴组\题一数据\结构化数据\数据表结构.xlsx")
OUTPUT_FILE = Path(__file__).parent.parent / "backend" / "data" / "schema_cn.json"

DOMAIN_MAP = {"金融": "finance", "医疗": "healthcare", "通信": "telecom"}


def main():
    wb = openpyxl.load_workbook(SCHEMA_FILE, read_only=True)
    result = {}

    for sheet_name in wb.sheetnames:
        domain = DOMAIN_MAP.get(sheet_name)
        if not domain:
            continue

        ws = wb[sheet_name]
        tables = {}
        for row in ws.iter_rows(min_row=2, values_only=True):
            (_, _, table_en, table_cn, table_desc, col_en, col_cn, col_comment) = row
            if not table_en:
                continue
            if table_en not in tables:
                tables[table_en] = {
                    "table_cn": table_cn or "",
                    "description": table_desc or "",
                    "columns": {},
                }
            tables[table_en]["columns"][col_en] = {
                "cn": col_cn or "",
                "comment": col_comment or "",
            }

        result[domain] = tables
        print(f"{domain}: {len(tables)} 张表")

    wb.close()

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(f"✅ 已保存: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
