"""只读直连（MySQL / PostgreSQL）——与 SQLite 并列的第二条查询路径

为什么不重构成统一 Dialect 层
----------------------------
SQLite 路径上有 680 题提交集与 45 题金标准基准，改它是给自己制造回归。
本模块的定位是「加一条并列路径」：默认域仍走 `db.get_connection` 原逻辑，
只有 `custom_domains.json` 里显式配了 `backend` 的域才会进来。

安全边界（三道）
----------------
1. **只读会话**：PG `set_session(readonly=True)`；MySQL
   `SET SESSION TRANSACTION READ ONLY`。这是服务端强制的，不是拦关键字。
2. **执行超时**：PG `statement_timeout`；MySQL `max_execution_time`。
   到点由服务端终止并返回错误，不依赖客户端中断。
3. **行数上限**：无 LIMIT 的 SQL 自动追加（与 SQLite 路径同策略）。

方言细节（踩过才知道）
----------------------
- MySQL 默认 sql_mode **不含 ANSI_QUOTES**，`"col"` 会被当字符串字面量，
  `SELECT DISTINCT "col" FROM "t"` 静默变成选常量。必须在该会话里打开
  ANSI_QUOTES，否则值域采样与范围提示全部失效且不报错。
- psycopg2 返回 Decimal/UUID/dict/list/timedelta，sqlite3 绑不了；这里复用
  `importer._coerce_value` 的同款压平逻辑，保证与导入路径行为一致。
- PG 的 `COUNT(*)` 是全表扫（无 MVCC 可见性索引），大表上可能几秒；
  超时则降级用 `pg_class.reltuples` 估算。
"""
from __future__ import annotations

import re
import sqlite3
import threading
from typing import Any

from config import Config

# 直连域的表结构缓存（与 db 的 TTL 缓存独立：那份按 SQLite 库文件路径做键）
_SCHEMA_CACHE: dict[str, tuple[float, list]] = {}
_SCHEMA_LOCK = threading.Lock()
SCHEMA_TTL = 60.0

# 域配置文件快照缓存
# 为什么必须缓存：`remote_config` 会被 `get_connection` 每次调用，而 get_connection
# 在一次问答里至少走 5~10 次（结构反射、值域采样、范围提示、试运行、正式执行）。
# 每次去 json.load 一个文件会把「读盘」摊到每个查询上——这是纯开销，且与命中率
# 无关。按 mtime 失效，改配置后无需重启即可生效。
_CFG_CACHE: dict = {"mtime": None, "data": {}}
_CFG_LOCK = threading.Lock()


def _domains_snapshot() -> dict:
    """读取域登记表（按文件 mtime 缓存）"""
    from pathlib import Path
    path = Path(Config.CUSTOM_DOMAINS_FILE)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    with _CFG_LOCK:
        if _CFG_CACHE["mtime"] == mtime:
            return _CFG_CACHE["data"]
    from core.importer import load_custom_domains
    data = load_custom_domains()
    with _CFG_LOCK:
        _CFG_CACHE["mtime"] = mtime
        _CFG_CACHE["data"] = data
    return data

# 单表 COUNT(*) 的探测预算（秒）；超时降级为估算行数
_COUNT_TIMEOUT_MS = 3000


def remote_config(domain: str) -> dict | None:
    """域 → 直连配置；非直连域返回 None（调用方据此走原 SQLite 路径）

    配置形状（存于 custom_domains.json）::

        "pgdemo": {
          "label": "PG 直连示例",
          "backend": {"type": "postgresql", "host": "127.0.0.1", "port": 5433,
                      "user": "postgres", "password": "", "database": "demo"}
        }
    """
    if not domain:
        return None
    # 内置三域只走 SQLite：它们是基准数据的载体，不允许被直连配置劫持
    if domain in getattr(Config, "DOMAIN_PREFIXES", {}):
        return None
    try:
        info = _domains_snapshot().get(domain) or {}
    except Exception:
        return None
    backend = info.get("backend")
    if not isinstance(backend, dict) or not backend.get("type"):
        return None
    return backend


