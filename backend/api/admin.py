"""
管理后台接口 — GET /api/admin/conversations, /api/admin/users, /api/admin/messages
"""
from fastapi import APIRouter
from core import auth as auth_core

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/conversations")
async def list_conversations(limit: int = 100, offset: int = 0, search: str = ""):
    """所有会话列表（管理员）"""
    return auth_core.admin_list_conversations(limit, offset, search)


@router.get("/users")
async def list_users(limit: int = 100):
    """所有用户列表（管理员）"""
    return auth_core.admin_list_users(limit)


@router.get("/messages/{conversation_id}")
async def get_messages(conversation_id: int):
    """获取会话消息（管理员，不校验归属）"""
    messages = auth_core.admin_get_messages(conversation_id)
    return {"messages": messages}


@router.get("/stats")
async def stats():
    """系统统计概览"""
    users = auth_core.admin_list_users(limit=10000)
    convs = auth_core.admin_list_conversations(limit=10000)
    return {
        "total_users": len(users),
        "total_conversations": len(convs),
        "total_messages": sum(c.get("message_count", 0) for c in convs),
    }
