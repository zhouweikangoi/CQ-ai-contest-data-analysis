"""
对话接口 — POST /api/chat
接收自然语言问题 → Text2SQL → 安全校验 → 执行查询 → 返回结果
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.text2sql import generate_sql, fix_sql
from core.safety import validate_sql
from core.db import execute_query
from core.chart_infer import infer_chart_type
from core.session import add_turn, get_history

router = APIRouter()

# 校验失败后最多让 LLM 修正的次数
MAX_FIX_RETRIES = 2


class ChatRequest(BaseModel):
    question: str
    domain: str = "finance"  # 行业：finance / healthcare / telecom
    session_id: Optional[str] = None  # 预留：多轮对话


class ChatResponse(BaseModel):
    sql: str
    columns: list[str]
    rows: list[list]
    chart: Optional[dict] = None  # 图表类型和配置
    error: Optional[str] = None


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

    # 多轮对话：获取历史上下文
    conv_history = get_history(req.session_id) if req.session_id else []

    # Step 1: NL → SQL
    result = await generate_sql(req.question, domain=req.domain, history=conv_history)
    if result["error"] or not result["sql"]:
        return ChatResponse(
            sql="",
            columns=[],
            rows=[],
            error=result.get("error") or "无法生成 SQL",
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
        return ChatResponse(
            sql=sql,
            columns=[],
            rows=[],
            error=f"SQL 安全校验未通过: {err_msg}",
        )

    # Step 3: 执行查询
    try:
        query_result = execute_query(sql, domain=req.domain)
        chart = infer_chart_type(query_result["columns"], query_result["rows"])

        # 记录对话轮次（供追问使用）
        if req.session_id:
            add_turn(req.session_id, req.question, sql)

        return ChatResponse(
            sql=sql,
            columns=query_result["columns"],
            rows=query_result["rows"],
            chart=chart,
            error=None,
        )
    except Exception as e:
        return ChatResponse(
            sql=sql,
            columns=[],
            rows=[],
            error=f"查询执行失败: {str(e)}",
        )
