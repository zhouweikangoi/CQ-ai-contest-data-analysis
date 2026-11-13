"""跨进程共享的运行时状态（横向扩展 / 多 worker 支持）

为什么需要这个模块
------------------
单 worker 时下面这些东西放在进程内存里没问题；一旦 ``WORKERS>1``，
它们就变成「各自为政」。其中两处是**功能性错误**，不是性能差异：

1. **上传/导入进度**（``core.progress``）
   ``POST /api/upload`` 落在 worker A，``GET /api/upload/progress`` 落在 worker B
   → B 上查不到 tracker，前端永远停在 waiting，进度条不动。
2. **表结构缓存失效**（``core.db`` / ``core.sql_columns``）
   上传后只有处理该请求的那个 worker 清了缓存，其它 worker 继续用旧表结构
   → 生成的 SQL 引用已被删除的列，报"no such column"。

所以这里用 SQLite 做**同机跨进程**共享：

- ``progress``：进度快照。状态机每跳一次写一行，写入量与导入的表数量同级，
  不随数据行数增长。
- ``kv_epoch``：缓存版本号。上传/删表后 ``bump``，各 worker 在命中缓存前
  比对（默认 1 秒节流，避免每次读缓存都打一次库）。

为什么不用 Redis
----------------
本作品的交付形态是「一个 zip 解压即用」，加 Redis 就直接破坏了单机零依赖，
而 Redis 要解决的问题（跨机器共享）在这个形态下并不存在。SQLite + WAL 在同
一台机器上完全够用；真要跨机器时数据层本来也要换成 PostgreSQL，那时再谈
Redis/etcd 才有意义。

并发安全
--------
- 每个线程一条连接（SQLite 连接不可跨线程复用），``busy_timeout`` 5 秒，
  多进程同时写会短暂排队而不是直接抛 ``database is locked``。
- 所有写操作都是「整行覆盖」或「单值自增」，不需要跨语句事务。
- fork 场景（Linux ``--workers``）会继承父进程连接，用 pid 校验兜住。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time

_local = threading.local()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS progress (
    upload_id  TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv_epoch (
    key        TEXT PRIMARY KEY,
    version    INTEGER NOT NULL,
    updated_at REAL NOT NULL
);
"""


def _db_path() -> str:
    from config import Config
    return Config.RUNTIME_DB_PATH


def get_conn() -> sqlite3.Connection:
    """取当前线程的复用连接（首次调用时建表）"""
    path = _db_path()
    conn = getattr(_local, "conn", None)
    pid = os.getpid()
    if conn is not None:
        # 同线程复用；路径变化（测试 monkeypatch）或 fork 出新进程时重建
        if getattr(_local, "path", None) == path and getattr(_local, "pid", None) == pid:
            return conn
        try:
            conn.close()
        except Exception:
            pass

    import os.path as _osp
    parent = _osp.dirname(path)
    if parent and not _osp.isdir(parent):
        _osp.makedirs(parent, exist_ok=True)

    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")     # 多进程读写并发
    conn.execute("PRAGMA synchronous=NORMAL")   # WAL 下足够安全，省 fsync
    conn.execute("PRAGMA busy_timeout=5000")    # 写冲突时排队而非直接失败
    conn.executescript(_SCHEMA)
    conn.commit()
    _local.conn = conn
    _local.path = path
    _local.pid = pid
    return conn


def close_conn() -> None:
    """关闭当前线程连接（测试清理用）"""
    conn = getattr(_local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    _local.conn = None


# ── 缓存版本号 ──────────────────────────────────────────────

def get_epoch(key: str) -> int:
    """读某个 key 的版本号；不存在视为 0。

    读失败（库被锁、磁盘问题）时返回 0 而不是抛异常——调用方据此走"当作未变"，
    让缓存继续可用，最多退化成单 worker 的可见性，不会让问答链路整体失败。
    """
    try:
        row = get_conn().execute(
            "SELECT version FROM kv_epoch WHERE key = ?", (key,)).fetchone()
        return int(row["version"]) if row else 0
    except Exception:
        return 0


def bump_epoch(key: str) -> int:
    """自增并返回新版本号（上传/删表后调用）"""
    conn = get_conn()
    conn.execute(
        """INSERT INTO kv_epoch (key, version, updated_at) VALUES (?, 1, ?)
           ON CONFLICT(key) DO UPDATE SET version = version + 1, updated_at = excluded.updated_at""",
        (key, time.time()),
    )
    conn.commit()
    return get_epoch(key)


# ── 进度快照 ────────────────────────────────────────────────

def put_progress(upload_id: str, payload: dict) -> None:
    """覆盖写入一条进度快照（失败不影响导入流程本身）"""
    try:
        conn = get_conn()
        conn.execute(
            """INSERT INTO progress (upload_id, payload, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(upload_id) DO UPDATE
                 SET payload = excluded.payload, updated_at = excluded.updated_at""",
            (upload_id, json.dumps(payload, ensure_ascii=False), time.time()),
        )
        conn.commit()
    except Exception:
        pass


def get_progress(upload_id: str) -> dict | None:
    """读一条进度快照（跨进程可见）；没有则 None"""
    try:
        row = get_conn().execute(
            "SELECT payload FROM progress WHERE upload_id = ?", (upload_id,)).fetchone()
        return json.loads(row["payload"]) if row else None
    except Exception:
        return None


def delete_progress(upload_id: str) -> None:
    try:
        conn = get_conn()
        conn.execute("DELETE FROM progress WHERE upload_id = ?", (upload_id,))
        conn.commit()
    except Exception:
        pass


def cleanup_progress(max_age_seconds: float = 300.0) -> None:
    """清理过期快照（默认 5 分钟，和内存版 tracker 的清理口径一致）"""
    try:
        conn = get_conn()
        conn.execute("DELETE FROM progress WHERE updated_at < ?",
                     (time.time() - max_age_seconds,))
        conn.commit()
    except Exception:
        pass
