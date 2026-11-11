"""管理接口访问控制。

管理后台会读到**全部用户**的会话与消息（不校验归属），属于特权接口。
本系统是单机/内网部署的演示产品，没有做多角色权限体系，所以采用"双控"：

1. **本机回环**（127.0.0.1 / ::1）：直接放行。桌面版与本地演示走这条，
   零配置、答辩现场不会卡在登录上。
2. **非回环**：必须带 `X-Admin-Token` 且与 `Config.ADMIN_TOKEN` 完全一致
   （常量时间比较）。未配置 ADMIN_TOKEN 时**一律拒绝**——宁可管理面板
   用不了，也不能让局域网里任何人拿到全站会话记录。

为什么不是"登录 + is_admin"：当前 users 表没有角色字段，为一个演示产品
引入角色迁移 + 管理端登录页，收益远小于风险（现场多点一次就可能翻车）。
令牌方案可随时用 .env 一行开/关，答辩后想升级成 RBAC 也不冲突。
"""
import hmac
import os

from fastapi import HTTPException, Request

from config import Config

_LOOPBACK = {"127.0.0.1", "::1", "localhost", "testclient"}


def _client_host(request: Request) -> str:
    """取客户端 IP。

    不信任 X-Forwarded-For：本服务默认直接对外暴露，没有可信反代在
    前面，该头可被任意伪造——用它判断"是否本机"等于没判断。
    """
    return (request.client.host if request.client else "") or ""


def is_loopback(request: Request) -> bool:
    return _client_host(request).lower() in _LOOPBACK


def _expected_token() -> str:
    # 优先读环境（便于不改 .env 临时开启），否则读 Config
    return (os.getenv("ADMIN_TOKEN") or getattr(Config, "ADMIN_TOKEN", "") or "").strip()


async def require_admin(request: Request) -> None:
    """FastAPI 依赖：不满足条件直接 403。"""
    if is_loopback(request):
        return

    expected = _expected_token()
    if not expected:
        raise HTTPException(
            status_code=403,
            detail="管理接口仅限本机访问；如需远程访问，请在 .env 设置 ADMIN_TOKEN "
                   "并通过请求头 X-Admin-Token 传入",
        )

    provided = request.headers.get("X-Admin-Token", "")
    # 常量时间比较，避免逐字符试探
    if not provided or not hmac.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="管理员令牌无效")
