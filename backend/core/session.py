"""
会话管理：多轮对话历史存储（内存实现，带 TTL）
"""
import time
import uuid
from typing import Optional

# 会话存储 {session_id: {"history": [{"role", "content"}], "last_access": float}}
_sessions: dict[str, dict] = {}

# 会话 TTL（秒）：超过 1 小时未活跃自动清理
SESSION_TTL = 3600
# 最多保留的对话轮数（防止上下文过长）
MAX_TURNS = 3


def new_session_id() -> str:
    """创建新会话 ID"""
    return uuid.uuid4().hex[:16]


def get_history(session_id: str) -> list[dict]:
    """获取会话历史（LLM 消息格式，最多 MAX_TURNS 轮）"""
    _cleanup()
    session = _sessions.get(session_id)
    if not session:
        return []
    return session["history"][-MAX_TURNS * 2:]  # 每轮 2 条（user + assistant）


def add_turn(session_id: str, question: str, sql: str) -> None:
    """记录一轮对话（问题 + 生成的 SQL）"""
    now = time.time()
    session = _sessions.setdefault(session_id, {"history": [], "last_access": now})
    session["history"].append({"role": "user", "content": question})
    if sql:
        session["history"].append({
            "role": "assistant",
            "content": f"SQL: {sql}",
        })
    # 截断过长历史
    if len(session["history"]) > MAX_TURNS * 2:
        session["history"] = session["history"][-MAX_TURNS * 2:]
    session["last_access"] = now


def clear_session(session_id: str) -> None:
    """清空会话"""
    _sessions.pop(session_id, None)


def _cleanup() -> None:
    """清理过期会话"""
    now = time.time()
    expired = [sid for sid, s in _sessions.items() if now - s["last_access"] > SESSION_TTL]
    for sid in expired:
        _sessions.pop(sid, None)
