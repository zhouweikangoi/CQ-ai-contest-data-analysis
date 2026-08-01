"""
决策报告生成：问题 → 数据分析 → LLM 生成结构化决策报告
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core.llm import call_deepseek
from core.text2sql import generate_sql, fix_sql
from core.safety import validate_sql
from core.db import execute_query

# 报告生成 Prompt
REPORT_SYSTEM = """你是一位资深数据分析师。根据用户问题、查询 SQL 和查询结果，生成一份专业的决策分析报告。

报告必须包含以下部分（用 Markdown 格式）：
## 📌 核心结论
- 用 2-3 句话回答用户问题的核心发现

## 📊 数据分析
- 列出关键数据指标和发现（引用具体数字）
- 指出数据中的趋势、异常或值得注意的点

## 📈 数据支撑
- 用表格或列表展示关键数据（从查询结果中提取）

## 💡 建议与行动项
- 基于数据给出 2-4 条具体、可执行的建议

要求：
1. 所有结论必须有数据支撑，引用查询结果中的具体数字
2. 语言简洁专业，避免空话套话
3. 如果数据不足以下结论，明确说明
4. 使用中文输出"""


async def generate_report(question: str, domain: str = "finance", max_fix_retries: int = 2) -> dict:
    """
    生成决策报告

    Returns: {"report", "sql", "columns", "rows", "error"}
    """
    # Step 1: NL → SQL（带修正重试）
    result = await generate_sql(question, domain=domain)
    if result["error"] or not result["sql"]:
        return {"report": "", "sql": "", "columns": [], "rows": [],
                "error": result.get("error") or "无法生成 SQL"}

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
        return {"report": "", "sql": sql, "columns": [], "rows": [],
                "error": f"SQL 安全校验未通过: {err_msg}"}

    # Step 2: 执行查询
    try:
        query_result = execute_query(sql, domain=domain)
    except Exception as e:
        return {"report": "", "sql": sql, "columns": [], "rows": [],
                "error": f"查询执行失败: {str(e)}"}

    columns = query_result["columns"]
    rows = query_result["rows"]

    if not rows:
        return {"report": "", "sql": sql, "columns": columns, "rows": rows,
                "error": "查询结果为空，无法生成报告"}

    # Step 3: 构建数据摘要（最多展示 30 行）
    rows_text = "\n".join(
        " | ".join(str(v) for v in row) for row in rows[:30]
    )
    if len(rows) > 30:
        rows_text += f"\n... 共 {len(rows)} 行"

    # Step 4: LLM 生成报告
    messages = [
        {"role": "system", "content": REPORT_SYSTEM},
        {"role": "user", "content": f"""# 用户问题
{question}

# 执行的 SQL
{sql}

# 查询结果（列: {columns}）
{rows_text}

请生成决策分析报告。"""},
    ]

    try:
        report = await call_deepseek(messages, temperature=0.3, max_tokens=2048)
        return {"report": report.strip(), "sql": sql, "columns": columns,
                "rows": rows, "error": None}
    except Exception as e:
        return {"report": "", "sql": sql, "columns": columns, "rows": rows,
                "error": f"报告生成失败: {str(e)}"}
