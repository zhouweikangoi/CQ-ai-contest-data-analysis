"""
智能路由接口 — POST /api/ask
统一入口：自动识别意图并路由到 查询/报告/建模/表格题

持久化：
- 登录用户（带 token）→ 对话落库到 conversations/messages 表，
  通过 conversation_id 关联，重启后端多轮上下文不丢失
- 游客（无 token）→ 内存会话（core/session.py，1h TTL）
"""
from typing import Optional
import asyncio
import json

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from config import Config
from core.meta_qa import answer_meta
from core.router import classify_intent, classify_granularity
from core.summary import generate_summary_and_options
from core.text2sql import generate_sql, generate_sql_stream, fix_sql
from core.safety import validate_sql
from core.db import execute_query, QueryTimeoutError
from core.sql_rewrite import rewrite_latest_per_group
from core.chart_infer import infer_chart_type
from core.report import generate_report
from core.modeling import analyze
from core.table_qa import answer_question, match_question
from core.session import add_turn, get_history
from core.errors import friendly_error
from core import auth as auth_core

router = APIRouter()

# 多轮历史最多保留的轮数（每轮 user + assistant 共 2 条）
MAX_HISTORY_TURNS = 3

# 层次化回答：结果行数超过该阈值即进入摘要模式（宽泛问题兜底）
SUMMARY_ROW_THRESHOLD = 20
# 摘要模式追问选项（点击选项 = 普通追问，纯对话闭环）
# 基础选项 + 按结果列类型动态生成（规则）+ LLM 个性化补充，最多 6 个
BASE_SUMMARY_OPTIONS = [
    "图表可视化",
    "数据建模/趋势预测",
    "决策建议报告",
]

# 日期列关键词（规则生成"时间趋势"选项）
_DATE_COLUMN_KEYWORDS = ("date", "time", "月份", "日期", "年份", "季度", "时间")

# 系统功能咨询固定回答（intent=faq，纯规则零 API 成本）
# 注意：示例问题必须与内置数据域真实可查（finance 域无"城市"维度，
# 此前「各城市销售额排名」会触发 LLM 列名幻觉导致查询失败）
FAQ_ANSWER = (
    "我是智能数据分析助手，支持以下能力：\n"
    "① 自然语言查询：直接提问即可自动生成 SQL 并返回结果（如「各产品类型的交易总金额」）；\n"
    "② 智能图表：根据查询结果自动匹配适合的图表；\n"
    "③ 层次化回答：结果较多时先给概括和追问选项；\n"
    "④ 数据建模：预测趋势、异常检测、回归分析（如「分析销售额的趋势变化」）；\n"
    "⑤ 决策报告：生成分析报告与建议（如「生成一份客户资产分析决策报告」）；\n"
    "⑥ 多数据域：finance / healthcare / telecom 三个数据域，也可以上传自己的数据。\n"
    "你可以直接提问，比如「各产品类型的交易总金额」或「统计各风险等级的客户数量」。"
)


def _build_rule_options(columns: list[str], rows: list[list]) -> list[str]:
    """按结果列类型生成规则选项（分类维度/时间趋势/异常检测/完整数据）"""
    options: list[str] = []
    # 行数多 → 提供"查看完整数据"
    if len(rows) > SUMMARY_ROW_THRESHOLD:
        options.append("查看完整数据")
    # 列类型识别（列名关键词 + 首行值形态）
    has_date = any(any(k in str(c).lower() for k in _DATE_COLUMN_KEYWORDS) for c in columns)
    first_row = rows[0] if rows else []
    string_cols = []
    for i, c in enumerate(columns):
        if has_date and any(k in str(c).lower() for k in _DATE_COLUMN_KEYWORDS):
            continue
        v = first_row[i] if i < len(first_row) else None
        if v is None:
            continue
        sv = str(v)
        if not sv.replace(".", "").replace("-", "").isdigit():
            string_cols.append(c)
    if has_date:
        options.append("按时间趋势分析")
    if string_cols:
        col = str(string_cols[0]).replace("_", " ")
        options.append(f"按{col}维度分组统计")
    if len(columns) >= 2:
        options.append("异常检测")
    return options


class AskRequest(BaseModel):
    question: str
    domain: str = "finance"
    session_id: Optional[str] = None       # 游客多轮上下文
    token: Optional[str] = None            # 登录用户（对话持久化）
    conversation_id: Optional[int] = None  # 登录用户的目标会话


