"""对话接口 — POST /api/chat（兼容层）

**这个端点不实现任何业务逻辑**，只把请求转给 /api/ask 并把统一信封映射成
旧字段。原因是它曾经是 /api/ask 的平行实现：同样的 Text2SQL 链路抄了两份，
但只在新链路上迭代（元问题确定性门控、演示回放、两档执行超时、慢 SQL 改写、
摘要与相对时间口径披露全在 /ask），于是两条路径对同一个问题会给出不同答案。
答辩时被问一句"你这儿还有个 /api/chat，行为和 /ask 一样吗"就是硬伤。

现在改为委托，行为完全一致；保留路径只为兼容旧调用方（早期 Electron 版本、
外部脚本）。新增能力请改 core/capabilities.py，不要在这里加分支。
"""
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.ask import AskRequest, ask as ask_core
from config import Config

router = APIRouter()


class ChatRequest(BaseModel):
    question: str
    domain: str = "finance"
    session_id: Optional[str] = None
    token: Optional[str] = None
    conversation_id: Optional[int] = None


class ChatResponse(BaseModel):
    sql: str = ""
    columns: list[str] = []
    rows: list[list] = []
    chart: Optional[dict] = None
    error: Optional[str] = None
    conversation_id: Optional[int] = None

    # ── 以下字段由 /ask 统一信封补充（向后兼容：旧客户端忽略即可）──
    intent: Optional[str] = None
    answer: Optional[str] = None      # meta / faq / table_qa 的文字回答
    summary: Optional[str] = None
    notice: Optional[str] = None
    matched_question: Optional[str] = None


@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """问题 → SQL → 结果（等价于 POST /api/ask）"""
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="问题不能为空")
    # 直连域没有本地库文件，存在性判断要放行（否则连得通的远程库被报「域不存在」）
    from core.remote import remote_config
    if remote_config(req.domain) is None and not Path(Config.get_db_path(req.domain)).exists():
        raise HTTPException(
            status_code=400,
            detail=f"数据域「{req.domain}」不存在或尚未导入数据，请重新选择数据域")

    r = await ask_core(AskRequest(
        question=req.question,
        domain=req.domain,
        session_id=req.session_id,
        token=req.token,
        conversation_id=req.conversation_id,
    ))

    return ChatResponse(
        sql=r.sql,
        columns=r.columns,
        rows=r.rows,
        chart=r.chart,
        error=r.error,
        conversation_id=r.conversation_id,
        intent=r.intent,
        answer=r.answer or None,
        summary=r.summary or None,
        notice=r.notice or None,
        matched_question=r.matched_question or None,
    )
