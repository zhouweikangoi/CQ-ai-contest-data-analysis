"""
会话历史接口 — GET/POST /api/conversations、GET/DELETE /api/conversations/{id}
"""
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from core import auth as auth_core

router = APIRouter(prefix="/conversations", tags=["conversations"])


class CreateConversationRequest(BaseModel):
    domain: str = "finance"
    title: str = "新会话"


class ConversationResponse(BaseModel):
    id: int = 0
    title: str = ""
    domain: str = ""
    created_at: str = ""
    updated_at: str = ""
    message_count: int = 0
    error: Optional[str] = None


class MessagesResponse(BaseModel):
    messages: list = []
    error: Optional[str] = None


def _require_user(token: str) -> dict | None:
    """校验 token，返回用户或 None"""
    return auth_core.get_user_by_token(token)


@router.get("", response_model=list[ConversationResponse])
async def list_conversations(token: str = "", limit: int = 50, offset: int = 0):
    """用户会话列表（按更新时间倒序，分页：limit/offset）"""
    user = _require_user(token)
    if not user:
        return []
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    convs = auth_core.list_conversations(user["id"], limit=limit, offset=offset)
    return [ConversationResponse(**{**c, "error": None}) for c in convs]


@router.post("", response_model=ConversationResponse)
async def create_conversation(req: CreateConversationRequest, token: str = ""):
    """新建会话"""
    user = _require_user(token)
    if not user:
        return ConversationResponse(error="登录已过期")
    conv_id = auth_core.create_conversation(user["id"], req.domain, req.title)
    convs = auth_core.list_conversations(user["id"])
    conv = next((c for c in convs if c["id"] == conv_id), None)
    if conv:
        return ConversationResponse(**{**conv, "error": None})
    return ConversationResponse(id=conv_id, error=None)


@router.get("/{conversation_id}", response_model=MessagesResponse)
async def get_messages(conversation_id: int, token: str = ""):
    """获取会话消息历史"""
    user = _require_user(token)
    if not user:
        return MessagesResponse(error="登录已过期")
    messages = auth_core.get_conversation_messages(conversation_id, user["id"])
    if messages is None:
        return MessagesResponse(error="会话不存在或无权访问")
    return MessagesResponse(messages=messages)


@router.delete("/{conversation_id}", response_model=MessagesResponse)
async def delete_conversation(conversation_id: int, token: str = ""):
    """删除会话"""
    user = _require_user(token)
    if not user:
        return MessagesResponse(error="登录已过期")
    ok = auth_core.delete_conversation(conversation_id, user["id"])
    if not ok:
        return MessagesResponse(error="会话不存在或无权访问")
    return MessagesResponse(messages=[])