class AskResponse(BaseModel):
    intent: str = "chat"  # chat / report / model / table_qa / faq
    report: str = ""      # 报告文本（intent=report）
    summary: str = ""     # 建模解读（intent=model）或查询摘要（intent=chat 摘要模式）
    options: list[str] = []   # 追问选项（intent=chat 摘要模式）
    row_count: int = 0        # 结果总行数（摘要模式展示"共 N 行"）
    modeling: dict = {}   # 建模指标
    answer: str = ""      # 表格题答案（intent=table_qa）或功能咨询回答（intent=faq）
    matched_question: str = ""  # 匹配到的题库原题
    sql: str = ""
    columns: list[str] = []
    rows: list[list] = []
    chart: Optional[dict] = None
    conversation_id: Optional[int] = None  # 落库会话 id（登录用户自动创建/复用）
    notice: str = ""      # 友好提示（0 行结果等，展示在回答旁）
    error: Optional[str] = None


def _history_from_messages(messages: list[dict] | None) -> list[dict]:
    """把落库消息转为 LLM 多轮历史（最多 MAX_HISTORY_TURNS 轮）"""
    if not messages:
        return []
    history = []
    for m in messages:
        if m["role"] == "user" and m.get("question"):
            history.append({"role": "user", "content": m["question"]})
        elif m["role"] == "assistant" and m.get("sql"):
            history.append({"role": "assistant", "content": f"SQL: {m['sql']}"})
    return history[-MAX_HISTORY_TURNS * 2:]


def _save_turn(user: dict, conversation_id: int | None, domain: str, question: str,
               assistant: dict) -> int:
    """落库一轮对话（user 问题 + assistant 结果），返回 conversation_id"""
    if conversation_id is None:
        conversation_id = auth_core.create_conversation(
            user["id"], domain, title=question[:30] or "新会话")
    auth_core.save_message(conversation_id, "user", question=question)
    auth_core.save_message(conversation_id, "assistant", **assistant)
    return conversation_id


def is_empty_result(rows: list) -> bool:
    """0 行检测：无行，或单行聚合结果为 0/None（如 COUNT 返回 [0]）"""
    if not rows:
        return True
    if len(rows) == 1 and len(rows[0]) == 1:
        v = rows[0][0]
        return v is None or str(v) in ("0", "0.0", "0.00")
    return False


# ── 查询执行 + 自适应修复 ──
async def _rewrite_slow_sql(
    question: str, sql: str, timeout_msg: str, domain: str,
    conv_history: list[dict] | None = None,
) -> str:
    """
    慢 SQL 语义等价改写：成功返回新 SQL，失败返回空串（调用方走宽松预算兜底）。

    改写必须保持语义等价——实测把 WHERE 过滤挪进窗口函数 PARTITION 会改变结果
    （同一题 15 行 → 355 行），所以只推荐"先分组聚合再 JOIN"这一种安全模板。
    """
    from core.text2sql import fix_sql

    fix_msg = (
        f"{timeout_msg}。请改写这条 SQL 以消除相关子查询（外层每一行都重新执行一次"
        "子查询是慢的根因）。硬性要求（违反任何一条都会改变答案）："
        "① 语义完全等价：结果必须与原子查询完全一致，包括并列值取到多行的情况；"
        "② 只允许“先分组聚合再 JOIN 回主表”这一种改法：把子查询改写成 "
        "(SELECT 分组列, MAX(目标列) AS 别名 FROM 子查询表 GROUP BY 分组列)，"
        "再 JOIN 回主表并保持原比较条件；"
        "③ 聚合子查询内部只能保留原子查询内部已有的条件（原子查询没有 WHERE 就不加），"
        "绝对不能把外层 WHERE 的条件搬进去（例如外层的 状态=1 必须原样留在最外层）；"
        "④ 外层 WHERE 的所有条件原样保留；"
        "⑤ 不要用 ROW_NUMBER/RANK 等只保留一行一组的写法（并列多行会被丢掉）。"
        "只输出改写后的 SQL。")
    try:
        fixed = await fix_sql(question, sql, fix_msg, domain=domain,
                              conv_history=conv_history)
        new_sql = (fixed.get("sql") or "").strip()
        if new_sql and new_sql.upper() != sql.strip().upper():
            return new_sql
    except Exception:
        pass
    return ""


