"""
Agent 化决策报告生成：问题拆解 → 多子查询编排 → 综合报告

流程：
1. LLM 将报告请求拆解为 2-4 个独立分析子问题
2. 每个子问题走 Text2SQL 链路（生成 → 校验 → 修正 → 执行）
3. 汇总所有子查询结果 → LLM 生成多维度决策报告
"""
import asyncio
import json
import re

from config import Config
from core.llm import call_deepseek
from core.pii_mask import mask_rows
from core.summary import number_grounding, summary_numbers_grounded
from core.text2sql import generate_sql, fix_sql, build_table_context
from core.safety import validate_sql
from core.db import execute_query

# 报告拆解 Prompt
DECOMPOSE_SYSTEM = """你是一位数据分析架构师。将用户的报告请求拆解为 2-4 个具体的分析子问题。

要求：
1. 每个子问题必须是独立的 SQL 查询问题（如"统计客户类型分布"）
2. 子问题要覆盖报告的不同维度（如分布、趋势、对比、异常）
3. 子问题要具体，包含明确的筛选条件和统计口径
4. 只输出 JSON 数组，如 ["子问题1", "子问题2", "子问题3"]
5. 不要输出其他内容"""

# 报告生成 Prompt
REPORT_SYSTEM = """你是一位资深数据分析师。根据用户问题、多个分析子问题及其查询结果，生成一份专业的决策分析报告。

报告必须包含以下部分（用 Markdown 格式）：
## 📌 核心结论
- 用 2-3 句话回答用户问题的核心发现

## 📊 数据分析
- 按子问题分别展示分析结果（引用具体数字）
- 指出数据中的趋势、异常或值得注意的点

## 📈 数据支撑
- 用表格或列表展示关键数据（从各子查询结果中提取）

## 💡 建议与行动项
- 基于数据给出 2-4 条具体、可执行的建议

要求：
1. 所有结论必须有数据支撑，引用查询结果中的具体数字
2. 语言简洁专业，避免空话套话
3. 如果某个子问题数据不足，明确说明
4. 使用中文输出"""

# 子查询结果上限
MAX_RESULTS = 30


async def _execute_sub_query(question: str, domain: str, max_fix_retries: int = 2) -> dict:
    """执行单个子查询：生成 SQL → 校验 → 修正 → 执行"""
    result = await generate_sql(question, domain=domain)
    if result["error"] or not result["sql"]:
        return {"sql": "", "columns": [], "rows": [], "error": result.get("error") or "无法生成 SQL"}

    sql = result["sql"]
    ok, err_msg = validate_sql(sql, domain=domain)
    fix_history: list[dict] = []
    fix_attempts = 0
    while not ok and fix_attempts < max_fix_retries:
        fix_attempts += 1
        fix_result = await fix_sql(question, sql, err_msg, domain=domain,
                                   history=fix_history if fix_history else None)
        if fix_result["error"] or not fix_result["sql"]:
            break
        fix_history.append({"sql": sql, "error": err_msg})
        sql = fix_result["sql"]
        ok, err_msg = validate_sql(sql, domain=domain)

    if not ok:
        return {"sql": sql, "columns": [], "rows": [], "error": f"SQL 校验失败: {err_msg}"}

    try:
        # 子查询结果是报告的最终输入，用宽松预算（避免正确但慢的子查询被判失败）
        query_result = execute_query(
            sql, domain=domain, timeout=Config.SQL_TIMEOUT_EXECUTE_SECONDS)
        return {"sql": sql, "columns": query_result["columns"], "rows": query_result["rows"], "error": None}
    except Exception as e:
        return {"sql": sql, "columns": [], "rows": [], "error": f"查询失败: {str(e)}"}


async def _decompose(question: str, domain: str) -> list[str]:
    """LLM 拆解报告请求为子问题列表"""
    table_context = build_table_context(domain)
    messages = [
        {"role": "system", "content": DECOMPOSE_SYSTEM},
        {"role": "user", "content": f"""{table_context}

# 报告请求
{question}

请拆解为 2-4 个分析子问题，只输出 JSON 数组。"""},
    ]

    try:
        raw = await call_deepseek(messages, temperature=0.2, max_tokens=512)
        # 提取 JSON 数组
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        if not m:
            return []
        sub_questions = json.loads(m.group(0))
        if isinstance(sub_questions, list):
            return [str(s).strip() for s in sub_questions[:4] if str(s).strip()]
        return []
    except Exception:
        return []


