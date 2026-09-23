"""
对话接口 — POST /api/chat
接收自然语言问题 → Text2SQL → 安全校验 → 执行查询 → 返回结果
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

from config import Config
from core.text2sql import generate_sql, fix_sql
from core.safety import validate_sql
from core.db import execute_query
from core.sql_rewrite import rewrite_latest_per_group
from core.chart_infer import infer_chart_type
from core.session import add_turn, get_history
from core import auth as auth_core

router = APIRouter()

# 校验失败后最多让 LLM 修正的次数
MAX_FIX_RETRIES = 2


class ChatRequest(BaseModel):
    question: str
    domain: str = "finance"  # 行业：finance / healthcare / telecom
    session_id: Optional[str] = None  # 预留：多轮对话
    token: Optional[str] = None  # 登录 token（持久化历史）
    conversation_id: Optional[int] = None  # 会话 ID（登录后）


class ChatResponse(BaseModel):
    sql: str
    columns: list[str]
    rows: list[list]
    chart: Optional[dict] = None  # 图表类型和配置
    error: Optional[str] = None
    conversation_id: Optional[int] = None  # 会话 ID（供前端关联历史）


@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """
    核心对话接口：问题 → SQL → 结果

    流程:
    1. Text2SQL 引擎生成 SQL
    2. 安全校验链验证 SQL
    3. 执行查询并返回结果
    """
    if not req.question.strip():
        raise HTTPException(status_code=400, detail="问题不能为空")
    # 数据域不存在（DB 缺失）→ 400 友好报错，避免后续 FileNotFoundError 变成 500
    from pathlib import Path as _P
    if not _P(Config.get_db_path(req.domain)).exists():
        raise HTTPException(
            status_code=400,
            detail=f"数据域「{req.domain}」不存在或尚未导入数据，请重新选择数据域")

    # 登录态：校验 token，确定用户和会话
    user = auth_core.get_user_by_token(req.token) if req.token else None
    conversation_id = req.conversation_id if user else None

    # 多轮对话：获取历史上下文
    conv_history = get_history(req.session_id) if req.session_id else []

    # Step 1: NL → SQL
    result = await generate_sql(req.question, domain=req.domain, history=conv_history)
    if result["error"] or not result["sql"]:
        # 失败也记录用户问题（供历史查看）
        if user and conversation_id:
            auth_core.save_message(conversation_id, "user", question=req.question)
            auth_core.save_message(conversation_id, "assistant", question=req.question,
                                   error=result.get("error") or "无法生成 SQL")
        return ChatResponse(
            sql="",
            columns=[],
            rows=[],
            error=result.get("error") or "无法生成 SQL",
            conversation_id=conversation_id,
        )

    sql = result["sql"]

    # Step 2: 安全校验 S1→S2→S3（失败时反馈给 LLM 修正，最多重试 MAX_FIX_RETRIES 次）
    ok, err_msg = validate_sql(sql, domain=req.domain)
    fix_history: list[dict] = []  # 修正历史：让 LLM 知道之前试过什么
    fix_attempts = 0
    while not ok and fix_attempts < MAX_FIX_RETRIES:
        fix_attempts += 1
        fix_result = await fix_sql(
            req.question, sql, err_msg,
            domain=req.domain,
            history=fix_history if fix_history else None,
            conv_history=conv_history if conv_history else None,
        )
        if fix_result["error"] or not fix_result["sql"]:
            break  # LLM 修正失败，跳出循环
        # 记录本次尝试到历史中
        fix_history.append({"sql": sql, "error": err_msg})
        sql = fix_result["sql"]
        ok, err_msg = validate_sql(sql, domain=req.domain)

    if not ok:
        if user and conversation_id:
            auth_core.save_message(conversation_id, "user", question=req.question)
            auth_core.save_message(conversation_id, "assistant", question=req.question,
                                   sql=sql, error=f"SQL 安全校验未通过: {err_msg}")
        return ChatResponse(
            sql=sql,
            columns=[],
            rows=[],
            error=f"SQL 安全校验未通过: {err_msg}",
            conversation_id=conversation_id,
        )

    # Step 3: 执行查询
    try:
        # 确定性等价改写："每组最新一条"的相关子查询 → 行值 IN 聚合（实测 150s → 0.16s）
        sql, _ = rewrite_latest_per_group(sql)
        # 最终执行用宽松预算：正确但慢的查询仍返回结果（快速失败改写见 /ask）
        query_result = execute_query(
            sql, domain=req.domain, timeout=Config.SQL_TIMEOUT_EXECUTE_SECONDS)
        chart = infer_chart_type(query_result["columns"], query_result["rows"], sql)

        # 记录对话轮次（供追问使用）
        if req.session_id:
            add_turn(req.session_id, req.question, sql)

        # 登录态：持久化消息（结果存前 50 行摘要）
        if user:
            # 首次提问时自动创建会话（若无）
            if conversation_id is None:
                title = req.question[:20]
                conversation_id = auth_core.create_conversation(user["id"], req.domain, title)
            else:
                auth_core.update_conversation(conversation_id, domain=req.domain)
            auth_core.save_message(
                conversation_id, "user", question=req.question,
            )
            auth_core.save_message(
                conversation_id, "assistant", question=req.question,
                sql=sql, columns=query_result["columns"],
                rows=query_result["rows"], row_count=len(query_result["rows"]),
                chart=chart,
            )

        return ChatResponse(
            sql=sql,
            columns=query_result["columns"],
            rows=query_result["rows"],
            chart=chart,
            error=None,
            conversation_id=conversation_id,
        )
    except Exception as e:
        return ChatResponse(
            sql=sql,
            columns=[],
            rows=[],
            error=f"查询执行失败: {str(e)}",
            conversation_id=conversation_id,
        )
