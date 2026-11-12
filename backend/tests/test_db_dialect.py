"""MySQL / PostgreSQL 方言与类型适配

本文件补的是 test_importer_remote.py 覆盖不到的三类风险：

1. **值类型绑定（真 bug，本次修复）**
   psycopg2 把 PG 原生类型解成 Decimal / UUID / dict / list / timedelta，
   而 sqlite3 的绑定层只认 None/int/float/str/bytes。旧代码
   `batch = [tuple(row) for row in rows]` 直接透传，`executemany` 遇到任一个
   不可绑定值就**整批放弃**——表现是整张表进 failed，不是某几格为空。
   一个含 NUMERIC 金额或 UUID 主键的 PG 库，几乎每张表都会踩到。

2. **类型名子串误判（真 bug，本次修复）**
   旧实现用 `"INT" in t` 判断整数，`POINT`（几何点）、`INTERVAL`（时间间隔）
   全部被判成 INTEGER 列。

3. **方言 SQL 串台（预防性）**
   `SHOW TABLES` / `DESCRIBE` 是 MySQL 专有，`pg_tables` 是 PG 专有。
   把 5 条方言 SQL 抽成 REMOTE_SQL 后可以逐条断言不会抄错分支。

口径（答辩时说清楚）：这里仍然**不是**真实实例连通性测试。它锁定的是
"驱动返回 X → 本地 SQLite 落库是否正确"，不覆盖网络、认证、服务端版本差异、
权限、字符集协商。真实实例未验证这一点不因为本文件而改变。
"""
from __future__ import annotations

import sqlite3
import sys
import types
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from core import importer as imp


# ─── 假驱动：故意返回 psycopg2 风格的真实 Python 对象 ─────────────

class _Cursor:
    def __init__(self, tables: dict[str, dict]):
        self._tables = tables
        self._result: list = []
        self._pending: list = []
        self.executed: list[str] = []

    def execute(self, sql: str, params=None):
        s = " ".join(sql.split())
        self.executed.append(s)
        if s.upper().startswith("SHOW TABLES") or "pg_tables" in s:
            self._result = [(n,) for n in self._tables]
        elif s.upper().startswith("DESCRIBE"):
            self._result = list(self._tables[s.split("`")[1]]["columns"])
        elif "information_schema.columns" in s:
            self._result = list(self._tables[(params or ("",))[0]]["columns"])
        elif s.upper().startswith("SELECT * FROM"):
            key = s.split("`")[1] if "`" in s else s.split('"')[1]
            # 模拟取数途中驱动炸掉（超长字段、权限、连接断）——
            # 此时本地表已建好，用来验证失败后是否清理干净
            if self._tables[key].get("raise_on_fetch"):
                raise RuntimeError("driver blew up mid-stream")
            self._pending = list(self._tables[key]["rows"])
        else:
            self._result = []

    def fetchall(self):
        return list(self._result)

    def fetchmany(self, n):
        batch, self._pending = self._pending[:n], self._pending[n:]
        return batch


class _Conn:
    def __init__(self, tables):
        self._cur = _Cursor(tables)

    def cursor(self):
        return self._cur

    def close(self):
        pass


def _install(monkeypatch, module: str, tables: dict) -> dict:
    """替换 pymysql / psycopg2；返回 holder，holder["cur"].executed 是执行过的语句"""
    holder: dict = {}

    def connect(**kwargs):
        conn = _Conn(tables)
        holder["cur"] = conn.cursor()
        return conn

    mod = types.ModuleType(module)
    mod.connect = connect
    monkeypatch.setitem(sys.modules, module, mod)
    return holder


