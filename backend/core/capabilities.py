"""
能力注册表（Capability Registry）—— 把「意图识别」和「能力执行」从 /api/ask 主链路抽出来

要解决的三个具体问题：
1. 新增一个能力，原来要同时改 router.py、ask.py 的非流式与流式两处分支、
   AskResponse、前端渲染 —— 现在只需在 data/capabilities.json 声明一条 + 写一个 handler。
2. 流式与非流式原来各写一遍同样的 4 段分支（合计约 80 行重复），逻辑容易漂移
   （连"题库未匹配"的提示文案都不一致）。现在两端消费同一个 CapabilityResult，
   非流式把它并入 AskResponse，流式把它并入 result 事件。
3. 意图优先级原来靠 if 的书写顺序隐式编码，现在是 manifest 里的 priority 数字。

设计要点：
- 声明（capabilities.json）与实现（handler）分离；handler 用 "module:function" 指向，
  可指向本包内置函数，也可指向任意已安装模块 —— 这就是"不改主链路加能力"的边界。
- 清单缺失或损坏时回退到内置兜底清单，绝不因一个 JSON 文件让整站不可用。
- 每个能力都有超时与异常兜底：能力自己的失败不该变成 HTTP 500。
"""
from __future__ import annotations

import asyncio
import importlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

_DEFAULT_FALLBACK = "chat"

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

# 题库未命中时的统一提示（非流式与流式共用同一句，避免两端口径不一致）
TABLE_QA_NO_MATCH = "未在题库中找到匹配的表格题目，请到「表格题库」中选择具体题目作答"

# 兜底清单：data/capabilities.json 缺失或损坏时使用，保证站点不至于整体不可用。
# 内容与 data/capabilities.json 保持等价（tests/test_capabilities.py 覆盖）。
_FALLBACK_MANIFEST: dict[str, Any] = {
    "version": 0,
    "fallback": _DEFAULT_FALLBACK,
    "capabilities": [
        {
            "name": "table_qa", "title": "表格题库问答", "priority": 10, "timeout": 120,
            "match": {"keywords": [
                "表格", "列名", "第1列", "第2列", "第3列", "第4列", "第5列",
                "列被称为", "列的名称", "单元格", "数据编码", "数据从", "行名称",
                "字段名", "表中", "表内"]},
            "handler": "core.capabilities:_run_table_qa",
        },
        {
            "name": "model", "title": "数据建模", "priority": 20, "timeout": 240,
            "match": {"keywords": [
                "趋势", "预测", "异常", "建模", "回归", "未来", "走势",
                "拐点", "波动", "周期性", "平稳性", "预测值"]},
            "handler": "core.capabilities:_run_model",
        },
        {
            "name": "report", "title": "决策报告", "priority": 30, "timeout": 300,
            "match": {"keywords": [
                "报告", "建议", "决策", "汇报", "总结", "洞察",
                "分析报告", "行动项", "改进方案"]},
            "handler": "core.capabilities:_run_report",
        },
        {
            "name": "faq", "title": "系统功能咨询", "priority": 40, "timeout": 10,
            "match": {"patterns": [
                r"(你|系统|助手|软件|应用|平台).{0,6}(功能|能做什么|会什么|能干什么|做什么|有什么)",
                r"(怎么用|怎么使用|如何使用|使用说明|操作指南|帮助中心|教程)",
                r"^(你|系统|助手)(是|叫)(谁|什么)",
                r"^(你好|您好|嗨|哈喽|hello|hi|在吗|在不在|早上好|中午好|下午好|晚上好)"]},
            "handler": "core.capabilities:_run_faq",
        },
        {"name": "chat", "title": "自然语言查询", "priority": 99, "timeout": 0,
         "match": {}, "handler": ""},
    ],
}


# ────────────────────────────────────────────────────────────
# 数据结构
# ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Capability:
    """一条能力声明（来自 capabilities.json）"""

    name: str
    title: str
    description: str = ""
    priority: int = 100
    keywords: tuple[str, ...] = ()
    patterns: tuple[re.Pattern[str], ...] = ()
    handler_spec: str = ""
    timeout: float = 0.0
    enabled: bool = True

    @property
    def is_fallback(self) -> bool:
        """没有 handler = 默认能力（走 /api/ask 内置 SQL 链路），不参与 dispatch"""
        return not self.handler_spec


@dataclass
class CapabilityContext:
    """能力执行所需上下文（与 FastAPI 的 Request 解耦，便于单测直接调用）"""

    question: str
    domain: str = "finance"
    user: dict | None = None
    conv_history: list[dict] | None = None