def is_remote(domain: str) -> bool:
    return remote_config(domain) is not None


# ─── 连接 ─────────────────────────────────────────────────────


def _connect(cfg: dict):
    """建立只读连接（调用方负责 close）"""
    kind = (cfg.get("type") or "").lower()
    if kind == "postgresql":
        import psycopg2
        conn = psycopg2.connect(
            host=cfg.get("host", "127.0.0.1"),
            port=int(cfg.get("port", 5432)),
            user=cfg.get("user", "postgres"),
            password=cfg.get("password", ""),
            dbname=cfg.get("database", ""),
            connect_timeout=5,
        )
        # 服务端强制只读：直连最怕的就是模型写出 UPDATE
        conn.set_session(readonly=True, autocommit=False)
        return conn
    if kind == "mysql":
        import pymysql
        conn = pymysql.connect(
            host=cfg.get("host", "127.0.0.1"),
            port=int(cfg.get("port", 3306)),
            user=cfg.get("user", "root"),
            password=cfg.get("password", ""),
            database=cfg.get("database", ""),
            charset="utf8mb4",
            connect_timeout=5,
            autocommit=False,
        )
        with conn.cursor() as cur:
            cur.execute("SET SESSION TRANSACTION READ ONLY")
            # 不开 ANSI_QUOTES 的话，双引号标识符会退化成字符串字面量
            cur.execute("SET SESSION sql_mode = CONCAT(@@sql_mode, ',ANSI_QUOTES')")
        return conn
    raise ValueError(f"不支持的直连类型: {kind}")


def _timeout_sql(kind: str, seconds: float) -> str | None:
    ms = max(1, int(seconds * 1000))
    if kind == "postgresql":
        return f"SET statement_timeout = {ms}"
    if kind == "mysql":
        return f"SET SESSION max_execution_time = {ms}"
    return None


def _coerce(v):
    """远程驱动返回值 → sqlite3 可绑定 / 可 JSON 序列化的原生类型"""
    from core.importer import _coerce_value
    return _coerce_value(v)


class RemoteCursor:
    """极薄的游标代理：只提供本项目用到的三个属性/方法"""

    def __init__(self, cur, coerce: bool = True):
        self._cur = cur
        self._coerce = coerce

    @property
    def description(self):
        return self._cur.description

    def fetchall(self):
        rows = self._cur.fetchall()
        return [tuple(_coerce(v) for v in r) for r in rows] if self._coerce else rows

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        return tuple(_coerce(v) for v in row) if self._coerce else row

    def close(self):
        try:
            self._cur.close()
        except Exception:
            pass