# ─── 1. 值类型绑定 ────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expect", [
    (None, None),
    (True, 1),                       # bool 必须先于 int 判断，否则原样透传 True
    (False, 0),
    (3, 3),
    (1.5, 1.5),
    ("x", "x"),
    (b"ab", b"ab"),
    (Decimal("99.50"), 99.5),        # NUMERIC / DECIMAL
    (uuid.UUID("12345678-1234-5678-1234-567812345678"),
     "12345678-1234-5678-1234-567812345678"),
    ({"k": "v"}, '{"k": "v"}'),      # jsonb
    ([1, "a"], '[1, "a"]'),          # ARRAY
    (timedelta(hours=2), "2:00:00"),  # interval
    (memoryview(b"ab"), b"ab"),      # bytea
    (datetime(2025, 1, 1, 12, 0), "2025-01-01 12:00:00"),
])
def test_coerce_value_flattens_unbindable_types(raw, expect):
    assert imp._coerce_value(raw) == expect


def test_every_coerced_value_is_sqlite_bindable():
    """反向闸门：转换后的值必须真的能被 sqlite3 绑定

    只看返回值相等不够——如果漏了某个类型，这里会直接炸。
    """
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (a)")
    samples = [
        Decimal("0.1"), uuid.uuid4(), {"a": 1}, [1, 2], (1, 2),
        timedelta(seconds=90), memoryview(b"x"), datetime(2025, 5, 1),
        True, 1, 1.0, "s", b"b", None,
    ]
    for v in samples:
        conn.execute("INSERT INTO t VALUES (?)", (imp._coerce_value(v),))
    assert conn.execute("SELECT COUNT(*) FROM t").fetchone()[0] == len(samples)


def test_pg_table_with_native_types_imports(tmp_path, monkeypatch):
    """核心回归：含 uuid/numeric/bool/jsonb/array/interval 的 PG 表必须能导进来

    修复前这张表 100% 失败（第一个 Decimal 就让 executemany 抛 InterfaceError，
    整表进 failed）。
    """
    db_path = tmp_path / "pg.db"
    monkeypatch.setattr(imp.Config, "get_db_path", staticmethod(lambda d: str(db_path)))
    _install(monkeypatch, "psycopg2", {
        "orders": {
            "columns": [
                ("id", "uuid"),
                ("amount", "numeric(10,2)"),
                ("paid", "boolean"),
                ("meta", "jsonb"),
                ("tags", "ARRAY"),
                ("sla", "interval"),
                ("created_at", "timestamp with time zone"),
                ("loc", "point"),
            ],
            "rows": [(
                uuid.UUID("12345678-1234-5678-1234-567812345678"),
                Decimal("99.50"), True, {"k": "v"}, ["a", "b"],
                timedelta(hours=2), datetime(2025, 1, 1, 12, 0), "(1,2)",
            )],
        },
    })

    r = imp.import_from_postgresql({"database": "d"}, "demo")
    assert r["error"] is None
    assert r["failed"] == []
    assert r["tables"] == [{"name": "orders", "rows": 1}]

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        'SELECT id, amount, paid, meta, tags, sla, created_at, loc FROM orders'
    ).fetchone()
    assert row[0] == "12345678-1234-5678-1234-567812345678"
    assert row[1] == 99.5
    assert row[2] == 1
    assert row[3] == '{"k": "v"}'
    assert row[4] == '["a", "b"]'
    assert row[5] == "2:00:00"
    assert row[6] == "2025-01-01 12:00:00"
    assert row[7] == "(1,2)"