async def execute_query_with_retry(
    question: str, sql: str, domain: str,
    conv_history: list[dict] | None = None,
) -> dict:
    """
    执行查询并处理三类问题：
    0. 慢 SQL：先做确定性等价改写（"每组最新一条"相关子查询 → 行值 IN 聚合，
       实测 150s → 0.16s）→ 用放宽预算执行 → 仍超时才让 LLM 做语义等价改写
    1. SQL 用 date('now') 相对时间过滤且返回 0 行（静态历史快照无当前时间
       数据）→ 自动让 LLM 去掉时间条件重试
    2. 最终 0 行且带 WHERE → 返回友好 notice（条件过严/取值可能不存在）

    Returns: {columns, rows, chart, notice, sql}（sql 为最终执行版本）
    """
    from core.chart_infer import infer_chart_type
    from core.text2sql import fix_sql

    def _exec(s: str, timeout: float | None = None):
        qr = execute_query(s, domain=domain, timeout=timeout)
        return qr["columns"], qr["rows"]

    notice = ""
    # ① 确定性等价改写（不调 LLM，只做可证明等价的变换）：
    #    "每组最新一条"的相关子查询改成一次聚合，实测 150s 跑不完 → 0.16s；
    #    匹配不上就原样执行
    sql, _ = rewrite_latest_per_group(sql)
    try:
        columns, rows = _exec(sql, timeout=Config.SQL_TIMEOUT_EXECUTE_SECONDS)
    except QueryTimeoutError as te:
        # ② 仍超时 → LLM 语义等价改写（严格提示词）作最后手段；
        #    LLM 改写有改语义的风险（曾把外层 is_alert=1 下推进聚合子查询，
        #    同一题 15 行变 355 行），所以必须先走确定性改写、再兜底预算
        rewritten = await _rewrite_slow_sql(
            question, sql, str(te), domain, conv_history)
        if not rewritten:
            raise
        sql = rewritten
        columns, rows = _exec(sql, timeout=Config.SQL_TIMEOUT_EXECUTE_SECONDS)

    # 0 结果 + 带 WHERE → 自动修复一次（防"静默假结论"）：
    # date('now') 相对时间 → 历史快照无当前数据，去掉时间条件；
    # 其余 → 条件取值可能不在字段值域（如"高风险"非实际值"进取"），
    # 错误信息引用表结构中的"字段值域"让 LLM 用真实取值重试
    value_corrected = False
    if is_empty_result(rows) and " WHERE " in f" {sql.upper()} ":
        if "date('now'" in sql.lower():
            fix_msg = (
                "查询返回 0 行：SQL 使用了 date('now') 相对时间过滤（如最近30天/本月/今年），"
                "但该数据域是静态历史快照，事件时间字段中没有当前系统时间的数据，"
                "因此查不到任何记录。请移除 date('now') 相关时间条件，按全量数据统计。")
        else:
            # 枚举值域预检：命中不存在的取值 → 反馈该列真实取值清单（精准修复），
            # 否则回退通用值域提示
            enum_ok, enum_hint = True, ""
            try:
                from core.sql_columns import check_enum_values
                enum_ok, enum_hint = check_enum_values(sql, domain)
            except Exception:
                pass
            if not enum_ok:
                fix_msg = (
                    f"查询返回 0 行。{enum_hint}。请使用上述实际存在的取值重写 WHERE 条件；"
                    "若用户问题为口语表达（如'高风险'），映射到语义最接近的真实取值。")
            else:
                fix_msg = (
                    "查询返回 0 行：WHERE 条件中的取值可能不存在于数据中。"
                    "表结构中的'字段值域'列出了各列的真实取值，请核对条件取值并改用值域中存在的值"
                    "（例如风险等级请用'进取/成长'等实际等级名，而不是'高风险'这类口语表达）；"
                    "若问题本身与数据不匹配，改用最接近的可查维度。")
        try:
            fixed = await fix_sql(question, sql, fix_msg, domain=domain, conv_history=conv_history)
            if fixed.get("sql"):
                columns2, rows2 = _exec(fixed["sql"])
                if not is_empty_result(rows2):
                    sql, columns, rows = fixed["sql"], columns2, rows2
                    value_corrected = True
        except Exception:
            pass  # 修复失败保留原结果（走 notice）

    if value_corrected:
        # 0 行修复成功：向用户说明"取值/时间口径被自动校正"，避免误解
        notice = ("筛选条件中的取值或时间口径在原数据中不存在，"
                  "已自动映射为实际存在的取值后重新查询。")

    # Phase 3: hop-2 多跳——fix_sql 仍 0 行时，用错误信号做增强 RAG 检索
    # 重新生成 SQL；上限 1 跳（开关 Config.ENABLE_MULTI_HOP）
    if (not value_corrected and is_empty_result(rows)
            and " WHERE " in f" {sql.upper()} "
            and Config.ENABLE_MULTI_HOP):
        try:
            from core.text2sql import multi_hop_sql
            hop2 = await multi_hop_sql(
                question, sql, "0_rows", domain,
                conv_history=conv_history if conv_history else None,
            )
            if hop2.get("sql"):
                hop2_sql = hop2["sql"]
                # 直接执行（已通过 fix_sql 风格的 prompt，假定基本合法；
                # 若仍 invalid 由 execute_query 抛出）
                try:
                    columns2, rows2 = _exec(hop2_sql)
                    if not is_empty_result(rows2):
                        sql, columns, rows = hop2_sql, columns2, rows2
                        value_corrected = True
                except Exception:
                    pass
        except Exception:
            pass

    if is_empty_result(rows) and " WHERE " in f" {sql.upper()} ":
        notice = ("没有找到匹配的数据：筛选条件可能过严或使用了不存在的取值，"
                  "可尝试放宽条件或换一种说法。")

    chart = infer_chart_type(columns, rows, sql) if rows else None
    return {"columns": columns, "rows": rows, "chart": chart, "notice": notice, "sql": sql}