class RemoteConnection:
    """DB-API 兼容的最小代理：execute / close / set_timeout

    之所以做成代理而不是改所有调用点：`text2sql._load_column_values`、
    `_load_table_ranges`、`db.execute_query` 都是 `conn.execute(...).fetchall()`
    的写法，代理一层就能全部复用，不必逐个改 SQL 或加分支。
    """

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.kind = (cfg.get("type") or "").lower()
        self._conn = _connect(cfg)
        self._timeout: float | None = None
        self._pool = None          # 由连接池接管后指向池对象
        self._closed = False

    # 与 sqlite3.Connection 对齐：调用方会设这个属性，这里无需生效
    row_factory = None

    # 文本转换目标类型：MySQL 的 CAST 不认 TEXT（只认 CHAR/BINARY/DECIMAL/
    # SIGNED/UNSIGNED/DATE/JSON），写成 `CAST(x AS TEXT)` 直接 1064 语法错误。
    # text2sql 的值域采样用它避免按方言分叉两套 SQL。
    @property
    def text_cast(self) -> str:
        return "CHAR" if self.kind == "mysql" else "TEXT"

    def alive(self) -> bool:
        """连接是否还能用（空闲连接可能被服务端或中间设备掐断）"""
        if self._closed:
            return False
        try:
            if getattr(self._conn, "closed", 0):
                return False
            with self._conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
            return True
        except Exception:
            return False

    def reset(self) -> None:
        """复用一个连接前清掉上一位使用者留下的状态"""
        try:
            self._conn.rollback()
        except Exception:
            pass
        self._timeout = None

    def set_timeout(self, seconds: float) -> None:
        """替代 SQLite 的 set_progress_handler：改由服务端强制超时

        记忆上次值：这个函数在每次查询前都会被调用（db._install_timeout），
        而 `SET statement_timeout` 是一次真实 round trip，重复发纯属浪费。
        """
        seconds = float(seconds)
        if self._timeout is not None and abs(self._timeout - seconds) < 1e-6:
            return
        self._timeout = seconds
        sql = _timeout_sql(self.kind, seconds)
        if sql:
            try:
                with self._conn.cursor() as cur:
                    cur.execute(sql)
            except Exception:
                pass

    def set_progress_handler(self, fn, n):  # noqa: ARG002 - 兼容旧调用
        """SQLite 专属钩子。远程库无法在客户端中断，改用 set_timeout。"""
        return None

    def execute(self, sql: str, params=None) -> RemoteCursor:
        cur = self._conn.cursor()
        try:
            cur.execute(sql, params) if params else cur.execute(sql)
        except Exception:
            try:
                cur.close()
            except Exception:
                pass
            # 关键：PG 里任一句报错会把整个事务置为 aborted，后续命令全部
            # InFailedSqlTransaction。值域采样/范围提示是在同一连接上循环
            # 执行几十条探测 SQL 的，不在这里恢复事务状态，第一条失败就会
            # 让后面全部落空（症状是「值域注入静默为空」，不报错）。
            try:
                self._conn.rollback()
                # 只读事务回滚后重新声明只读，避免驱动重开写事务
                if self.kind == "postgresql":
                    self._conn.set_session(readonly=True, autocommit=False)
            except Exception:
                pass
            raise
        return RemoteCursor(cur)

    def cursor(self):
        return self._conn.cursor()

    def commit(self):  # 只读会话，commit 是空操作
        pass

    def rollback(self):
        try:
            self._conn.rollback()
        except Exception:
            pass

    def close(self):
        """归还连接池；池外连接才真正关闭

        为什么 close 不能直接关：调用方（`db.execute_query`、值域采样）都是
        「拿连接 → 用 → close」的短生命周期写法，一次问答要重复 5~10 次。
        直连建连实测 ~100ms（TCP + 认证 + 会话设置），比 SQLite 的 1.3ms 差
        两个数量级，不复用就等于每问白扔半秒。
        """
        if self._pool is not None:
            pool, self._pool = self._pool, None
            pool.release(self)
            return
        self._real_close()

    def _real_close(self):
        self._closed = True
        try:
            self._conn.rollback()  # 只读事务直接丢弃
        except Exception:
            pass
        try:
            self._conn.close()
        except Exception:
            pass


# ─── 连接池 ───────────────────────────────────────────────────