# ─── 2. 类型名映射 ────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expect", [
    # 整数
    ("int", "INTEGER"), ("integer", "INTEGER"), ("bigint", "INTEGER"),
    ("tinyint(1)", "INTEGER"),
    ("smallint", "INTEGER"), ("serial", "INTEGER"), ("bigserial", "INTEGER"),
    ("int8", "INTEGER"),
    # 布尔
    ("boolean", "INTEGER"), ("bool", "INTEGER"),
    # 浮点 / 定点
    ("numeric(10,2)", "REAL"), ("decimal(8,3)", "REAL"), ("float", "REAL"),
    ("float8", "REAL"), ("double precision", "REAL"), ("real", "REAL"),
    # 回归：money 曾落在浮点集里，但 psycopg2 返回的是 '$1,234.56' 这类
    # 本地化字符串，声明 REAL 会让数值列装文本、SUM() 静默为 0
    ("money", "TEXT"),
    # 文本
    ("varchar(32)", "TEXT"), ("character varying(64)", "TEXT"),
    ("text", "TEXT"), ("uuid", "TEXT"), ("jsonb", "TEXT"), ("json", "TEXT"),
    ("timestamp with time zone", "TEXT"), ("timestamp without time zone", "TEXT"),
    ("date", "TEXT"), ("bytea", "TEXT"), ("inet", "TEXT"),
    # 回归：这 3 个曾因为 "INT" 是子串被判成 INTEGER
    ("point", "TEXT"), ("interval", "TEXT"), ("print", "TEXT"),
])
def test_type_mapping_uses_word_boundary(raw, expect):
    assert imp._map_db_type_to_sqlite(raw) == expect


def test_type_mapping_never_crashes_on_odd_input():
    for raw in ("", None, "  ", "int(11) unsigned zerofill"):
        assert imp._map_db_type_to_sqlite(raw) in {"INTEGER", "REAL", "TEXT"}


# ─── 2b. 真实 MySQL 实例挖出的两个边界 ───────────────────────────

@pytest.mark.parametrize("raw,expect", [
    ("bigint unsigned", "TEXT"),        # 上限 2^64-1，SQLite 装不下
    ("BIGINT(20) UNSIGNED", "TEXT"),
    ("int unsigned", "INTEGER"),        # 上限 2^32-1，装得下
    ("smallint unsigned", "INTEGER"),
    ("bigint", "INTEGER"),              # 有符号 bigint 正好等于 SQLite 上限
])
def test_unsigned_bigint_maps_to_text(raw, expect):
    """BIGINT UNSIGNED 必须落 TEXT

    真实实例实测：max(id) = 18446744073709551615 绑定时报
    OverflowError: Python int too large to convert to SQLite INTEGER。
    """
    assert imp._map_db_type_to_sqlite(raw) == expect


def test_oversized_int_becomes_text_not_float():
    """2^63 边界：装得下留 int，装不下转字符串

    转 float 会丢精度：18446744073709551615 进双精度变成 1.8446744073709552e19，
    末尾数字全错，主键直接撞号。转 str 才能原样保留。
    """
    assert imp._coerce_value(2 ** 63 - 1) == 2 ** 63 - 1
    assert imp._coerce_value(2 ** 63) == str(2 ** 63)
    assert imp._coerce_value(18446744073709551615) == "18446744073709551615"
    assert imp._coerce_value(-(2 ** 63)) == -(2 ** 63)
    assert imp._coerce_value(-(2 ** 63) - 1) == str(-(2 ** 63) - 1)


def test_pg_money_stays_text_and_declares_text():
    """PG 的 money 必须落 TEXT，且不能被声明成数值列

    真实实例实测：psycopg2 把 money 解成按 lc_monetary 本地化的字符串
    `'$1,234.56'`。原映射把 money 归进浮点集 → 列声明 REAL、值却是文本。
    SQLite 动态类型不报错，但 `SUM(c_money)` 会把这些值当 0 —— 聚合静默
    出错（不抛异常，结果就是错的），比导入失败更难发现。

    修法：声明 TEXT（与内容一致），并在文档里要求数值分析时显式 `money::numeric`。
    """
    assert imp._map_db_type_to_sqlite("money") == "TEXT"
    # 值本身原样保留，不做有损解析（本地化格式千差万别，解析必错）
    assert imp._coerce_value("$1,234.56") == "$1,234.56"
    # 数值列里绝不能出现这种文本：验证 typeof() 与实际声明一致
    import sqlite3
    conn = sqlite3.connect(":memory:")
    conn.execute('CREATE TABLE t (m TEXT)')
    conn.execute("INSERT INTO t VALUES (?)", (imp._coerce_value("$1,234.56"),))
    assert conn.execute("SELECT typeof(m) FROM t").fetchone()[0] == "text"


