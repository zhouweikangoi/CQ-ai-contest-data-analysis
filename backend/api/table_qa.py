"""
非结构化数据问答接口 — POST /api/table-qa + GET /api/table-qa/tasks
+ GET /api/table-qa/groups  — 题目分组摘要（三层 UI 第二层）
+ GET /api/table-qa/preview — 单题预览（含表格前 5 行）
"""

from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional

from core.table_qa import (
    answer_question, load_task_questions, get_table_text,
    parse_table, TASK_FILES,
)
from core import rag
from core import demo_replay

router = APIRouter()

TASK_LABELS = {
    "table_query": "表格内容理解",
    "multi_step": "多步检索分析",
    "domain_ops": "表格领域运算",
}

TASK_DESCRIPTIONS = {
    "table_query": "根据表格内容直接推理答案，适合小型表格",
    "multi_step": "大数据集多步分析，自动转 SQL 路线",
    "domain_ops": "表格算术计算，涉及跨列运算和反事实推理",
}

TASK_DIFFICULTY = {
    "table_query": "基础",
    "multi_step": "进阶",
    "domain_ops": "中等",
}


def _json_safe(v):
    """把 pandas / numpy 的单元格值转成 JSON 可序列化的原生类型。

    表格里空单元格会被 pandas 读成 NaN/NaT，numpy 标量（int64/float64）
    也不是 JSON 原生类型。NaN 尤其致命：它不是合法 JSON，Starlette 序列化
    时直接抛 ValueError，接口 500。
    """
    if v is None:
        return None
    # NaN / NaT：自己不等于自己（NaT 走 pandas 的 isna 分支）
    try:
        if v != v:
            return None
    except Exception:
        pass
    try:
        import numpy as np
        import pandas as pd
        if pd.isna(v):
            return None
        if isinstance(v, np.integer):
            return int(v)
        if isinstance(v, np.floating):
            return float(v)
        if isinstance(v, np.bool_):
            return bool(v)
        if isinstance(v, pd.Timestamp):
            midnight = v.hour == 0 and v.minute == 0 and v.second == 0
            return v.strftime("%Y-%m-%d") if midnight else v.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass
    return v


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

    # ── 演示回放（DEMO_MODE）：命中录制直接返回，不联网、不依赖题库加载 ──
    # 必须放在题目定位之前：回放只看题号，题库缺失/损坏也不该影响现场演示
    if demo_replay.enabled():
        hit = demo_replay.lookup_key(
            demo_replay.key_table_qa(req.task, req.question_id or "", req.question))
        if hit:
            data = dict(hit.get("table_qa") or {})
            return TableQaResponse(**{k: v for k, v in data.items()
                                      if k in TableQaResponse.model_fields})
        if demo_replay.replay_only():
            return TableQaResponse(
                error="【演示模式】该表格题未收录在演示清单中，已阻止联网调用。")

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
    """列出非结构化任务类型和题目数（含描述和难度，供三层 UI 第一层使用）"""
    result = []
    for task, (_, task_file) in TASK_FILES.items():
        try:
            questions = load_task_questions(task)
            result.append({
                "task": task,
                "label": TASK_LABELS.get(task, task),
                "description": TASK_DESCRIPTIONS.get(task, ""),
                "difficulty": TASK_DIFFICULTY.get(task, ""),
                "count": len(questions),
            })
        except Exception as e:
            result.append({
                "task": task,
                "label": TASK_LABELS.get(task, task),
                "description": TASK_DESCRIPTIONS.get(task, ""),
                "difficulty": TASK_DIFFICULTY.get(task, ""),
                "count": 0,
                "error": str(e),
            })
    return result


@router.get("/table-qa/questions")
async def list_questions(task: str, limit: int = 10):
    """获取指定任务的部分题目（供前端展示）"""
    if task not in TASK_FILES:
        return {"error": f"不支持的任务类型: {task}"}
    questions = load_task_questions(task)
    return questions[:limit]


@router.get("/table-qa/groups")
async def task_groups(task: str):
    """
    题目分组摘要（三层 UI 第二层）

    返回按表格来源分组的题目列表，每组含摘要信息和示例题目
    """
    if task not in TASK_FILES:
        return {"error": f"不支持的任务类型: {task}"}

    questions = load_task_questions(task)
    if not questions:
        return {"task": task, "label": TASK_LABELS.get(task, task), "groups": []}

    # 简单分组策略：按题目 ID 前缀或序号分段
    # 每 10 题一组，组名用序号范围标注
    group_size = 10
    groups = []
    for i in range(0, len(questions), group_size):
        batch = questions[i:i + group_size]
        group_id = f"g{i // group_size}"
        # 取前 2 题作为示例预览
        previews = [
            {"id": str(q.get("id", "")), "question": str(q.get("question", ""))[:80]}
            for q in batch[:2]
        ]
        groups.append({
            "group_id": group_id,
            "label": f"第 {i + 1}-{min(i + group_size, len(questions))} 题",
            "count": len(batch),
            "previews": previews,
            "question_ids": [str(q.get("id", "")) for q in batch],
        })

    return {
        "task": task,
        "label": TASK_LABELS.get(task, task),
        "total": len(questions),
        "groups": groups,
    }


@router.get("/table-qa/preview")
async def question_preview(task: str, id: str):
    """
    单题预览（三层 UI 第三层）

    返回完整题目 + 表格前 5 行摘要
    """
    if task not in TASK_FILES:
        return {"error": f"不支持的任务类型: {task}"}

    questions = load_task_questions(task)
    match = next((q for q in questions if str(q.get("id", "")) == id), None)
    if not match:
        return {"error": f"未找到题目: {id}"}

    table_text = get_table_text(task, id)
    table_preview = []
    table_total_rows = 0

    if table_text:
        try:
            df = parse_table(table_text)
            table_total_rows = len(df)
            # 只取前 5 行作为预览
            preview_df = df.head(5)
            table_preview = {
                "columns": [_json_safe(v) for v in preview_df.columns],
                # 表格里空格子会被 pandas 读成 NaN，NaN 不是合法 JSON：
                # 直接交给 Starlette 会抛 ValueError: Out of range float values
                # are not JSON compliant，整个预览接口 500，前端只能显示
                # 「加载题目预览失败」。有空格子的题就是这样被打挂的。
                "rows": [[_json_safe(v) for v in row] for row in preview_df.values],
                "total_rows": table_total_rows,
            }
        except Exception:
            # 解析失败时返回原始文本的前 500 字符
            table_preview = {
                "columns": [],
                "rows": [],
                "total_rows": 0,
                "raw_preview": table_text[:500],
            }

    return {
        "id": id,
        "task": task,
        "question": match.get("question", ""),
        "table_preview": table_preview,
    }


@router.get("/table-qa/search")
async def search_question(q: str, top_k: int = 5):
    """
    RAG 语义搜索相似题目

    优先使用向量检索，降级到 bigram 匹配
    """
    if not q.strip():
        return []

    # 优先 RAG 向量检索
    if rag.is_available():
        results = await rag.search_similar_question(q.strip(), top_k=top_k)
        if results:
            return results

    # 降级到 bigram 匹配
    from core.table_qa import match_question
    match = match_question(q.strip())
    if match:
        return [match]
    return []
