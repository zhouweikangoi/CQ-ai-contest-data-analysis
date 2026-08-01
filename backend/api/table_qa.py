"""
非结构化数据问答接口 — POST /api/table-qa + GET /api/table-qa/tasks
"""
from pathlib import Path
import sys

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.table_qa import answer_question, load_task_questions, TASK_FILES

router = APIRouter()

TASK_LABELS = {
    "table_query": "表格内容理解",
    "multi_step": "多步检索分析",
    "domain_ops": "表格领域运算",
}


class TableQaRequest(BaseModel):
    task: str  # table_query / multi_step / domain_ops
    question_id: Optional[str] = None  # 可选：指定题目 ID
    question: str = ""  # 可选：直接提供问题文本


class TableQaResponse(BaseModel):
    answer: str = ""
    route: str = ""  # direct / sql
    sql: str = ""
    result_rows: int = 0
    question_id: str = ""
    question: str = ""
    error: Optional[str] = None


@router.post("/table-qa", response_model=TableQaResponse)
async def table_qa(req: TableQaRequest):
    """非结构化数据问答"""
    if req.task not in TASK_FILES:
        return TableQaResponse(error=f"不支持的任务类型: {req.task}")

    # 通过 question_id 定位题目
    if req.question_id:
        questions = load_task_questions(req.task)
        match = next((q for q in questions if str(q["id"]) == str(req.question_id)), None)
        if not match:
            return TableQaResponse(error=f"未找到题目: {req.question_id}")
        question = match["question"]
        qid = match["id"]
    else:
        if not req.question.strip():
            return TableQaResponse(error="请提供 question_id 或 question")
        question = req.question.strip()
        qid = ""

    result = await answer_question(req.task, str(qid) if qid else "", question)
    return TableQaResponse(
        answer=result.get("answer", ""),
        route=result.get("route", ""),
        sql=result.get("sql", ""),
        result_rows=result.get("result_rows", 0),
        question_id=str(qid),
        question=question,
        error=result.get("error"),
    )


@router.get("/table-qa/tasks")
async def list_tasks():
    """列出非结构化任务类型和题目数"""
    result = []
    for task, (_, task_file) in TASK_FILES.items():
        try:
            questions = load_task_questions(task)
            result.append({
                "task": task,
                "label": TASK_LABELS.get(task, task),
                "count": len(questions),
            })
        except Exception as e:
            result.append({"task": task, "label": TASK_LABELS.get(task, task), "count": 0, "error": str(e)})
    return result


@router.get("/table-qa/questions")
async def list_questions(task: str, limit: int = 10):
    """获取指定任务的部分题目（供前端展示）"""
    if task not in TASK_FILES:
        return {"error": f"不支持的任务类型: {task}"}
    questions = load_task_questions(task)
    return questions[:limit]
