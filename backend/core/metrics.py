"""
API 性能监控：请求耗时统计 + 慢查询日志

内存实现（重启清零）：保留最近 200 条请求、各端点计数、慢请求列表。
"""
import logging
import time
from collections import deque
from threading import Lock

logger = logging.getLogger("metrics")

MAX_RECORDS = 200
SLOW_THRESHOLD_SECONDS = 5.0

_lock = Lock()
_records: deque = deque(maxlen=MAX_RECORDS)  # {"method","path","duration","status","ts"}
_slow: deque = deque(maxlen=20)              # 慢请求（> SLOW_THRESHOLD_SECONDS）
_endpoint_counts: dict[str, dict] = {}       # {path: {"count","total_seconds","slow"}}


def record_request(method: str, path: str, duration: float, status: int) -> None:
    """记录一次请求（线程安全）"""
    with _lock:
        rec = {
            "method": method,
            "path": path,
            "duration": round(duration, 3),
            "status": status,
            "ts": time.strftime("%H:%M:%S"),
        }
        _records.append(rec)
        ep = _endpoint_counts.setdefault(path, {"count": 0, "total_seconds": 0.0, "slow": 0})
        ep["count"] += 1
        ep["total_seconds"] += duration
        if duration > SLOW_THRESHOLD_SECONDS:
            ep["slow"] += 1
            _slow.append(rec)
            logger.warning("慢请求: %s %s 耗时 %.2fs 状态 %s", method, path, duration, status)


def get_metrics() -> dict:
    """汇总监控数据（p50/p95 耗时、慢请求、各端点统计）"""
    with _lock:
        durations = sorted(r["duration"] for r in _records)
        n = len(durations)

        def percentile(p: float) -> float:
            if n == 0:
                return 0.0
            return durations[min(n - 1, int(n * p))]

        endpoints = [
            {
                "path": p,
                "count": v["count"],
                "avg_ms": round(v["total_seconds"] * 1000 / v["count"], 1),
                "slow": v["slow"],
            }
            for p, v in sorted(_endpoint_counts.items(), key=lambda kv: -kv[1]["count"])
        ]
        return {
            "total_requests": n,
            "p50_ms": round(percentile(0.5) * 1000, 1),
            "p95_ms": round(percentile(0.95) * 1000, 1),
            "max_ms": round(durations[-1] * 1000, 1) if n else 0,
            "slow_requests": list(_slow)[-10:],
            "endpoints": endpoints,
        }
