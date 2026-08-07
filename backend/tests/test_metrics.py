"""API 性能监控单元测试（SQLite 落库 + 聚合）"""
import sqlite3

import pytest

from config import Config
from core.metrics import get_metrics, record_request


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "METRICS_DB_PATH", str(tmp_path / "metrics.db"))
    # 清空模块级内存统计（避免跨测试累积）
    import core.metrics as m
    m._records.clear()
    m._slow.clear()
    m._endpoint_counts.clear()
    return tmp_path


def test_record_persists_to_sqlite(db):
    """请求记录落库 metrics.db"""
    record_request("POST", "/api/ask", 1.234, 200)
    record_request("GET", "/api/health", 0.005, 200)
    record_request("POST", "/api/ask", 6.5, 200)  # 慢请求 > 5s

    conn = sqlite3.connect(str(Config.METRICS_DB_PATH))
    rows = conn.execute("SELECT method, path, duration_ms, status FROM request_logs").fetchall()
    conn.close()
    assert len(rows) == 3
    assert rows[0][1] == "/api/ask"
    assert abs(rows[0][2] - 1234.0) < 1  # duration_ms 换算
    assert rows[2][2] == 6500.0


def test_metrics_summary(db):
    """汇总统计（p50/p95/端点计数/慢请求）"""
    for i in range(10):
        record_request("GET", "/api/health", 0.1 + i * 0.1, 200)
    record_request("POST", "/api/ask", 6.0, 200)

    m = get_metrics()
    assert m["total_requests"] == 11
    assert m["p50_ms"] > 0 and m["p95_ms"] >= m["p50_ms"]
    assert m["max_ms"] >= 6000
    assert len(m["slow_requests"]) == 1
    assert m["slow_requests"][0]["path"] == "/api/ask"
    ep = {e["path"]: e for e in m["endpoints"]}
    assert ep["/api/health"]["count"] == 10
    assert ep["/api/ask"]["slow"] == 1


def test_history_aggregation(db):
    """历史趋势：按分钟聚合（模拟同一分钟的多条请求）"""
    for _ in range(3):
        record_request("GET", "/api/health", 0.5, 200)
    m = get_metrics()
    assert isinstance(m["history"], list)
    # 最近 60 分钟内至少包含当前这一分钟
    assert any(h["requests"] == 3 for h in m["history"])
    h = [x for x in m["history"] if x["requests"] == 3][0]
    assert h["avg_ms"] == pytest.approx(500.0, abs=50)
    assert h["max_ms"] >= 500