class _ConnectionPool:
    """每个直连域一个极简空闲池

    不引入 SQLAlchemy 之类的池化实现：这里只需要「避免每问重建 5~10 次连接」，
    真正需要的是取出前的健康检查（空闲连接会被服务端或 NAT 掐断）。
    """

    # 空闲上限按「并发峰值」定，不是按域的表数量。实测 8 线程并发时 4 个槽位不够：
    # 每轮有 4 条连接归还即被丢弃，下轮又重建，PG 建连 ~100ms，长尾到 1.1s。
    def __init__(self, cfg: dict, max_idle: int = 8):
        self.cfg = cfg
        self.max_idle = max_idle
        self._idle: list[RemoteConnection] = []
        self._lock = threading.Lock()

    def acquire(self) -> RemoteConnection:
        while True:
            with self._lock:
                conn = self._idle.pop() if self._idle else None
            if conn is None:
                break
            if conn.alive():
                conn.reset()
                conn._pool = self
                return conn
            conn._real_close()
        conn = RemoteConnection(self.cfg)
        conn._pool = self
        return conn

    def release(self, conn: RemoteConnection) -> None:
        if conn._closed:
            return
        with self._lock:
            if len(self._idle) < self.max_idle:
                self._idle.append(conn)
                return
            # 池满时淘汰最旧的空闲连接，而不是关掉刚用完的这条。
            # 刚归还的连接最可能是「服务端还认」的，池底那条可能已被掐断；
            # 直接关新连接等于每轮都丢掉最热的那条。
            victim = self._idle.pop(0)
            self._idle.append(conn)
        victim._real_close()

    def close_all(self) -> None:
        with self._lock:
            idle, self._idle = self._idle, []
        for c in idle:
            c._real_close()


_POOLS: dict[str, _ConnectionPool] = {}
_POOLS_LOCK = threading.Lock()


def acquire(domain: str, cfg: dict | None = None) -> RemoteConnection:
    """取一条直连连接（调用方用完后照常 close，归还池中）"""
    cfg = cfg or remote_config(domain)
    if cfg is None:
        raise ValueError(f"域 {domain} 未配置直连后端")
    with _POOLS_LOCK:
        pool = _POOLS.get(domain)
        # 配置变了就换池，避免继续用旧 DSN 的连接
        if pool is None or pool.cfg != cfg:
            if pool is not None:
                pool.close_all()
            pool = _ConnectionPool(cfg)
            _POOLS[domain] = pool
    return pool.acquire()


# ─── 表结构反射 ───────────────────────────────────────────────


def _list_tables(conn: RemoteConnection) -> list[str]:
    if conn.kind == "postgresql":
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
            "ORDER BY table_name"
        ).fetchall()
    return [r[0] for r in rows]


def _columns(conn: RemoteConnection, table: str) -> list[dict]:
    if conn.kind == "postgresql":
        rows = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s "
            "ORDER BY ordinal_position",
            (table,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = DATABASE() AND table_name = %s "
            "ORDER BY ordinal_position",
            (table,),
        ).fetchall()
    # 映射成 SQLite 类型名：下游 _load_table_ranges 靠 "INT"/"TEXT"/"CHAR"
    # 这些子串判断列语义，直接给 PG 的 "integer"/"character varying" 会全部落空
    from core.importer import _map_db_type_to_sqlite
    return [{"name": r[0], "type": _map_db_type_to_sqlite(str(r[1]))} for r in rows]


