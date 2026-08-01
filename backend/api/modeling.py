"""
数据建模接口 — POST /api/model
"""
from pathlib import Path
import sys
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.modeling import analyze

router = APIRouter()


class ModelRequest(BaseModel):
    question: str
    domain: str = "finance"


class ModelResponse(BaseModel):
    summary: str = ""
    modeling: dict = {}
    sql: str = ""
    columns: list[str] = []
    rows: list[list] = []
    error: Optional[str] = None


@router.post("/model", response_model=ModelResponse)
async def model(req: ModelRequest):
    """自动数据建模（异常检测 + 趋势预测）"""
    if not req.question.strip():
        return ModelResponse(error="问题不能为空")

    result = await analyze(req.question, domain=req.domain)
    return ModelResponse(
        summary=result.get("summary", ""),
        modeling=result.get("modeling", {}),
        sql=result.get("sql", ""),
        columns=result.get("columns", []),
        rows=result.get("rows", []),
        error=result.get("error"),
    )
