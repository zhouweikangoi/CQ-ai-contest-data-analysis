"""
用户认证接口 — POST /api/auth/register、/login、/logout + GET /api/auth/me
"""
from pathlib import Path
import sys
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import auth as auth_core

router = APIRouter(prefix="/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    username: str
    password: str


class LoginRequest(BaseModel):
    username: str
    password: str


class AuthResponse(BaseModel):
    token: str = ""
    user: Optional[dict] = None
    error: Optional[str] = None


@router.post("/register", response_model=AuthResponse)
async def register(req: RegisterRequest):
    """注册新用户"""
    username = req.username.strip()
    if not username or not req.password:
        return AuthResponse(error="用户名和密码不能为空")
    if len(req.password) < 4:
        return AuthResponse(error="密码至少 4 位")

    user = auth_core.register_user(username, req.password)
    if not user:
        return AuthResponse(error="用户名已存在")

    token = auth_core.create_token(user["id"])
    return AuthResponse(token=token, user=user)


@router.post("/login", response_model=AuthResponse)
async def login(req: LoginRequest):
    """登录"""
    user = auth_core.login_user(req.username.strip(), req.password)
    if not user:
        return AuthResponse(error="用户名或密码错误")

    token = auth_core.create_token(user["id"])
    return AuthResponse(token=token, user=user)


class LogoutRequest(BaseModel):
    token: str = ""


@router.post("/logout", response_model=AuthResponse)
async def logout(req: LogoutRequest):
    """登出（token 失效）"""
    if req.token:
        auth_core.revoke_token(req.token)
    return AuthResponse()


@router.get("/me", response_model=AuthResponse)
async def me(token: str = ""):
    """获取当前用户信息"""
    user = auth_core.get_user_by_token(token)
    if not user:
        return AuthResponse(error="token 无效或已过期")
    return AuthResponse(user=user)
