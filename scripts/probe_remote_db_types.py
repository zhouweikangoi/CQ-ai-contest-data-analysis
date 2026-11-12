"""探针：psycopg2 返回的 Python 原生类型能否被 sqlite3 绑定

_import_from_db 里 `batch = [tuple(row) for row in rows]` 直接透传，
如果 psycopg2 返回 Decimal / bool / UUID / dict / timedelta / memoryview，
sqlite3 的 C 层绑定会抛 InterfaceError —— 且会在 xecutemany 时整批失败。
"""
import sqlite3
import uuid
from decimal import Decimal
from datetime import datetime, date, timedelta

conn = sqlite3.connect(":memory:")
conn.execute("CREATE TABLE t (a, b, c, d, e, f, g)")

cases = {
    "Decimal": Decimal("99.50"),
    "bool": True,
    "UUID": uuid.uuid4(),
    "dict(jsonb)": {"k": 1},
    "list(ARRAY)": [1, 2],
    "timedelta(interval)": timedelta(days=1),
    "memoryview(bytea)": memoryview(b"ab"),
    "datetime": datetime(2025, 1, 1, 12, 0),
    "date": date(2025, 1, 1),
    "bytes": b"ab",
    "None": None,
    "str": "x",
    "float": 1.5,
    "int": 3,
}

for name, val in cases.items():
    try:
        conn.execute("INSERT INTO t (a) VALUES (?)", (val,))
        print(f"OK   {name:22s} -> stored as {type(val).__name__}")
    except Exception as ex:
        print(f"FAIL {name:22s} -> {type(ex).__name__}: {ex}")
