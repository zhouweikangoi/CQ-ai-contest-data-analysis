"""
决策报告接口 — POST /api/report
"""
from pathlib import Path
import sys
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.report import generate_report

router = APIRouter()


class ReportRequest(BaseModel):
    question: str
    domain: str = "finance"


class ReportResponse(BaseModel):
    report: str = ""
    sub_queries: list[str] = []
    sql: str = ""
    columns: list[str] = []
    rows: list[list] = []
    error: Optional[str] = None


@router.post("/report", response_model=ReportResponse)
async def report(req: ReportRequest):
    """生成决策分析报告（Agent 化：多子查询编排）"""
    if not req.question.strip():
        return ReportResponse(error="问题不能为空")

    result = await generate_report(req.question, domain=req.domain)
    return ReportResponse(
        report=result.get("report", ""),
        sub_queries=result.get("sub_queries", []),
        sql=result.get("sql", ""),
        columns=result.get("columns", []),
        rows=result.get("rows", []),
        error=result.get("error"),
    )