def test_failed_table_is_dropped_instead_of_left_half_written(tmp_path, monkeypatch):
    """单表失败必须整表消失，不能留半截数据

    真实实例上踩到：一张表的第二行溢出报错进 failed，但第一行已经写入并
    commit 了——表里留了 1 行。下游查得到数据，看不出少了一半，比没有表更危险。
    """
    db_path = tmp_path / "rollback.db"
    monkeypatch.setattr(imp.Config, "get_db_path", staticmethod(lambda d: str(db_path)))
    _install(monkeypatch, "pymysql", {
        "good": {"columns": [("id", "int")], "rows": [(1,), (2,)]},
        "boom": {"columns": [("id", "int")], "rows": [], "raise_on_fetch": True},
    })

    r = imp.import_from_mysql({"database": "d"}, "demo")
    assert [t["name"] for t in r["tables"]] == ["good"]
    assert [f["table"] for f in r["failed"]] == ["boom"]

    conn = sqlite3.connect(db_path)
    names = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "good" in names
    assert "boom" not in names, "失败的表不该留下（哪怕是空的）"
    assert conn.execute("SELECT COUNT(*) FROM good").fetchone()[0] == 2


# ─── 3. 方言 SQL 不串台 ───────────────────────────────────────────

def test_remote_sql_shapes():
    my = imp.REMOTE_SQL["mysql"]
    pg = imp.REMOTE_SQL["postgresql"]

    # 列表：MySQL 用 SHOW TABLES，PG 查 pg_tables，互不出现
    assert "SHOW TABLES" in my["list_tables"]
    assert "pg_tables" not in my["list_tables"]
    assert "pg_tables" in pg["list_tables"]
    assert "SHOW TABLES" not in pg["list_tables"]

    # 列元数据：MySQL DESCRIBE（无参数），PG information_schema（%s 占位）
    assert my["describe"].startswith("DESCRIBE")
    assert "information_schema" not in my["describe"]
    assert "information_schema" in pg["describe"]
    assert "%s" in pg["describe"]
    assert "%s" not in my["describe"]

    # 标识符引号风格：MySQL 反引号，PG 双引号
    assert "`" in my["select_all"] and '"' not in my["select_all"]
    assert '"' in pg["select_all"] and "`" not in pg["select_all"]


@pytest.mark.parametrize("db_type,module,own,foreign", [
    ("mysql", "pymysql", ["SHOW TABLES", "DESCRIBE"],
     ["pg_tables", "information_schema"]),
    ("postgresql", "psycopg2", ["pg_tables", "information_schema"],
     ["SHOW TABLES", "DESCRIBE"]),
])
def test_actual_executed_sql_matches_dialect(tmp_path, monkeypatch,
                                             db_type, module, own, foreign):
    """真正发出去的语句要落在自己方言里——防止两个分支被复制粘贴搞混"""
    db_path = tmp_path / f"{db_type}.db"
    monkeypatch.setattr(imp.Config, "get_db_path", staticmethod(lambda d: str(db_path)))
    tables = {"t1": {"columns": [("id", "int"), ("v", "varchar(8)")],
                     "rows": [(1, "a")]}}
    holder = _install(monkeypatch, module, tables)

    fn = imp.import_from_mysql if db_type == "mysql" else imp.import_from_postgresql
    r = fn({"database": "d"}, "demo")
    assert r["failed"] == []

    joined = " | ".join(holder["cur"].executed)
    for kw in own:
        assert kw.lower() in joined.lower(), f"{db_type} 分支缺少自己的语句: {kw}"
    for kw in foreign:
        assert kw.lower() not in joined.lower(), f"{db_type} 分支混入了对方语句: {kw}"
