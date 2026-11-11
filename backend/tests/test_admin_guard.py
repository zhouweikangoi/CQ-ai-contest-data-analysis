"""管理接口访问控制（双控：本机回环放行 / 远程需令牌）

背景：/api/admin/* 会读到全部用户会话与消息（不校验归属），属于特权接口。
本机演示必须零配置可用，但同一个服务如果监听 0.0.0.0 被局域网访问到，
不能把所有人的会话记录直接暴露出去。
"""
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent.parent))

from api.admin import router as admin_router  # noqa: E402
from core.admin_guard import require_admin  # noqa: E402

app = FastAPI()
app.include_router(admin_router, prefix="/api")


def _client(host: str) -> TestClient:
    """构造指定客户端 IP 的 TestClient（TestClient 默认 client.host='testclient'）"""
    return TestClient(app, client=(host, 12345))


# ── 1. 本机回环：零配置放行 ──

@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "testclient"])
def test_loopback_allowed_without_token(host, monkeypatch):
    monkeypatch.setattr("config.Config.ADMIN_TOKEN", "")
    r = _client(host).get("/api/admin/stats")
    assert r.status_code == 200
    assert "total_users" in r.json()


# ── 2. 远程且未配令牌：一律拒绝 ──

def test_remote_denied_when_no_token_configured(monkeypatch):
    monkeypatch.setattr("config.Config.ADMIN_TOKEN", "")
    r = _client("192.168.1.20").get("/api/admin/stats")
    assert r.status_code == 403
    assert "本机" in r.json()["detail"]


# ── 3. 远程 + 令牌：比对通过才放行 ──

def test_remote_allowed_with_correct_token(monkeypatch):
    monkeypatch.setattr("config.Config.ADMIN_TOKEN", "s3cret-token")
    r = _client("192.168.1.20").get(
        "/api/admin/stats", headers={"X-Admin-Token": "s3cret-token"})
    assert r.status_code == 200


def test_remote_denied_with_wrong_token(monkeypatch):
    monkeypatch.setattr("config.Config.ADMIN_TOKEN", "s3cret-token")
    r = _client("192.168.1.20").get(
        "/api/admin/stats", headers={"X-Admin-Token": "guess"})
    assert r.status_code == 403
    assert "令牌" in r.json()["detail"]


def test_remote_denied_without_header(monkeypatch):
    monkeypatch.setattr("config.Config.ADMIN_TOKEN", "s3cret-token")
    r = _client("10.0.0.5").get("/api/admin/conversations")
    assert r.status_code == 403


# ── 4. 伪造 X-Forwarded-For 不能冒充本机 ──

def test_spoofed_forwarded_header_not_trusted(monkeypatch):
    monkeypatch.setattr("config.Config.ADMIN_TOKEN", "")
    r = _client("203.0.113.9").get(
        "/api/admin/stats", headers={"X-Forwarded-For": "127.0.0.1"})
    assert r.status_code == 403


# ── 5. 依赖挂在 router 级：新增端点自动受保护 ──

def test_guard_is_router_level_dependency(monkeypatch):
    """不逐个端点断言，而是确认依赖确实挂在路由上（防止以后漏加）"""
    monkeypatch.setattr("config.Config.ADMIN_TOKEN", "")
    for route in admin_router.routes:
        deps = [getattr(d, "dependency", None) or getattr(d, "call", None)
                for d in getattr(route, "dependencies", [])]
        assert require_admin in deps, f"{route.path} 未挂管理守卫"