def _truncation_notice(notice: str, sql: str, question: str, n_rows: int) -> str:
    """
    不变量①：结果被截断时必须显式告知。

    实测案例：用户问"这是什么数据"，模型生成 `SELECT * FROM Sheet1 LIMIT 10`
    只返回 10 行且毫无提示，用户以为看到了全部数据。
    """
    import re as _re

    extra = ""
    if n_rows and n_rows >= Config.MAX_RESULT_ROWS:
        extra = (f"结果已按系统上限截断为 {Config.MAX_RESULT_ROWS} 行，"
                 f"如需完整数据请缩小查询范围")
    else:
        m = _re.search(r"\blimit\s+(\d+)", sql or "", _re.I)
        if m and not _re.search(r"前\s*\d+|top\s*\d+|最多|限制", question or "", _re.I):
            extra = f"仅返回前 {m.group(1)} 条（查询含 LIMIT {m.group(1)}）"
    if not extra:
        return notice
    return f"{notice}；{extra}" if notice else extra


def _overview_notice(notice: str, columns: list, rows: list) -> str:
    """
    不变量②：有结果就不能只给裸表。

    没有摘要/正文时补一句结果概览（列构成 + 规模），避免用户面对一张
    没有任何解释的表——实测"这是什么数据"就落在这种情况。
    """
    if not rows or not columns:
        return notice
    cols = "、".join(str(c) for c in columns[:6]) + ("…" if len(columns) > 6 else "")
    extra = f"结果概览：{len(rows)} 行 × {len(columns)} 列（{cols}）"
    return f"{notice}；{extra}" if notice else extra


def _direct_answer(columns: list, rows: list) -> str:
    """
    不变量④：单值结果必须直接给出答案（不能只有占位标题）。

    实测「通过四级的同学有多少人？」返回 `通过人数=24`，但聊天区只显示
    "📊 SQL 查询结果" + "结果概览：1 行 × 1 列（通过人数）"，数值只在右侧面板里
    ——用户感受就是"没回答 / 卡住了"。单行结果直接把值写成正文。

    单行多列（如 SELECT * 命中 1 行）不拼正文：列太多时冗长，交回概览提示。
    """
    if len(rows) != 1 or not columns or len(columns) != len(rows[0]):
        return ""

    def _fmt(v):
        return round(v, 4) if isinstance(v, float) else v

    if len(columns) == 1:
        v = rows[0][0]
        return "" if v is None else f"{columns[0]}：{_fmt(v)}"
    if 2 <= len(columns) <= 3:
        parts = [f"{c}：{_fmt(v)}" for c, v in zip(columns, rows[0]) if v is not None]
        return "，".join(parts)
    return ""


def _merge_ambiguity_notice(notice: str, question: str, domain: str, sql: str) -> str:
    """追加"字段说法不完全一致，已按最接近字段统计"提醒（step3）。

    仅当问题说法在数据里无精确命中、且最终 SQL 实际用到了相近列时触发；
    有精确命中或未命中相近列则返回原 notice（保守，避免每题都提示"我猜的"）。
    """
    try:
        from core.sql_columns import ambiguity_notice
        extra = ambiguity_notice(question, domain, sql)
    except Exception:
        return notice
    if not extra:
        return notice
    return f"{notice}；{extra}" if notice else extra


def _merge_relative_time_notice(notice: str, question: str, domain: str, sql: str) -> str:
    """不变量⑤：相对时间口径必须显式告知。

    用户问"最近30天"时脑中的锚点通常是提问时刻，历史快照数据下系统按数据内
    最新日期锚定——窗口不同，不说明口径用户无从发现答案按哪个"今天"算的。
    触发条件见 core.text2sql.relative_time_notice（新鲜数据/绝对日期/无日期
    锚点均不提示，防噪音）。
    """
    try:
        from core.text2sql import relative_time_notice
        extra = relative_time_notice(question, domain, sql)
    except Exception:
        return notice
    if not extra:
        return notice
    return f"{notice}；{extra}" if notice else extra


