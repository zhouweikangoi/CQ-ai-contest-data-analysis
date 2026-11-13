"""
API 性能监控：请求耗时统计 + 慢查询日志 + SQLite 持久化

- 内存：最近 200 条记录（快速统计） + 慢请求列表
- 持久化：metrics.db（WAL）保留最近 7 天请求明细，重启不丢失
- 聚合：/api/metrics 返回最近 60 分钟按分钟聚合的趋势（供前端图表）

并发取舍
--------
早期实现「每请求新建连接 + 重跑建表建索引 + 每次 INSERT 都附带一条 DELETE 清理」，
单机 50 并发下光监控就把 /api/health 拖到 P50 836ms（QPS 59）。实测后改为：
1. **连接复用**（线程本地，配合 AsyncIO 的线程池）；DDL 只在建连时执行一次
2. **清理降频**：7 天前的明细按 10 分钟一次清理，而不是每条请求都清
3. **落库移出事件循环**（见 main.MetricsMiddleware 的 to_thread）

改完 50 并发 /api/health 到 QPS 124、P50 330ms——监控开销不该成为业务上限。
"""
import logging
import sqlite3
import threading
import time
from collections import defaultdict, deque
from threading import Lock

logger = logging.getLogger("metrics")

MAX_RECORDS = 200
SLOW_THRESHOLD_SECONDS = 5.0
RETENTION_DAYS = 7
CLEANUP_INTERVAL_SECONDS = 600  # 过期明细清理间隔（原先每条请求都清一次）

_lock = Lock()
_records: deque = deque(maxlen=MAX_RECORDS)  # {"method","path","duration","status","ts"}
_slow: deque = deque(maxlen=20)              # 慢请求（> SLOW_THRESHOLD_SECONDS）
_endpoint_counts: dict[str, dict] = {}       # {path: {"count","total_seconds","slow"}}

_local = threading.local()      # 线程本地连接（连接不可跨线程复用）
_cleanup_lock = Lock()
_last_cleanup = 0.0


def _db_path() -> str:
    from config import Config
    return Config.METRICS_DB_PATH


