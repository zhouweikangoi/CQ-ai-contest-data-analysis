"""演示回放（DEMO_MODE）——现场答辩的断网兜底。

背景
----
系统正常链路 100% 依赖云端大模型：现场断网 / API Key 限额 / 代理不通，
演示会当场卡死。而答辩现场的网络恰恰是最不可控的一环。

做法
----
把演示用的固定问题在**有网时**跑一遍，把完整的 SSE 事件流与结构化响应落盘；
现场用 `DEMO_MODE=replay` 启动，提问命中清单就直接重放这份录制结果——
不联网、不调模型、不碰数据库，响应节奏仍是逐 token 的，观感与真实链路一致。

因此演示的稳定性从「概率问题」变成「确定性问题」：只要后端起来了，
问题在你录好的清单里，它就一定能出结果。

三种模式
--------
- ``off``    正常链路（默认，比赛提交态）
- ``auto``   命中录制则回放，未命中走真实链路（有网时最实用）
- ``replay`` 只回放，未命中明确报错，**绝不联网**（现场答辩用这个）

命中规则
--------
``(数据域, 归一化问题文本)`` → 录制条目。归一化只做「不影响语义」的清洗：
去空白、去中英文标点、全角转半角、转小写、去尾部语气词。
这样现场手打「统计各风险等级的客户数量」和录制时的「统计各风险等级的客户数量？」
命中同一条，但换一个实质不同的问题不会误命中——**宁可报未命中，也不给错答案**。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

# 兜底加载 backend/.env：本模块可能早于 config 被导入，此时 os.getenv 读不到 .env
try:
    from dotenv import load_dotenv as _load_dotenv

    _env = Path(__file__).resolve().parent.parent / ".env"
    if _env.exists():
        _load_dotenv(_env)
except Exception:  # 缺 dotenv 时退化为纯环境变量
    pass

# 录制结果默认位置（backend/data 会随提交包分发）
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "demo_replay.json"

# 事件间节奏（毫秒）：sql_token 逐 token 打字，其余事件稍作停顿，观感贴近真实链路
_DELAY_SQL_TOKEN_MS = 22
_DELAY_DEFAULT_MS = 160

_PUNCT = "，。？！、；：\"''（）《》【】…—,.?!;:\"'()<>[]{}~`"
_TAIL_PARTICLES = ("呢", "吗", "啊", "吧", "呀", "嘛")

_lock = threading.Lock()
_cache: dict | None = None
_cache_mtime: float = -1.0


def mode() -> str:
    """当前演示模式：off / auto / replay（非法值按 off 处理并告警）"""
    raw = os.getenv("DEMO_MODE", "off").strip().lower()
    if raw in ("", "0", "off", "false", "no"):
        return "off"
    if raw in ("auto", "replay"):
        return raw
    logger.warning("DEMO_MODE=%r 无法识别，按 off 处理（可选 auto / replay）", raw)
    return "off"


def enabled() -> bool:
    return mode() != "off"


def replay_only() -> bool:
    return mode() == "replay"


def normalize(question: str) -> str:
    """问题归一化：只清洗不影响语义的差异，避免误命中。"""
    s = (question or "").strip()
    # 全角 → 半角（数字/字母；标点随后统一剔除）
    s = "".join(
        chr(ord(ch) - 0xFEE0) if 0xFF01 <= ord(ch) <= 0xFF5E else ch for ch in s
    )
    s = re.sub(r"\s+", "", s)
    s = "".join(ch for ch in s if ch not in _PUNCT)
    s = s.lower()
    # 去尾部语气词（「…数量呢」→「…数量」），只去一个，避免伤及词尾
    for p in _TAIL_PARTICLES:
        if s.endswith(p) and len(s) > len(p) + 1:
            s = s[: -len(p)]
            break
    return s


def key_of(domain: str, question: str) -> str:
    return f"{(domain or 'finance').strip().lower()}::{normalize(question)}"


def key_table_qa(task: str, question_id: str, question: str) -> str:
    """表格题库的录制键：优先按题号（前端点题就是按 id 请求，最稳）"""
    head = f"tabqa::{(task or '').strip().lower()}::"
    qid = str(question_id or "").strip()
    return head + (f"id:{qid}" if qid else normalize(question))


def _data_path() -> Path:
    raw = os.getenv("DEMO_REPLAY_PATH", "").strip()
    return Path(raw) if raw else DEFAULT_PATH


def load() -> dict:
    """加载录制文件（按 mtime 自动失效，便于录制后不重启服务）"""
    global _cache, _cache_mtime
    path = _data_path()
    with _lock:
        try:
            mtime = path.stat().st_mtime
        except OSError:
            if _cache is not None:
                logger.warning("演示录制文件已不存在: %s（回放不可用）", path)
            _cache, _cache_mtime = {}, -1.0
            return _cache
        if _cache is not None and mtime == _cache_mtime:
            return _cache
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            items = payload.get("items", {})
            if not isinstance(items, dict):
                raise ValueError("items 字段应为对象")
        except Exception as e:  # 损坏的录制文件不应拖垮服务
            logger.error("演示录制文件解析失败: %s（%s）", path, e)
            items = {}
        _cache, _cache_mtime = items, mtime
        logger.warning("演示回放已加载 %d 条录制（%s）", len(items), path)
        return _cache


def lookup(domain: str, question: str) -> dict | None:
    """按 (域, 问题) 查录制条目；未命中返回 None"""
    if not enabled():
        return None
    return load().get(key_of(domain, question))


def lookup_key(key: str) -> dict | None:
    """按完整 key 查录制条目（表格题库等非问答链路使用）"""
    if not enabled():
        return None
    return load().get(key)


def available(domain: str | None = None, limit: int = 20) -> list[str]:
    """可用问题清单（replay 模式未命中时提示用）"""
    items = load()
    out: list[str] = []
    for k, v in items.items():
        if v.get("kind") == "table_qa":
            continue  # 表格题不在问答链路的可用提示里
        if domain and not k.startswith(f"{domain.strip().lower()}::"):
            continue
        q = v.get("question") or ""
        if q:
            out.append(q)
        if len(out) >= limit:
            break
    return out


def replay_chunks(entry: dict) -> list[str]:
    """取出待重放的 SSE 事件块（录制时已把 conversation_id 清空）"""
    chunks = entry.get("sse") or []
    return [c for c in chunks if isinstance(c, str) and c.strip()]


def delay_after(chunk: str) -> float:
    """按事件类型给出下一条之前的停顿（秒）"""
    is_token = chunk.startswith("event: sql_token")
    return (_DELAY_SQL_TOKEN_MS if is_token else _DELAY_DEFAULT_MS) / 1000.0


def status() -> dict:
    """状态摘要：给启动日志与 /api/health 用"""
    items = load() if enabled() else {}
    return {
        "mode": mode(),
        "enabled": enabled(),
        "recorded": len(items),
        "path": str(_data_path()),
    }