def _domain_missing(domain: str) -> bool:
    """数据域不存在（DB 文件缺失）→ 提前友好报错。

    不拦的话会从 build_table_context → get_connection 抛 FileNotFoundError，
    最终变成空体 HTTP 500（前端只看到 Internal Server Error）。
    """
    try:
        from pathlib import Path as _P
        return not _P(Config.get_db_path(domain)).exists()
    except Exception:
        return False


def _domain_error_msg(domain: str) -> str:
    return f"数据域「{domain}」不存在或尚未导入数据，请在顶部重新选择数据域"


@router.post("/ask", response_model=AskResponse)
# ─── 回答层不变量（与通道无关，挡住整类不一致） ─────────────────

async def ask(req: AskRequest):
    """智能路由：自动分类并执行对应分析"""
    if not req.question.strip():
        return AskResponse(error="问题不能为空")
    if _domain_missing(req.domain):
        return AskResponse(error=_domain_error_msg(req.domain))

    # 多轮对话上下文：登录用户读落库历史，游客读内存会话
    user = auth_core.get_user_by_token(req.token) if req.token else None
    conv_history: list[dict] = []
    if user:
        if req.conversation_id:
            msgs = auth_core.get_conversation_messages(req.conversation_id, user["id"])
            if msgs is not None:
                conv_history = _history_from_messages(msgs)
    else:
        conv_history = get_history(req.session_id) if req.session_id else []

    # ── 数据说明类问题（有哪些表/多少行/字段含义/取值/空值）：确定性回答，不执行 SQL ──
    meta_answer = answer_meta(req.question, req.domain)
    if meta_answer:
        resp = AskResponse(intent="meta", answer=meta_answer)
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"question": meta_answer})
        return resp

    intent = classify_intent(req.question)

    # ── 系统功能咨询/问候：直接文字回答，不执行 SQL ──
    if intent == "faq":
        resp = AskResponse(intent="faq", answer=FAQ_ANSWER)
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"question": resp.answer})
        return resp

    # ── 表格题意图：从题库匹配并作答 ──
    if intent == "table_qa":
        matched = match_question(req.question)
        if not matched:
            resp = AskResponse(
                intent="table_qa",
                error="未在题库中找到匹配的表格题目，请到「表格题库」中选择具体题目作答",
            )
        else:
            result = await answer_question(matched["task"], matched["id"], matched["question"])
            resp = AskResponse(
                intent="table_qa",
                answer=result.get("answer", ""),
                matched_question=matched["question"],
                error=result.get("error"),
            )
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"question": resp.answer or "", "error": resp.error or ""})
        return resp

    # ── 建模意图 ──
    if intent == "model":
        result = await analyze(req.question, domain=req.domain)
        resp = AskResponse(
            intent="model",
            summary=result.get("summary", ""),
            modeling=result.get("modeling", {}),
            sql=result.get("sql", ""),
            columns=result.get("columns", []),
            rows=result.get("rows", []),
            error=friendly_error(result.get("error")),
        )
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"sql": resp.sql, "columns": resp.columns, "rows": resp.rows,
                 "row_count": len(resp.rows), "error": resp.error or ""})
        return resp

    # ── 报告意图 ──
    if intent == "report":
        result = await generate_report(req.question, domain=req.domain)
        resp = AskResponse(
            intent="report",
            report=result.get("report", ""),
            sql=result.get("sql", ""),
            columns=result.get("columns", []),
            rows=result.get("rows", []),
            error=friendly_error(result.get("error")),
        )
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"sql": resp.sql, "columns": resp.columns, "rows": resp.rows,
                 "row_count": len(resp.rows), "error": resp.error or ""})
        return resp

    # ── 默认：SQL 查询 ──
    result = await generate_sql(req.question, domain=req.domain, history=conv_history)
    if result["error"] or not result["sql"]:
        resp = AskResponse(
            intent="chat",
            error=friendly_error(result.get("error") or "无法生成 SQL"),
        )
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"error": resp.error or ""})
        return resp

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

    # Phase 3: hop-2 多跳——首轮 fix_sql 仍失败时，用错误信号做增强 RAG 检索
    # 重新生成 SQL；上限 1 跳（开关 Config.ENABLE_MULTI_HOP）
    if not ok and Config.ENABLE_MULTI_HOP:
        try:
            from core.text2sql import multi_hop_sql
            hop2 = await multi_hop_sql(
                req.question, sql, err_msg, req.domain,
                conv_history=conv_history if conv_history else None,
            )
            if hop2.get("sql"):
                hop2_sql = hop2["sql"]
                hop2_ok, hop2_err = validate_sql(hop2_sql, domain=req.domain)
                if hop2_ok:
                    sql = hop2_sql
                    ok, err_msg = True, ""
        except Exception:
            pass  # hop-2 失败不影响主流程（保持原 ok=False）

    if not ok:
        resp = AskResponse(intent="chat", sql=sql,
                           error=friendly_error(f"SQL 安全校验未通过: {err_msg}"))
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"sql": sql, "error": resp.error or ""})
        return resp

    try:
        # 执行查询；0 行且 SQL 用 date('now') 相对时间过滤（历史快照无当前
        # 时间数据）→ 自动去掉时间条件重试；0 行时附加友好提示
        exec_result = await execute_query_with_retry(
            req.question, sql, req.domain, conv_history=conv_history if req.session_id else None)
        columns = exec_result["columns"]
        rows = exec_result["rows"]
        chart = exec_result["chart"]
        sql = exec_result["sql"]
        notice = exec_result["notice"]

        # 层次化回答：宽泛问题（规则判断 + 行数阈值兜底）→ 摘要 + 追问选项
        summary = ""
        options: list[str] = []
        broad = classify_granularity(req.question) == "broad" or len(rows) > SUMMARY_ROW_THRESHOLD
        if broad and rows:
            summary, extra_options = await generate_summary_and_options(req.question, columns, rows)
            if summary:
                # 规则选项（按列类型）+ LLM 个性化补充，去重后最多 6 个
                options = _build_rule_options(columns, rows) + BASE_SUMMARY_OPTIONS
                for o in extra_options:
                    if o not in options:
                        options.append(o)
                options = options[:6]

        # 不变量①：截断必须显式告知；②：有结果就不能只给裸表；
        # ④：单值结果直接给出答案（避免聊天区只有占位标题、看着像"卡住"）
        notice = _truncation_notice(notice, sql, req.question, len(rows))
        direct_answer = _direct_answer(columns, rows)
        if rows and not summary and not direct_answer:
            notice = _overview_notice(notice, columns, rows)
        notice = _merge_ambiguity_notice(notice, req.question, req.domain, sql)

        # RAG 持久 few-shot 积累（质量门禁：仅"执行成功且非 0 行、非
        # date('now') 时间过滤、且未经语义修复（fix_attempts==0）"的 SQL 入库，
        # 防止"错了但能跑"的 SQL 污染索引——需要语义修复的 SQL 语义漂移风险更高，不入库）
        if rows and "date('now'" not in sql.lower() and not conv_history and fix_attempts == 0:
            try:
                from core import rag
                # 积累是锦上添花，绝不能拖慢主链路：embedding 冷启动可达数十秒，
                # 超时即跳过（本次不入库，不影响回答）
                await asyncio.wait_for(
                    rag.add_sql_example(req.question, sql, req.domain), timeout=3.0)
            except Exception:
                pass

        # 记录对话轮次（游客内存 / 登录用户落库）
        if user:
            conv_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"sql": sql, "columns": columns, "rows": rows,
                 "row_count": len(rows), "chart": chart,
                 "summary": summary, "options": options})
            return AskResponse(
                intent="chat",
                sql=sql,
                columns=columns,
                rows=rows,
                chart=chart,
                summary=summary,
                options=options,
                row_count=len(rows),
                answer=direct_answer,
                notice=notice,
                conversation_id=conv_id,
            )
        if req.session_id:
            add_turn(req.session_id, req.question, sql)
        return AskResponse(
            intent="chat",
            sql=sql,
            columns=columns,
            rows=rows,
            chart=chart,
            summary=summary,
            options=options,
            row_count=len(rows),
            answer=direct_answer,
            notice=notice,
        )
    except Exception as e:
        resp = AskResponse(intent="chat", sql=sql,
                           error=friendly_error(f"查询执行失败: {str(e)}"))
        if user:
            resp.conversation_id = _save_turn(
                user, req.conversation_id, req.domain, req.question,
                {"sql": sql, "error": resp.error or ""})
        return resp