def _get_conn() -> sqlite3.Connection:
    """取当前线程的复用连接；首次调用时建表建索引（DDL 只跑一次）

    路径变化时自动重建（测试会 monkeypatch METRICS_DB_PATH；生产也可切库）。
    """
    path = _db_path()
    conn = getattr(_local, "conn", None)
    if conn is not None:
        if getattr(_local, "path", None) == path:
            return conn
        try:
            conn.close()
        except Exception:
            pass
    conn = sqlite3.connect(path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")  # WAL 下足够安全，省掉每次 fsync
    conn.execute(
        """CREATE TABLE IF NOT EXISTS request_logs (
               ts TEXT NOT NULL,
               method TEXT NOT NULL,
               path TEXT NOT NULL,
               duration_ms REAL NOT NULL,
               status INTEGER NOT NULL
           )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_ts ON request_logs(ts)")
    conn.commit()
    _local.conn = conn
    _local.path = path
    return conn


def _maybe_cleanup(conn: sqlite3.Connection) -> None:
    """7 天前明细的清理：降频到 10 分钟一次（每条请求都清会白白多一次全表条件扫描）"""
    global _last_cleanup
    now = time.time()
    if now - _last_cleanup < CLEANUP_INTERVAL_SECONDS:
        return
    with _cleanup_lock:
        if time.time() - _last_cleanup < CLEANUP_INTERVAL_SECONDS:
            return
        conn.execute(
            "DELETE FROM request_logs WHERE ts < datetime('now', 'localtime', ?)",
            (f"-{RETENTION_DAYS} days",),
        )
        conn.commit()
        _last_cleanup = time.time()


def record_request(method: str, path: str, duration: float, status: int) -> None:
    """记录一次请求（内存 + 立即落库）

    同步写库只用于**低频调用方**（测试、脚本、后台任务）。请求主链路请用
    ``enqueue_request``——它的落库是批量异步的，原因见该函数说明。
    """
    ts = _record_memory(method, path, duration, status)
    try:
        conn = _get_conn()
        conn.execute(
            "INSERT INTO request_logs (ts, method, path, duration_ms, status) VALUES (?, ?, ?, ?, ?)",
            (ts, method, path, duration * 1000, status),
        )
        conn.commit()
        _maybe_cleanup(conn)
    except Exception as e:  # 监控失败不影响业务
        logger.warning("metrics 落库失败: %s", e)


# ── 批量异步落库（多 worker 的关键） ──────────────────────────
# 为什么必须批量：每个请求一条 INSERT + commit，写的是**同一个** metrics.db 文件。
# SQLite 在 WAL 下仍然只允许一个写者，于是这个库成了跨进程的单点：
# 实测 2 个 worker 只比 1 个快 1.08 倍（424 → 457 QPS），加进程等于白加。
# 改成「请求路径只进内存队列，后台每 250ms/200 条批量写一次」后，
# 写事务数降两个数量级，请求路径上不再有任何磁盘 IO。
_FLUSH_INTERVAL_SECONDS = 0.25
_FLUSH_BATCH = 200
_PENDING: list[tuple] = []
_PENDING_LOCK = Lock()
_flusher_started = False
_FLUSH_DROPPED = 0       # 队列积压时的丢弃计数（宁可丢监控，不可拖慢业务）
_MAX_PENDING = 20000


def _record_memory(method: str, path: str, duration: float, status: int) -> str:
    """更新进程内统计（快，无 IO），返回时间戳"""
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        rec = {
            "method": method,
            "path": path,
            "duration": round(duration, 3),
            "status": status,
            "ts": ts,
        }
        _records.append(rec)
        ep = _endpoint_counts.setdefault(path, {"count": 0, "total_seconds": 0.0, "slow": 0})
        ep["count"] += 1
        ep["total_seconds"] += duration
        if duration > SLOW_THRESHOLD_SECONDS:
            ep["slow"] += 1
            _slow.append(rec)
            logger.warning("慢请求: %s %s 耗时 %.2fs 状态 %s", method, path, duration, status)
    return ts


def flush_pending() -> int:
    """把队列里的记录批量写库；返回本次写入条数（可安全重复调用）"""
    global _FLUSH_DROPPED
    with _PENDING_LOCK:
        if not _PENDING:
            return 0
        batch = _PENDING[:]
        _PENDING.clear()
    try:
        conn = _get_conn()
        conn.executemany(
            "INSERT INTO request_logs (ts, method, path, duration_ms, status) VALUES (?, ?, ?, ?, ?)",
            batch,
        )
        conn.commit()
        _maybe_cleanup(conn)
        return len(batch)
    except Exception as e:
        logger.warning("metrics 批量落库失败（丢弃 %d 条）: %s", len(batch), e)
        _FLUSH_DROPPED += len(batch)
        return 0


def _flusher_loop() -> None:
    while True:
        time.sleep(_FLUSH_INTERVAL_SECONDS)
        try:
            flush_pending()
        except Exception:
            pass


def _ensure_flusher() -> None:
    global _flusher_started
    if _flusher_started:
        return
    with _PENDING_LOCK:
        if _flusher_started:
            return
        t = threading.Thread(target=_flusher_loop, name="metrics-flusher", daemon=True)
        t.start()
        _flusher_started = True


def enqueue_request(method: str, path: str, duration: float, status: int) -> None:
    """请求主链路专用：只进内存队列，后台线程批量落库

    队列积压到上限时**丢弃最旧的**而不是阻塞——监控数据的价值远低于
    业务响应，绝不能让监控把请求拖住（这正是我们压测时踩过的坑）。
    """
    global _FLUSH_DROPPED
    _ensure_flusher()
    ts = _record_memory(method, path, duration, status)
    with _PENDING_LOCK:
        _PENDING.append((ts, method, path, duration * 1000, status))
        over = len(_PENDING) - _MAX_PENDING
        if over > 0:
            del _PENDING[:over]
            _FLUSH_DROPPED += over


def _percentile(sorted_vals: list[float], p: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        return 0.0
    return sorted_vals[min(n - 1, int(n * p))]


SUMMARY_WINDOW_MINUTES = 60


def _summary_from_db(minutes: int = SUMMARY_WINDOW_MINUTES) -> dict | None:
    """从 metrics.db 聚合出概览（多 worker 下每个进程各写各的，只有库是全量）

    时间列 ts 是本地时间字符串，所以过滤参数必须带 ``localtime``——早先用
    ``datetime('now')``（UTC）做边界，在东八区等于把窗口放宽了 8 小时。
    聚合失败返回 None，由调用方退回进程内存统计。
    """
    try:
        conn = _get_conn()
        rows = conn.execute(
            """SELECT ts, method, path, duration_ms, status FROM request_logs
               WHERE ts >= datetime('now', 'localtime', ?)""",
            (f"-{minutes} minutes",),
        ).fetchall()
    except Exception as e:
        logger.warning("metrics 聚合失败（退回内存统计）: %s", e)
        return None

    if not rows:
        return {
            "total_requests": 0, "p50_ms": 0.0, "p95_ms": 0.0, "max_ms": 0.0,
            "slow_requests": [], "endpoints": [],
        }

    durations: list[float] = []
    endpoints: dict[str, dict] = {}
    slow: list[dict] = []
    for r in rows:
        d = float(r["duration_ms"]) / 1000.0
        durations.append(d)
        ep = endpoints.setdefault(r["path"], {"count": 0, "total_seconds": 0.0, "slow": 0})
        ep["count"] += 1
        ep["total_seconds"] += d
        if d > SLOW_THRESHOLD_SECONDS:
            ep["slow"] += 1
            slow.append({
                "method": r["method"], "path": r["path"],
                "duration": round(d, 3), "status": r["status"], "ts": r["ts"],
            })

    durations.sort()
    return {
        "total_requests": len(durations),
        "p50_ms": round(_percentile(durations, 0.5) * 1000, 1),
        "p95_ms": round(_percentile(durations, 0.95) * 1000, 1),
        "max_ms": round(durations[-1] * 1000, 1),
        "slow_requests": slow[-10:],
        "endpoints": [
            {
                "path": p,
                "count": v["count"],
                "avg_ms": round(v["total_seconds"] * 1000 / v["count"], 1),
                "slow": v["slow"],
            }
            for p, v in sorted(endpoints.items(), key=lambda kv: -kv[1]["count"])
        ],
    }


def _history_from_db(minutes: int = 60) -> list[dict]:
    """最近 N 分钟趋势：按分钟聚合请求数 + avg/p50/p95/max 耗时"""
    try:
        conn = _get_conn()
        rows = conn.execute(
            """SELECT ts, duration_ms FROM request_logs
               WHERE ts >= datetime('now', 'localtime', ?) ORDER BY ts ASC""",
            (f"-{minutes} minutes",),
        ).fetchall()
    except Exception as e:
        logger.warning("metrics 聚合失败: %s", e)
        return []

    # 按分钟分组（ts 前 16 位 "YYYY-MM-DD HH:MM"）
    groups: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        groups[r["ts"][:16]].append(r["duration_ms"])

    history = []
    for minute in sorted(groups):
        vals = sorted(groups[minute])
        history.append({
            "minute": minute[5:],  # "MM-DD HH:MM"
            "requests": len(vals),
            "avg_ms": round(sum(vals) / len(vals), 1),
            "p50_ms": round(_percentile(vals, 0.5), 1),
            "p95_ms": round(_percentile(vals, 0.95), 1),
            "max_ms": round(vals[-1], 1),
        })
    return history


def get_metrics() -> dict:
    """汇总监控数据（p50/p95 耗时、慢请求、端点统计、历史趋势）

    优先从库聚合：多 worker 时 ``_endpoint_counts`` 等内存统计只反映当前进程，
    /api/metrics 会看起来"少了一大半请求"。库聚合失败才退回内存统计。
    """
    # 先把队列里没落库的写掉，否则面板会漏掉最近 250ms 的请求
    flush_pending()
    summary = _summary_from_db()
    if summary is None:
        with _lock:
            durations = sorted(r["duration"] for r in _records)
            endpoints = [
                {
                    "path": p,
                    "count": v["count"],
                    "avg_ms": round(v["total_seconds"] * 1000 / v["count"], 1),
                    "slow": v["slow"],
                }
                for p, v in sorted(_endpoint_counts.items(), key=lambda kv: -kv[1]["count"])
            ]
            summary = {
                "total_requests": len(durations),
                "p50_ms": round(_percentile(durations, 0.5) * 1000, 1),
                "p95_ms": round(_percentile(durations, 0.95) * 1000, 1),
                "max_ms": round(durations[-1] * 1000, 1) if durations else 0,
                "slow_requests": list(_slow)[-10:],
                "endpoints": endpoints,
            }
    else:
        summary["source"] = "db"
    # 历史趋势从 SQLite 聚合（锁外）
    summary["history"] = _history_from_db()
    return summary
