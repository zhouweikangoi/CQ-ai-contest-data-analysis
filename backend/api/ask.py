"""
智能路由接口 — POST /api/ask
统一入口：自动识别意图并路由到 查询/报告/建模
"""
from pathlib import Path
import sys
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.router import classify_intent
from core.text2sql import generate_sql, fix_sql
from core.safety import validate_sql
from core.db import execute_query
from core.chart_infer import infer_chart_type
from core.report import generate_report
from core.modeling import analyze
from core.table_qa import answer_question, match_question
from core.session import add_turn, get_history
from core.errors import friendly_error

router = APIRouter()


class AskRequest(BaseModel):
    question: str
    domain: str = "finance"
    session_id: Optional[str] = None  # 多轮对话上下文


class AskResponse(BaseModel):
    intent: str = "chat"  # chat / report / model / table_qa
    report: str = ""      # 报告文本（intent=report）
    summary: str = ""     # 建模解读（intent=model）
    modeling: dict = {}   # 建模指标
    answer: str = ""      # 表格题答案（intent=table_qa）
    matched_question: str = ""  # 匹配到的题库原题
    sql: str = ""
    columns: list[str] = []
    rows: list[list] = []
    chart: Optional[dict] = None
    error: Optional[str] = None


@router.post("/ask", response_model=AskResponse)
async def ask(req: AskRequest):
    """智能路由：自动分类并执行对应分析"""
    if not req.question.strip():
        return AskResponse(error="问题不能为空")

    # 多轮对话上下文
    conv_history = get_history(req.session_id) if req.session_id else []

    intent = classify_intent(req.question)

    # ── 表格题意图：从题库匹配并作答 ──
    if intent == "table_qa":
        matched = match_question(req.question)
        if not matched:
            return AskResponse(
                intent="table_qa",
                error="未在题库中找到匹配的表格题目，请到「表格题库」中选择具体题目作答",
            )
        result = await answer_question(matched["task"], matched["id"], matched["question"])
        return AskResponse(
            intent="table_qa",
            answer=result.get("answer", ""),
            matched_question=matched["question"],
            error=result.get("error"),
        )

    # ── 建模意图 ──
    if intent == "model":
        result = await analyze(req.question, domain=req.domain)
        return AskResponse(
            intent="model",
            summary=result.get("summary", ""),
            modeling=result.get("modeling", {}),
            sql=result.get("sql", ""),
            columns=result.get("columns", []),
            rows=result.get("rows", []),
            error=friendly_error(result.get("error")),
        )

    # ── 报告意图 ──
    if intent == "report":
        result = await generate_report(req.question, domain=req.domain)
        return AskResponse(
            intent="report",
            report=result.get("report", ""),
            sql=result.get("sql", ""),
            columns=result.get("columns", []),
            rows=result.get("rows", []),
            error=friendly_error(result.get("error")),
        )

    # ── 默认：SQL 查询 ──
    result = await generate_sql(req.question, domain=req.domain, history=conv_history)
    if result["error"] or not result["sql"]:
        return AskResponse(
            intent="chat",
            error=friendly_error(result.get("error") or "无法生成 SQL"),
        )

    sql = result["sql"]
    ok, err_msg = validate_sql(sql, domain=req.domain)
    fix_history: list[dict] = []
    fix_attempts = 0
    while not ok and fix_attempts < 2:
        fix_attempts += 1
        fix_result = await fix_sql(req.question, sql, err_msg, domain=req.domain,
                                   history=fix_history if fix_history else None,
                                   conv_history=conv_history if conv_history else None)
        if fix_result["error"] or not fix_result["sql"]:
            break
        fix_history.append({"sql": sql, "error": err_msg})
        sql = fix_result["sql"]
        ok, err_msg = validate_sql(sql, domain=req.domain)

    if not ok:
        return AskResponse(intent="chat", sql=sql,
                           error=friendly_error(f"SQL 安全校验未通过: {err_msg}"))

    try:
        query_result = execute_query(sql, domain=req.domain)
        chart = infer_chart_type(query_result["columns"], query_result["rows"])

        # 记录对话轮次（供追问使用）
        if req.session_id:
            add_turn(req.session_id, req.question, sql)

        return AskResponse(
            intent="chat",
            sql=sql,
            columns=query_result["columns"],
            rows=query_result["rows"],
            chart=chart,
        )
    except Exception as e:
        return AskResponse(intent="chat", sql=sql,
                           error=friendly_error(f"查询执行失败: {str(e)}"))
