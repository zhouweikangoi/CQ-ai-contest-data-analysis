"""只读直连（MySQL / PostgreSQL）回归测试

前置：本地有可用测试实例，否则整组 skip。
    PG: 127.0.0.1:5433 库 demo（D:\\pgtest，initdb -A trust）
    MySQL: 127.0.0.1:3307（D:\\mysqltest）

这组测试守的是三件容易退化的事：
1. 内置三域**永远**不走直连（否则 680 题提交集与 45 题基准换底座）；
2. 直连的只读是服务端强制的，不是靠应用层拦关键字；
3. 带空格/大写表名、27 种列类型的值不会被驱动层对象（Decimal/UUID/dict）打挂。
"""
import json

import pytest

PG_CFG = {
    "type": "postgresql",
    "host": "127.0.0.1",
    "port": 5433,
    "user": "postgres",
    "password": "",
    "database": "demo",
}


def _pg_available() -> bool:
    try:
        from core import remote
        return bool(remote.probe(PG_CFG).get("ok"))
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _pg_available(), reason="PG 测试实例 5433/demo 不可用")


@pytest.fixture()
def pg_domain(tmp_path, monkeypatch):
    """把 pgdemo 域登记到临时配置文件，避免污染真实 custom_domains.json"""
    from config import Config
    from core import remote

    cfg_file = tmp_path / "custom_domains.json"
    cfg_file.write_text(json.dumps({
        "pgdemo": {"label": "PG 直连", "backend": PG_CFG},
        "finance": {"label": "不该生效"},       # 内置域即使被写入也不得走直连
    }, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(Config, "CUSTOM_DOMAINS_FILE", str(cfg_file), raising=False)
    remote._CFG_CACHE["mtime"] = None
    remote._CFG_CACHE["data"] = {}
    remote.clear_schema_cache()
    yield "pgdemo"
    remote._CFG_CACHE["mtime"] = None
    remote._CFG_CACHE["data"] = {}
    remote.clear_schema_cache()


def test_builtin_domains_never_remote(pg_domain):
    """内置三域恒为 SQLite：基准数据不能被直连配置劫持"""
    from core.remote import is_remote
    from core.db import get_connection

    assert not is_remote("finance")
    conn = get_connection("finance", readonly=True)
    try:
        assert conn.__class__.__name__ == "Connection"   # sqlite3.Connection
    finally:
        conn.close()


def test_reflect_matches_sqlite_schema_shape(pg_domain):
    """反射结构必须与 db._read_table_schemas 同形（下游 11 处按此取值）"""
    from core.db import get_table_schemas

    schemas = get_table_schemas(pg_domain, max_age=0)
    names = {s["table_name"] for s in schemas}
    # 带空格与大写的表名是最容易被引号处理写错的
    assert {"UpperTable", "order detail", "pg_wide_types"} <= names

    for s in schemas:
        assert set(s) >= {"table_name", "display_name", "columns", "sample_rows", "row_count"}
        for c in s["columns"]:
            # 必须映射成 SQLite 类型名，否则 _load_table_ranges 的
            # "INT"/"TEXT"/"CHAR" 判断会全部落空
            assert c["type"] in {"INTEGER", "REAL", "TEXT"}


def test_execute_and_coerce_driver_types(pg_domain):
    """Decimal / UUID / dict / list / timedelta 不得让整次查询失败"""
    from core.db import execute_query

    r = execute_query('SELECT * FROM "order detail" LIMIT 2', domain=pg_domain)
    assert r["columns"] == ["id", "qty", "price"]

    r2 = execute_query("SELECT * FROM pg_wide_types LIMIT 1", domain=pg_domain)
    row = dict(zip(r2["columns"], r2["rows"][0]))
    assert isinstance(row["c_uuid"], str)            # UUID → str
    assert isinstance(row["c_numeric"], float)       # Decimal → float
    assert isinstance(row["c_jsonb"], str)           # jsonb → JSON 文本
    json.loads(row["c_jsonb"])                       # 仍是合法 JSON


def test_readonly_enforced_by_server(pg_domain):
    """写操作必须被服务端只读事务拒绝（绕过 execute_query 的 LIMIT 追加）"""
    from core.db import get_connection

    conn = get_connection(pg_domain, readonly=True)
    try:
        with pytest.raises(Exception) as ei:
            conn.execute("INSERT INTO pg_orders (id) VALUES (999)")
        assert "read-only" in str(ei.value).lower()
    finally:
        conn.close()


def test_reject_non_select_before_execute(pg_domain):
    """应用层先拦非 SELECT，不依赖服务端兜底"""
    from core.db import execute_query

    for sql in ("DELETE FROM pg_orders", "DROP TABLE pg_orders", "UPDATE pg_orders SET price=0"):
        with pytest.raises(ValueError):
            execute_query(sql, domain=pg_domain)


def test_error_does_not_poison_next_query(pg_domain):
    """一条 SQL 报错后，同池连接仍能继续服务（PG 事务 aborted 的坑）"""
    from core.db import execute_query

    with pytest.raises(Exception):
        execute_query("SELECT no_such_column FROM pg_orders", domain=pg_domain)
    assert execute_query("SELECT 1 AS ok", domain=pg_domain)["rows"] == [(1,)]


def test_timeout_is_server_side(pg_domain):
    """超时由 statement_timeout 触发，1 秒预算不能跑满 5 秒"""
    import time
    from core.db import execute_query

    t0 = time.monotonic()
    with pytest.raises(Exception):
        execute_query("SELECT pg_sleep(5)", domain=pg_domain, timeout=1)
    assert time.monotonic() - t0 < 3
