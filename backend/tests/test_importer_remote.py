"""MySQL / PostgreSQL 导入路径（用模拟驱动）

背景：3.3 节宣称支持 5 类数据源，但 MySQL / PostgreSQL 两个分支此前
**没有任何测试**——既没有单测，也没有可用的远程实例跑过。一旦 pymysql
返回的列元组顺序、类型串映射、或 `DROP/CREATE/INSERT` 拼接有问题，
导入会静默出错（或整表被跳过），而下游查询只是"结果偏少"，不会报错。

这里用最小可用的假驱动把整条链路跑通：连接 → 列表 → DESCRIBE/查列 →
建本地 SQLite 表 → 分批取数 → 插入 → 返回行数。真实实例的连通性仍无法
在此验证，但方言无关的逻辑（类型映射、主键选择、列名消毒、失败上报）
可以锁死。
"""
from __future__ import annotations

import sqlite3
import sys
import types

import pytest

from core import importer as imp


class _FakeCursor:
    def __init__(self, tables: dict[str, dict]):
        # tables: 表名 -> {"columns": [(名, 类型)], "rows": [tuple]}
        self._tables = tables
        self._result: list = []
        self._pending: list[tuple] = []
        self.executed: list[str] = []

    def execute(self, sql: str, params=None):
        self.executed.append(sql)
        s = " ".join(sql.split())
        if s.upper().startswith("SHOW TABLES"):
            self._result = [(n,) for n in self._tables]
            return
        if s.upper().startswith("DESCRIBE"):
            name = s.split("`")[1]
            self._result = [(c, t) + ("YES",) * 4 for c, t in self._tables[name]["columns"]]
            return
        if "pg_tables" in s:
            self._result = [(n,) for n in self._tables]
            return
        if "information_schema.columns" in s:
            name = (params or ("",))[0]
            self._result = [(c, t) for c, t in self._tables[name]["columns"]]
            return
        if s.upper().startswith("SELECT * FROM"):
            key = s.split("`")[1] if "`" in s else s.split('"')[1]
            self._pending = list(self._tables[key]["rows"])
            if key in self._tables and self._tables[key].get("raise_on_select"):
                raise RuntimeError("permission denied")
            return
        self._result = []

    def fetchall(self):
        return list(self._result)

    def fetchmany(self, n):
        batch, self._pending = self._pending[:n], self._pending[n:]
        return batch


class _FakeConn:
    def __init__(self, tables):
        self._tables = tables
        self._cur = _FakeCursor(tables)
        self.closed = False

    def cursor(self):
        return self._cur

    def close(self):
        self.closed = True


def _install_fake_driver(monkeypatch, module_name: str, tables: dict) -> dict:
    """把 pymysql / psycopg2 换成返回假连接的模块"""
    holder: dict = {}

    def connect(**kwargs):
        holder["kwargs"] = kwargs
        holder["conn"] = _FakeConn(tables)
        return holder["conn"]

    mod = types.ModuleType(module_name)
    mod.connect = connect
    monkeypatch.setitem(sys.modules, module_name, mod)
    return holder


TABLES = {
    "orders": {
        "columns": [("order_id", "bigint"), ("amount", "decimal(10,2)"),
                    ("channel", "varchar(32)"), ("created_at", "datetime")],
        "rows": [(1, 99.5, "app", "2025-01-01"), (2, 12.0, "web", "2025-01-02")],
    },
    "broken": {
        "columns": [("id", "int")],
        "rows": [],
        "raise_on_select": True,
    },
}


@pytest.mark.parametrize("db_type,module", [("mysql", "pymysql"), ("postgresql", "psycopg2")])
def test_import_from_db_creates_tables_and_rows(tmp_path, monkeypatch, db_type, module):
    db_path = tmp_path / f"{db_type}.db"
    monkeypatch.setattr(imp.Config, "get_db_path", staticmethod(lambda domain: str(db_path)))
    holder = _install_fake_driver(monkeypatch, module, {"orders": TABLES["orders"]})

    fn = imp.import_from_mysql if db_type == "mysql" else imp.import_from_postgresql
    r = fn({"host": "h", "user": "u", "password": "p", "database": "d"}, "demo")

    assert r["error"] is None
    assert r["failed"] == []
    assert r["tables"] == [{"name": "orders", "rows": 2}]

    conn = sqlite3.connect(db_path)
    cols = {row[1]: row[2] for row in conn.execute("PRAGMA table_info(orders)")}
    # bigint -> INTEGER，decimal -> REAL，varchar/datetime -> TEXT
    assert cols["amount"] == "REAL"
    assert cols["channel"] == "TEXT"
    assert cols["created_at"] == "TEXT"
    # order_id 以 _id 结尾且为整数 → 设为主键，不额外加自增 id
    assert cols["order_id"] == "INTEGER"
    assert "id" not in cols
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
    # 连接参数被正确传入（MySQL 用 database=，PostgreSQL 用 dbname=）
    assert holder["kwargs"].get("database") == "d" or holder["kwargs"].get("dbname") == "d"


def test_import_reports_partial_failure(tmp_path, monkeypatch):
    """一张表失败不能静默：要出现在 failed 里，成功表照常导入。"""
    db_path = tmp_path / "partial.db"
    monkeypatch.setattr(imp.Config, "get_db_path", staticmethod(lambda domain: str(db_path)))
    _install_fake_driver(monkeypatch, "pymysql", TABLES)

    r = imp.import_from_mysql({"database": "d"}, "demo")
    assert r["error"] is None
    assert [t["name"] for t in r["tables"]] == ["orders"]
    assert [f["table"] for f in r["failed"]] == ["broken"]
    assert "permission denied" in r["failed"][0]["error"]


def test_import_all_tables_failed_returns_error(tmp_path, monkeypatch):
    db_path = tmp_path / "allfail.db"
    monkeypatch.setattr(imp.Config, "get_db_path", staticmethod(lambda domain: str(db_path)))
    _install_fake_driver(monkeypatch, "pymysql", {"broken": TABLES["broken"]})

    r = imp.import_from_mysql({"database": "d"}, "demo")
    assert r["tables"] == []
    assert r["error"] and "全部 1 张表导入失败" in r["error"]


def test_import_unknown_db_type(tmp_path, monkeypatch):
    monkeypatch.setattr(imp.Config, "get_db_path",
                        staticmethod(lambda domain: str(tmp_path / "x.db")))
    r = imp._import_from_db("oracle", {}, "demo")
    assert r["tables"] == [] and "不支持" in r["error"]


def test_import_table_with_bare_id_column(tmp_path, monkeypatch):
    """最常见的主键写法 `id INTEGER` 不应触发建表冲突（曾导致整表被跳过）"""
    db_path = tmp_path / "bareid.db"
    monkeypatch.setattr(imp.Config, "get_db_path", staticmethod(lambda domain: str(db_path)))
    _install_fake_driver(monkeypatch, "pymysql", {
        "users": {"columns": [("id", "int"), ("name", "varchar(20)")],
                  "rows": [(1, "a"), (2, "b")]},
    })

    r = imp.import_from_mysql({"database": "d"}, "demo")
    assert r["failed"] == []
    assert r["tables"] == [{"name": "users", "rows": 2}]

    conn = sqlite3.connect(db_path)
    info = {row[1]: (row[2], row[5]) for row in conn.execute("PRAGMA table_info(users)")}
    assert set(info) == {"id", "name"}          # 没有重复的 id 列
    assert info["id"][1] == 1                    # id 是主键