@dataclass
class CapabilityResult:
    """统一信封

    document：直接并入 AskResponse（非流式）或 result 事件（流式）的字段
    persist ：落库摘要，由能力自己决定存什么；None 表示不落库
    fatal   ：流式端点用。True → 发 error 事件并结束，不发 result
    """

    intent: str
    document: dict[str, Any] = field(default_factory=dict)
    persist: dict[str, Any] | None = None
    fatal: bool = False


# ────────────────────────────────────────────────────────────
# 清单加载
# ────────────────────────────────────────────────────────────

_CACHE: tuple[dict[str, Capability], str] | None = None


def manifest_path() -> Path:
    override = os.getenv("CAPABILITIES_PATH", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "data" / "capabilities.json"


def _read_manifest() -> dict[str, Any]:
    path = manifest_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not data.get("capabilities"):
            raise ValueError("capabilities 为空或结构不合法")
        return data
    except FileNotFoundError:
        logger.warning("能力清单不存在(%s)，使用内置兜底清单", path)
        return _FALLBACK_MANIFEST
    except Exception as e:
        logger.warning("能力清单解析失败(%s)，使用内置兜底清单: %s", path, e)
        return _FALLBACK_MANIFEST


def _build(data: dict[str, Any]) -> tuple[dict[str, Capability], str]:
    caps: dict[str, Capability] = {}
    for raw in data.get("capabilities") or []:
        try:
            m = raw.get("match") or {}
            patterns = tuple(re.compile(s) for s in (m.get("patterns") or []))
            cap = Capability(
                name=str(raw["name"]).strip(),
                title=str(raw.get("title") or raw["name"]),
                description=str(raw.get("description") or ""),
                priority=int(raw.get("priority", 100)),
                keywords=tuple(str(k) for k in (m.get("keywords") or ())),
                patterns=patterns,
                handler_spec=str(raw.get("handler") or ""),
                timeout=float(raw.get("timeout") or 0),
                enabled=bool(raw.get("enabled", True)),
            )
        except Exception as e:
            logger.warning("能力声明非法，已跳过 %r: %s", raw, e)
            continue
        if not cap.name:
            continue
        caps[cap.name] = cap
    fallback = str(data.get("fallback") or _DEFAULT_FALLBACK)
    return caps, fallback


def _load() -> tuple[dict[str, Capability], str]:
    global _CACHE
    if _CACHE is None:
        _CACHE = _build(_read_manifest())
    return _CACHE


def reload() -> None:
    """丢弃缓存（改完 manifest 不用重启进程；/api/capabilities 会顺带 reload）"""
    global _CACHE
    _CACHE = None
    _HANDLERS.clear()


def _ordered() -> list[Capability]:
    caps, _ = _load()
    return sorted(
        (c for c in caps.values() if c.enabled and not c.is_fallback),
        key=lambda c: (c.priority, c.name),
    )


# ────────────────────────────────────────────────────────────
# 对外：识别
# ────────────────────────────────────────────────────────────

def match(question: str) -> str:
    """规则分类：按 priority 顺序命中关键词/正则，未命中返回默认能力名"""
    q = (question or "").strip()
    _, fallback = _load()
    if not q:
        return fallback
    for cap in _ordered():
        if cap.keywords and any(k in q for k in cap.keywords):
            return cap.name
        if cap.patterns and any(p.search(q) for p in cap.patterns):
            return cap.name
    return fallback


def fallback_name() -> str:
    return _load()[1]


def get(name: str) -> Capability | None:
    caps, _ = _load()
    return caps.get(str(name or "").strip())


def describe() -> list[dict[str, Any]]:
    """给 /api/capabilities 用的自描述（不含 handler 实现细节）"""
    caps, _ = _load()
    out = []
    for cap in sorted(caps.values(), key=lambda c: (c.priority, c.name)):
        out.append({
            "name": cap.name,
            "title": cap.title,
            "description": cap.description,
            "priority": cap.priority,
            "enabled": cap.enabled,
            "timeout": cap.timeout,
            "keywords": list(cap.keywords),
            "patterns": [p.pattern for p in cap.patterns],
            "handler": cap.handler_spec or None,
            "fallback": cap.is_fallback,
        })
    return out


# ────────────────────────────────────────────────────────────
# 对外：执行
# ────────────────────────────────────────────────────────────

_HANDLERS: dict[str, Callable[[CapabilityContext], Awaitable[CapabilityResult]]] = {}


def _resolve_handler(spec: str):
    if not spec:
        return None
    if spec in _HANDLERS:
        return _HANDLERS[spec]
    mod_name, sep, attr = spec.partition(":")
    if not sep or not attr:
        raise ValueError(f"handler 需写成 'module:function'，收到 {spec!r}")
    module = importlib.import_module(mod_name)
    fn = getattr(module, attr)
    _HANDLERS[spec] = fn
    return fn


async def dispatch(intent: str, ctx: CapabilityContext) -> CapabilityResult | None:
    """执行注册表里的能力。

    返回 None = 该 intent 不是注册表能力（或就是默认能力），由调用方走内置链路。
    """
    cap = get(intent)
    if cap is None or not cap.enabled or cap.is_fallback:
        return None

    try:
        handler = _resolve_handler(cap.handler_spec)
    except Exception as e:
        logger.exception("能力 %s 的 handler 加载失败: %s", cap.name, cap.handler_spec)
        msg = f"能力「{cap.title}」暂不可用，请稍后重试"
        return CapabilityResult(cap.name, {"intent": cap.name, "error": msg},
                                {"error": msg}, fatal=True)

    try:
        coro = handler(ctx)
        if cap.timeout and cap.timeout > 0:
            return await asyncio.wait_for(coro, timeout=cap.timeout)
        return await coro
    except asyncio.TimeoutError:
        logger.warning("能力 %s 执行超时(%.0fs)", cap.name, cap.timeout)
        msg = f"「{cap.title}」处理超时，请缩小分析范围后重试"
        return CapabilityResult(cap.name, {"intent": cap.name, "error": msg},
                                {"error": msg}, fatal=True)
    except Exception as e:
        logger.exception("能力 %s 执行失败", cap.name)
        from core.errors import friendly_error
        msg = friendly_error(f"能力执行失败: {e}") or "能力执行失败，请稍后重试"
        return CapabilityResult(cap.name, {"intent": cap.name, "error": msg},
                                {"error": msg}, fatal=True)


# ────────────────────────────────────────────────────────────
# 内置 handler：全部延迟 import，避免与 core.text2sql / core.rag 形成循环依赖
# ────────────────────────────────────────────────────────────

async def _run_faq(ctx: CapabilityContext) -> CapabilityResult:
    return CapabilityResult(
        intent="faq",
        document={"intent": "faq", "answer": FAQ_ANSWER},
        persist={"question": FAQ_ANSWER},
    )


async def _run_table_qa(ctx: CapabilityContext) -> CapabilityResult:
    from core.table_qa import answer_question, match_question

    matched = match_question(ctx.question)
    if not matched:
        return CapabilityResult(
            intent="table_qa",
            document={"intent": "table_qa", "error": TABLE_QA_NO_MATCH},
            persist={"question": "", "error": TABLE_QA_NO_MATCH},
            fatal=True,
        )
    result = await answer_question(matched["task"], matched["id"], matched["question"])
    answer = result.get("answer", "")
    error = result.get("error")
    return CapabilityResult(
        intent="table_qa",
        document={
            "intent": "table_qa",
            "answer": answer,
            "matched_question": matched["question"],
            "error": error,
        },
        persist={"question": answer or "", "error": error or ""},
    )


async def _run_model(ctx: CapabilityContext) -> CapabilityResult:
    from core.errors import friendly_error
    from core.modeling import analyze

    result = await analyze(ctx.question, domain=ctx.domain)
    document = {
        "intent": "model",
        "summary": result.get("summary", ""),
        "modeling": result.get("modeling", {}),
        "sql": result.get("sql", ""),
        "columns": result.get("columns", []),
        "rows": result.get("rows", []),
        "error": friendly_error(result.get("error")),
    }
    return CapabilityResult(
        intent="model",
        document=document,
        persist={
            "sql": document["sql"],
            "columns": document["columns"],
            "rows": document["rows"],
            "row_count": len(document["rows"]),
            "error": document["error"] or "",
        },
    )


async def _run_report(ctx: CapabilityContext) -> CapabilityResult:
    from core.errors import friendly_error
    from core.report import generate_report

    result = await generate_report(ctx.question, domain=ctx.domain)
    document = {
        "intent": "report",
        "report": result.get("report", ""),
        "sql": result.get("sql", ""),
        "columns": result.get("columns", []),
        "rows": result.get("rows", []),
        "grounding": result.get("grounding", {}),
        "error": friendly_error(result.get("error")),
    }
    return CapabilityResult(
        intent="report",
        document=document,
        persist={
            "sql": document["sql"],
            "columns": document["columns"],
            "rows": document["rows"],
            "row_count": len(document["rows"]),
            "error": document["error"] or "",
        },
    )