# ────────────────────────────────────────────────────────────
# SSE 流式端点
# ────────────────────────────────────────────────────────────

def _sse_event(event: str, data: dict) -> str:
    """格式化一条 SSE 事件"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/ask/stream")
async def ask_stream(req: AskRequest):
    """SSE 流式智能路由 — 前端打字机效果"""
    if not req.question.strip() or _domain_missing(req.domain):
        msg = ("问题不能为空" if not req.question.strip()
               else _domain_error_msg(req.domain))

        async def _err():
            yield _sse_event("error", {"message": msg})
        return StreamingResponse(_err(), media_type="text/event-stream")

    user = auth_core.get_user_by_token(req.token) if req.token else None
    conv_history: list[dict] = []
    if user:
        if req.conversation_id:
            msgs = auth_core.get_conversation_messages(req.conversation_id, user["id"])
            if msgs is not None:
                conv_history = _history_from_messages(msgs)
    else:
        conv_history = get_history(req.session_id) if req.session_id else []

    # ── 数据说明类问题：确定性回答（不生成 SQL），直接以 result 事件返回 ──
    meta_answer = answer_meta(req.question, req.domain)
    if meta_answer:
        async def _meta_stream():
            yield _sse_event("intent", {"intent": "meta"})
            conv_id = None
            if user:
                conv_id = _save_turn(
                    user, req.conversation_id, req.domain, req.question,
                    {"question": meta_answer})
            yield _sse_event("result", {
                "intent": "meta",
                "answer": meta_answer,
                "conversation_id": conv_id,
            })
            yield _sse_event("done", {})

        return StreamingResponse(_meta_stream(), media_type="text/event-stream")

    intent = classify_intent(req.question)

    async def event_generator():
        # 发送意图识别结果
        yield _sse_event("intent", {"intent": intent})

        # ── 表格题 ──
        if intent == "table_qa":
            matched = match_question(req.question)
            if not matched:
                if user:
                    _save_turn(user, req.conversation_id, req.domain, req.question,
                               {"error": "未在题库中找到匹配的题目"})
                yield _sse_event("error", {"message": "未在题库中找到匹配的题目"})
                return
            result = await answer_question(matched["task"], matched["id"], matched["question"])
            # 登录用户落库（与 /ask 非流式行为一致，保证会话列表完整）
            conv_id = None
            if user:
                conv_id = _save_turn(
                    user, req.conversation_id, req.domain, req.question,
                    {"question": result.get("answer", ""),
                     "error": result.get("error") or ""})
            yield _sse_event("result", {
                "intent": "table_qa",
                "answer": result.get("answer", ""),
                "matched_question": matched["question"],
                "error": result.get("error"),
                "conversation_id": conv_id,
            })
            yield _sse_event("done", {})
            return

        # ── 建模 ──
        if intent == "model":
            result = await analyze(req.question, domain=req.domain)
            conv_id = None
            if user:
                conv_id = _save_turn(
                    user, req.conversation_id, req.domain, req.question,
                    {"sql": result.get("sql", ""),
                     "columns": result.get("columns", []),
                     "rows": result.get("rows", []),
                     "row_count": len(result.get("rows", [])),
                     "error": friendly_error(result.get("error")) or ""})
            yield _sse_event("result", {
                "intent": "model",
                "summary": result.get("summary", ""),
                "modeling": result.get("modeling", {}),
                "sql": result.get("sql", ""),
                "columns": result.get("columns", []),
                "rows": result.get("rows", []),
                "error": friendly_error(result.get("error")),
                "conversation_id": conv_id,
            })
            yield _sse_event("done", {})
            return

        # ── 报告 ──
        if intent == "report":
            result = await generate_report(req.question, domain=req.domain)
            conv_id = None
            if user:
                conv_id = _save_turn(
                    user, req.conversation_id, req.domain, req.question,
                    {"sql": result.get("sql", ""),
                     "columns": result.get("columns", []),
                     "rows": result.get("rows", []),
                     "row_count": len(result.get("rows", [])),
                     "error": friendly_error(result.get("error")) or ""})
            yield _sse_event("result", {
                "intent": "report",
                "report": result.get("report", ""),
                "sql": result.get("sql", ""),
                "columns": result.get("columns", []),
                "rows": result.get("rows", []),
                "error": friendly_error(result.get("error")),
                "conversation_id": conv_id,
            })
            yield _sse_event("done", {})
            return

        # ── 系统功能咨询/问候：直接文字回答，不执行 SQL ──
        if intent == "faq":
            conv_id = None
            if user:
                conv_id = _save_turn(
                    user, req.conversation_id, req.domain, req.question,
                    {"question": FAQ_ANSWER})
            yield _sse_event("result", {
                "intent": "faq",
                "answer": FAQ_ANSWER,
                "conversation_id": conv_id,
            })
            yield _sse_event("done", {})
            return

        # ── 默认 SQL 查询（流式生成）──
        sql_tokens: list[str] = []
        final_sql = ""
        async for event_type, payload in generate_sql_stream(
            req.question, domain=req.domain, history=conv_history
        ):
            if event_type == "token":
                sql_tokens.append(payload)
                yield _sse_event("sql_token", {"token": payload})
            elif event_type == "done":
                final_sql = payload
                yield _sse_event("sql_done", {"sql": final_sql})
            elif event_type == "error":
                yield _sse_event("error", {"message": payload})
                return

        if not final_sql:
            # 失败也落库（与非流式 /ask 一致，保证会话记录完整）
            if user:
                _save_turn(user, req.conversation_id, req.domain, req.question,
                           {"error": "SQL 生成失败"})
            yield _sse_event("error", {"message": "SQL 生成失败"})
            return

        # 安全校验
        sql = final_sql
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

        # Phase 3: hop-2 多跳（流式端点）；同 /ask 路径
        if not ok and Config.ENABLE_MULTI_HOP:
            try:
                from core.text2sql import multi_hop_sql
                hop2 = await multi_hop_sql(
                    req.question, sql, err_msg, req.domain,
                    conv_history=conv_history if conv_history else None,
                )
                if hop2.get("sql"):
                    hop2_sql = hop2["sql"]
                    hop2_ok, hop2_err = validate_sql(hop2_sql, domain=req.domain)
                    if hop2_ok:
                        sql = hop2_sql
                        ok, err_msg = True, ""
                        yield _sse_event("sql_done", {"sql": sql})
            except Exception:
                pass

        if not ok:
            # 校验失败也落库（与非流式 /ask 一致）
            if user:
                _save_turn(user, req.conversation_id, req.domain, req.question,
                           {"sql": sql, "error": friendly_error(f"SQL 安全校验未通过: {err_msg}")})
            yield _sse_event("error", {"message": friendly_error(f"SQL 安全校验未通过: {err_msg}")})
            return

        # 执行查询
        try:
            # 执行查询（0 行自适应：date('now') 重试 + 友好提示）
            exec_result = await execute_query_with_retry(
                req.question, sql, req.domain,
                conv_history=conv_history if req.session_id else None)
            columns = exec_result["columns"]
            rows = exec_result["rows"]
            chart = exec_result["chart"]
            sql = exec_result["sql"]
            notice = exec_result["notice"]

            # 层次化回答：宽泛问题 → 摘要 + 追问选项
            summary = ""
            options: list[str] = []
            broad = classify_granularity(req.question) == "broad" or len(rows) > SUMMARY_ROW_THRESHOLD
            if broad and rows:
                summary, extra_options = await generate_summary_and_options(req.question, columns, rows)
                if summary:
                    options = _build_rule_options(columns, rows) + BASE_SUMMARY_OPTIONS
                    for o in extra_options:
                        if o not in options:
                            options.append(o)
                    options = options[:6]

            # 不变量①：截断必须显式告知；②：有结果就不能只给裸表；
            # ④：单值结果直接给出答案（与非流式一致）
            notice = _truncation_notice(notice, sql, req.question, len(rows))
            direct_answer = _direct_answer(columns, rows)
            if rows and not summary and not direct_answer:
                notice = _overview_notice(notice, columns, rows)
            notice = _merge_ambiguity_notice(notice, req.question, req.domain, sql)
            notice = _merge_relative_time_notice(notice, req.question, req.domain, sql)

            # RAG 持久 few-shot 积累（质量门禁：仅执行成功且非 0 行、非
            # date('now')、非多轮追问、且未经语义修复（fix_attempts==0）的 SQL 入库）
            if rows and "date('now'" not in sql.lower() and not conv_history and fix_attempts == 0:
                try:
                    from core import rag
                    # 同上：积累不能拖慢主链路，超时即跳过
                    await asyncio.wait_for(
                        rag.add_sql_example(req.question, sql, req.domain), timeout=3.0)
                except Exception:
                    pass

            # 持久化
            conv_id = None
            if user:
                conv_id = _save_turn(
                    user, req.conversation_id, req.domain, req.question,
                    {"sql": sql, "columns": columns,
                     "rows": rows, "row_count": len(rows),
                     "chart": chart,
                     "summary": summary, "options": options})
            elif req.session_id:
                add_turn(req.session_id, req.question, sql)

            yield _sse_event("result", {
                "intent": "chat",
                "sql": sql,
                "columns": columns,
                "rows": rows,
                "chart": chart,
                "summary": summary,
                "options": options,
                "row_count": len(rows),
                "answer": direct_answer,
                "notice": notice,
                "conversation_id": conv_id,
            })
            yield _sse_event("done", {})
        except Exception as e:
            # 执行异常也落库（与非流式 /ask 一致）
            if user:
                _save_turn(user, req.conversation_id, req.domain, req.question,
                           {"sql": sql, "error": friendly_error(f"查询执行失败: {str(e)}")})
            yield _sse_event("error", {"message": friendly_error(f"查询执行失败: {str(e)}")})

    return StreamingResponse(event_generator(), media_type="text/event-stream")
