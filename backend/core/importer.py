"""
数据导入引擎：Excel/CSV → SQLite

从 scripts/import_data.py 提取核心逻辑，封装为可复用的异步导入函数。
支持 Excel（每 sheet → 一张表）和 CSV（单文件 → 单表）。
"""
import csv
import json
import os
import re
import sqlite3
import unicodedata
from pathlib import Path

import openpyxl

from config import config


# ─── 自定义域持久化 ─────────────────────────────────────────────

def _custom_domains_path() -> Path:
    return Path(config.CUSTOM_DOMAINS_FILE)


def load_custom_domains() -> dict[str, dict]:
    """加载自定义域列表 → {key: {label, prefix}}"""
    path = _custom_domains_path()
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_custom_domains(domains: dict[str, dict]) -> None:
    """保存自定义域列表"""
    path = _custom_domains_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(domains, f, ensure_ascii=False, indent=2)


def register_custom_domain(key: str, label: str, prefix: str) -> None:
    """注册一个新的自定义域"""
    domains = load_custom_domains()
    domains[key] = {"label": label, "prefix": prefix}
    save_custom_domains(domains)


def get_domain_prefix(domain: str) -> str:
    """获取域前缀：先查内置域，再查自定义域"""
    if domain in config.DOMAIN_PREFIXES:
        return config.DOMAIN_PREFIXES[domain]
    custom = load_custom_domains()
    if domain in custom:
        return custom[domain]["prefix"]
    return f"{domain}_"


# ─── 前缀生成 ─────────────────────────────────────────────────

def sanitize_prefix(name: str) -> str:
    """
    将用户输入的域名转为安全的表名前缀。
    - 中文 → 拼音首字母（简单实现，无额外依赖）
    - 英文/数字保留
    - 其他字符去除
    - 末尾加 _
    """
    result = []
    for ch in name:
        if ch.isascii() and ch.isalnum():
            result.append(ch.lower())
        elif unicodedata.category(ch).startswith("Lo"):
            # CJK 字符 → 取 unicode name 的首字母
            try:
                uname = unicodedata.name(ch, "")
                if uname:
                    result.append(uname[0].lower())
            except ValueError:
                pass
    prefix = "".join(result)
    if not prefix:
        prefix = "custom"
    return f"{prefix}_"


# ─── 类型推断 ─────────────────────────────────────────────────

def _infer_sqlite_type(values: list) -> str:
    """根据样本值推断 SQLite 列类型（复用 import_data.py 逻辑）"""
    for v in values:
        if v is None:
            continue
        s = str(v).strip()
        if not s:
            continue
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


# ─── Excel 导入 ──────────────────────────────────────────────

def import_excel(file_path: str, domain: str) -> dict:
    """
    导入 Excel 文件：每个 sheet → 一张表

    Returns: {"tables": [{"name": str, "rows": int}], "error": str | None}
    """
    prefix = get_domain_prefix(domain)
    db_path = config.DB_PATH
    imported_tables = []

    try:
        wb = openpyxl.load_workbook(file_path, read_only=True)
    except Exception as e:
        return {"tables": [], "error": f"无法打开 Excel 文件: {e}"}

    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            table_name = f"{prefix}{sheet_name}"

            # 读表头
            try:
                headers_row = next(ws.iter_rows(min_row=1, max_row=1, values_only=True))
            except StopIteration:
                continue  # 空 sheet

            headers = [str(h).strip() if h else f"col_{i}" for i, h in enumerate(headers_row)]
            if not headers:
                continue

            # 采样前 100 行推断类型
            sample_values = {h: [] for h in headers}
            row_count = 0
            for row in ws.iter_rows(min_row=2, values_only=True):
                for i, h in enumerate(headers):
                    sample_values[h].append(row[i] if i < len(row) else None)
                row_count += 1
                if row_count >= 100:
                    break

            col_types = {h: _infer_sqlite_type(sample_values[h]) for h in headers}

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

            # 批量插入
            quoted_h = ", ".join(f'"{h}"' for h in headers)
            placeholders = ", ".join(["?" for _ in headers])
            sql_insert = f'INSERT OR IGNORE INTO "{table_name}" ({quoted_h}) VALUES ({placeholders})'

            batch = []
            actual_count = 0
            for row in ws.iter_rows(min_row=2, values_only=True):
                batch.append(tuple(
                    row[i] if i < len(row) else None for i in range(len(headers))
                ))
                if len(batch) >= 5000:
                    cursor.executemany(sql_insert, batch)
                    batch = []
                actual_count += 1

            if batch:
                cursor.executemany(sql_insert, batch)

            conn.commit()
            imported_tables.append({"name": table_name, "rows": actual_count})

        return {"tables": imported_tables, "error": None}

    except Exception as e:
        return {"tables": imported_tables, "error": f"导入失败: {e}"}
    finally:
        conn.close()
        wb.close()


# ─── CSV 导入 ─────────────────────────────────────────────────

def import_csv(file_path: str, domain: str, table_name: str | None = None) -> dict:
    """
    导入 CSV 文件 → 一张表

    Args:
        file_path: CSV 文件路径
        domain: 域名
        table_name: 表名（不含前缀），默认从文件名推断

    Returns: {"tables": [{"name": str, "rows": int}], "error": str | None}
    """
    prefix = get_domain_prefix(domain)
    db_path = config.DB_PATH

    if not table_name:
        table_name = Path(file_path).stem
    # 清理表名：只保留字母数字下划线
    table_name = re.sub(r"[^\w]", "_", table_name)
    full_table_name = f"{prefix}{table_name}"

    try:
        with open(file_path, "r", encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            headers = next(reader)
            headers = [h.strip() for h in headers if h.strip()]
            if not headers:
                return {"tables": [], "error": "CSV 文件无有效表头"}

            # 读取所有行
            all_rows = list(reader)
    except Exception as e:
        return {"tables": [], "error": f"无法读取 CSV 文件: {e}"}

    # 采样推断类型
    sample_values = {h: [] for h in headers}
    for row in all_rows[:100]:
        for i, h in enumerate(headers):
            val = row[i] if i < len(row) else None
            sample_values[h].append(val)

    col_types = {h: _infer_sqlite_type(sample_values[h]) for h in headers}

    conn = sqlite3.connect(db_path)
    try:
        cursor = conn.cursor()
        cursor.execute(f'DROP TABLE IF EXISTS "{full_table_name}"')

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

        cursor.execute(f'CREATE TABLE "{full_table_name}" ({", ".join(col_defs)})')

        # 批量插入
        quoted_h = ", ".join(f'"{h}"' for h in headers)
        placeholders = ", ".join(["?" for _ in headers])
        sql_insert = f'INSERT OR IGNORE INTO "{full_table_name}" ({quoted_h}) VALUES ({placeholders})'

        batch = []
        actual_count = 0
        for row in all_rows:
            batch.append(tuple(
                row[i] if i < len(row) else None for i in range(len(headers))
            ))
            if len(batch) >= 5000:
                cursor.executemany(sql_insert, batch)
                batch = []
            actual_count += 1

        if batch:
            cursor.executemany(sql_insert, batch)

        conn.commit()
        return {"tables": [{"name": full_table_name, "rows": actual_count}], "error": None}

    except Exception as e:
        return {"tables": [], "error": f"导入失败: {e}"}
    finally:
        conn.close()