def _quote(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _stat_rows(conn: RemoteConnection, table: str) -> int | None:
    """统计信息里的行数（O(1)）：PG 用 pg_class.reltuples，MySQL 用 information_schema"""
    try:
        if conn.kind == "postgresql":
            v = conn.execute(
                "SELECT reltuples::bigint FROM pg_class WHERE relname = %s",
                (table,),
            ).fetchone()
        else:
            v = conn.execute(
                "SELECT table_rows FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = %s",
                (table,),
            ).fetchone()
        if v and v[0] is not None:
            return int(v[0])
    except Exception:
        pass
    return None


def _estimate_rows(conn: RemoteConnection, table: str) -> int:
    """行数：优先统计信息，拿不到才真数一次

    为什么不一上来就 COUNT：PG 的 COUNT(*) 是全表扫，实测 200 万行要 1.25s，
    十张百万级表放一起冷反射就是十几秒，全卡在首问上。`row_count` 的下游只有
    prompt 里那行「行数: N」（见 text2sql 建 DDL 处），是量级信息，不需要精确值。
    统计信息为 0/缺失（新表未 ANALYZE、空表）时才 COUNT，那种情况表通常很小。
    """
    approx = _stat_rows(conn, table)
    if approx is not None and approx > 0:
        return approx
    try:
        conn.set_timeout(_COUNT_TIMEOUT_MS / 1000)
        val = conn.execute(f"SELECT COUNT(*) FROM {_quote(table)}").fetchone()
        return int(val[0]) if val else 0
    except Exception:
        return max(0, approx or 0)
    finally:
        try:
            conn.set_timeout(Config.SQL_TIMEOUT_SECONDS)
        except Exception:
            pass


def read_table_schemas(domain: str, max_age: float | None = None) -> list[dict]:
    """反射直连库的表结构，返回结构与 `db._read_table_schemas` 完全一致

    字段：table_name / display_name / columns[{name,type}] / sample_rows / row_count。
    保持一致是硬要求——下游 11 处调用方按这个结构取值，不能多一套方言。
    """
    cfg = remote_config(domain)
    if cfg is None:
        return []
    now = __import__("time").time()
    ttl = SCHEMA_TTL if max_age is None else float(max_age)
    if ttl > 0:
        with _SCHEMA_LOCK:
            hit = _SCHEMA_CACHE.get(domain)
        if hit and now - hit[0] <= ttl:
            return hit[1]

    # 走池而不是新建：冷反射本身只有 21 个往返（约 10ms），
    # 自己建连要 100ms~1s（PG 首次 fork backend 更慢），是这一跳的主要成本
    conn = acquire(domain, cfg)
    try:
        conn.set_timeout(Config.SQL_TIMEOUT_SECONDS)
        schemas = []
        for table in _list_tables(conn):
            cols = _columns(conn, table)
            if not cols:
                continue
            try:
                samples = conn.execute(
                    f"SELECT * FROM {_quote(table)} LIMIT 3"
                ).fetchall()
            except Exception:
                samples = []
            names = [c["name"] for c in cols]
            schemas.append({
                "table_name": table,
                "display_name": table,
                "columns": cols,
                "sample_rows": [dict(zip(names, row)) for row in samples],
                "row_count": _estimate_rows(conn, table),
            })
        with _SCHEMA_LOCK:
            _SCHEMA_CACHE[domain] = (now, schemas)
        return schemas
    finally:
        conn.close()


def clear_schema_cache(domain: str | None = None) -> None:
    with _SCHEMA_LOCK:
        if domain is None:
            _SCHEMA_CACHE.clear()
        else:
            _SCHEMA_CACHE.pop(domain, None)


def register_remote_domain(key: str, label: str, backend: dict) -> None:
    """把一个域登记为直连域（写入 custom_domains.json 的 backend 字段）

    与导入域共用同一个登记表，靠 `backend` 字段区分：有它就是直连，
    没有就是本地 SQLite 文件。这样 `/api/domains` 一处遍历即可覆盖两种形态。
    """
    from core.importer import load_custom_domains, save_custom_domains
    domains = load_custom_domains()
    domains[key] = {"label": label or key, "backend": backend}
    save_custom_domains(domains)
    with _CFG_LOCK:  # 立即失效，避免同一 mtime 精度内的旧快照
        _CFG_CACHE["mtime"] = None
        _CFG_CACHE["data"] = {}
    with _POOLS_LOCK:  # DSN 变了，旧连接不能再用
        _old = _POOLS.pop(key, None)
    if _old is not None:
        _old.close_all()
    clear_schema_cache(key)
    # 同时失效 db / text2sql 的两份缓存，否则新域还在用旧结构生成 SQL
    try:
        from core.db import clear_schema_cache as _cs
        from core.text2sql import clear_column_values_cache
        from core.sql_columns import clear_column_schema_cache
        _cs(key)
        clear_column_values_cache(key)
        clear_column_schema_cache(key)
    except Exception:
        pass


# ─── 连通性探测（给 API 用） ──────────────────────────────────


def _local_artifact(domain: str) -> dict:
    """该域在本地是否留有 SQLite 落地文件

    直连域的价值就体现在这里：`exists` 恒为 False。导入域则必然有一个
    与源库同量级的 .db 文件。前端把这个值直接摆出来，让「有没有搬数据」
    变成一行可核对的事实，而不是一句口头承诺。
    """
    from pathlib import Path

    if not domain:
        return {"exists": False, "bytes": 0}
    try:
        p = Path(Config.get_db_path(domain))
        if p.exists():
            return {"exists": True, "bytes": p.stat().st_size}
    except Exception:
        pass
    return {"exists": False, "bytes": 0}


def _server_fingerprint(conn) -> dict:
    """服务端指纹：版本号 + 服务端自身地址

    这两项只有真正建立了连接、并由**对端**回答一次查询才拿得到。本地快照
    无论怎么造都写不出「PostgreSQL 16.x @ 172.17.0.2」。用来回应
    「你怎么证明是直连而不是导入」——把对端的自述摆出来。
    """
    sql = (
        "SELECT version(), inet_server_addr()::text"
        if conn.kind == "postgresql"
        else "SELECT version(), @@hostname"
    )
    try:
        row = conn.execute(sql).fetchone()
    except Exception:
        return {"version": None, "server_addr": None}
    if not row:
        return {"version": None, "server_addr": None}
    version = str(row[0] or "").strip()
    # 只留前两段（产品名 + 版本号），后面的编译信息对读者是噪声
    short = " ".join(version.split()[:2]) if version else None
    addr = row[1]
    return {
        "version": short,
        "server_addr": None if addr is None else str(addr),
    }


def probe(cfg: dict, domain: str = "") -> dict:
    """测试连接 + 只读验证 + 表数，返回给前端做「连通成功」提示

    除连通性外，额外返回三项自证信息，供界面直接展示：
    - `server`: 对端版本与地址（导入的快照不可能有）
    - `local_artifact`: 本地 SQLite 落地文件（直连域恒为不存在）
    - `readonly_probe`: 写入自检的真实报错（由服务端拒绝，不是客户端拦截）
    """
    conn = None
    try:
        conn = RemoteConnection(cfg)
        conn.set_timeout(5)
        tables = _list_tables(conn)
        server = _server_fingerprint(conn)

        # 只读自证：尝试一次写入，必须失败。把失败原因原样带回去——
        # 「服务端拒绝」与「客户端拦关键字」是两件事，前者才是硬约束。
        writable = False
        readonly_probe = ""
        try:
            conn.execute("CREATE TEMP TABLE __probe_rw (x INT)")
            conn.rollback()
            writable = True
        except Exception as e:
            readonly_probe = f"{type(e).__name__}: {str(e).strip()[:160]}"
            try:
                conn.rollback()  # PG 报错后事务进 aborted，不 rollback 后续查询全废
            except Exception:
                pass
        return {
            "ok": True,
            "kind": conn.kind,
            "tables": tables[:50],
            "table_count": len(tables),
            "readonly": not writable,
            "readonly_probe": readonly_probe,
            "server": server,
            "local_artifact": _local_artifact(domain),
            "error": None,
        }
    except Exception as e:
        return {"ok": False, "tables": [], "table_count": 0,
                "readonly": None, "server": {}, "local_artifact": _local_artifact(domain),
                "error": f"{type(e).__name__}: {e}"}
    finally:
        if conn is not None:
            conn.close()


def check_sql(sql: str) -> str | None:
    """直连前的最后一道：只允许单条 SELECT/WITH"""
    s = (sql or "").strip()
    if not s:
        return "SQL 为空"
    if ";" in s.rstrip(";"):
        return "直连模式只允许单条语句"
    if not re.match(r"(?is)^\s*(select|with)\b", s):
        return "直连模式只允许 SELECT / WITH 查询"
    if re.search(r"(?i)\b(insert|update|delete|drop|alter|create|truncate|grant|attach)\b", s):
        return "直连模式禁止写操作"
    return None