def build_report_prompt(question: str, sub_results: list[dict]) -> str:
    """拼决策报告的提示词；子查询结果集在此脱敏（前 MAX_RESULTS 行整段出网）。"""
    sections = []
    for i, sr in enumerate(sub_results):
        header = f"### 子问题{i + 1}: {sr['question']}"
        if sr.get("error"):
            sections.append(f"{header}\n查询失败: {sr['error']}")
            continue
        if not sr.get("rows"):
            sections.append(f"{header}\n查询结果为空")
            continue
        safe_rows = mask_rows(sr["columns"], sr["rows"], limit=MAX_RESULTS)
        rows_text = "\n".join(
            " | ".join(str(v) for v in row) for row in safe_rows
        )
        if len(sr["rows"]) > MAX_RESULTS:
            rows_text += f"\n... 共 {len(sr['rows'])} 行"
        sections.append(f"{header}\n列: {sr['columns']}\n{rows_text}")

    return f"""# 用户问题
{question}

# 分析子问题及查询结果
{chr(10).join(sections)}

请综合以上多维分析结果，生成决策分析报告。"""


def _grounding(report: str, rows: list[list]) -> dict:
    """报告数字的溯源情况（只披露，不降级）。

    报告是主交付物，不能像对话摘要那样整段丢弃；但它同样是 LLM 写的，
    同样会派生或编造数字。这里复用摘要护栏的同一套判据，把可溯源比例
    随结果返回，让前端/调用方自行决定是否提示"部分数字为派生推算"。
    """
    supported, total = number_grounding(report, rows)
    if total == 0:
        return {"numbers": 0, "supported": 0, "ratio": 1.0, "ok": True}
    return {
        "numbers": total,
        "supported": supported,
        "ratio": round(supported / total, 3),
        "ok": summary_numbers_grounded(report, rows),
    }


async def generate_report(question: str, domain: str = "finance") -> dict:
    """
    Agent 化生成决策报告

    Returns: {"report", "sub_queries", "sql", "columns", "rows", "error"}
    """
    # Step 1: 拆解子问题
    sub_questions = await _decompose(question, domain)
    if not sub_questions:
        # 拆解失败，退化为单查询（原逻辑）
        return await _generate_single_report(question, domain)

    # Step 2: 并行执行子查询（asyncio.gather 提速 3-4x）
    tasks = [_execute_sub_query(sub_q, domain) for sub_q in sub_questions]
    raw_results = await asyncio.gather(*tasks)
    sub_results = [
        {"question": sub_q, **result}
        for sub_q, result in zip(sub_questions, raw_results)
    ]

    # Step 3: 汇总结果给 LLM 生成报告
    messages = [
        {"role": "system", "content": REPORT_SYSTEM},
        {"role": "user", "content": build_report_prompt(question, sub_results)},
    ]

    try:
        report = await call_deepseek(messages, temperature=0.3, max_tokens=2048)
        # 返回第一个成功子查询的 SQL 供展示
        first_ok = next((sr for sr in sub_results if not sr["error"]), None)
        # 数字溯源的底池是全部子查询结果，不只是用于展示的那一个
        all_rows = [row for sr in sub_results for row in (sr.get("rows") or [])]
        text = report.strip()
        return {
            "report": text,
            "sub_queries": sub_questions,
            "sql": first_ok["sql"] if first_ok else "",
            "columns": first_ok["columns"] if first_ok else [],
            "rows": first_ok["rows"] if first_ok else [],
            "grounding": _grounding(text, all_rows),
            "error": None,
        }
    except Exception as e:
        return {"report": "", "sub_queries": sub_questions, "sql": "", "columns": [], "rows": [],
                "grounding": _grounding("", []),
                "error": f"报告生成失败: {str(e)}"}


async def _generate_single_report(question: str, domain: str) -> dict:
    """退化方案：单查询报告（拆解失败时）"""
    result = await _execute_sub_query(question, domain)
    if result["error"] or not result["rows"]:
        return {"report": "", "sub_queries": [], "sql": result["sql"],
                "columns": result["columns"], "rows": result["rows"],
                "grounding": _grounding("", []),
                "error": result["error"] or "查询结果为空"}

    rows_text = "\n".join(
        " | ".join(str(v) for v in row) for row in result["rows"][:MAX_RESULTS]
    )
    messages = [
        {"role": "system", "content": REPORT_SYSTEM},
        {"role": "user", "content": f"""# 用户问题
{question}

# 查询结果（列: {result['columns']}）
{rows_text}

请生成决策分析报告。"""},
    ]

    try:
        report = await call_deepseek(messages, temperature=0.3, max_tokens=2048)
        text = report.strip()
        return {"report": text, "sub_queries": [], "sql": result["sql"],
                "columns": result["columns"], "rows": result["rows"],
                "grounding": _grounding(text, result["rows"]), "error": None}
    except Exception as e:
        return {"report": "", "sub_queries": [], "sql": result["sql"],
                "columns": result["columns"], "rows": result["rows"],
                "grounding": _grounding("", []),
                "error": f"报告生成失败: {str(e)}"}
