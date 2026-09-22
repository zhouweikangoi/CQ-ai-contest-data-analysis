"""
Anthropic provider — 教师模型专用（数据生成脚本路径）

设计原则：
- 与 core/llm.py 完全隔离：不接入 dispatcher，永不污染在线推理链路
- 仅依赖 httpx：避免与 core/llm.py 的 httpx 用法冲突，也不需要 anthropic SDK
- 复用 _get_client(use_proxy=True) 的代理行为
- 指数退避 + retry-after 头部尊重：限流场景自动恢复
- 转换 OpenAI/DeepSeek 风格 messages → Anthropic Messages API 格式

公开 API：
  call_anthropic(messages, ...) → str
  call_anthropic_batch(items, *, concurrency, ...) → list[dict]
"""
import asyncio
import json
import logging
import time
from typing import AsyncGenerator

import httpx

from config import Config

logger = logging.getLogger(__name__)

ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_MAX_RETRIES = 4
DEFAULT_BASE_DELAY = 2.0  # 退避基数（秒）


def _get_client() -> httpx.AsyncClient:
    """
    代理处理：
    - 海外域名（api.anthropic.com 等）走 Config.HTTP_PROXY
    - 国内中转域名（llmapi.pro 等）走直连（trust_env=False 避免系统代理劫持）

    判断标准：base URL 主机名含 anthropic.com 走代理，其他走直连
    """
    base = Config.ANTHROPIC_BASE_URL.lower()
    use_proxy = "anthropic.com" in base
    if not use_proxy:
        # 国内中转：trust_env=False 强制直连
        return httpx.AsyncClient(trust_env=False)
    proxy = Config.HTTP_PROXY or None
    if proxy:
        return httpx.AsyncClient(proxy=proxy)
    return httpx.AsyncClient()


def _convert_messages(messages: list[dict]) -> tuple[str, list[dict]]:
    """
    OpenAI/DeepSeek 风格 messages → Anthropic (system, messages[])
    把 system 抽出来，其余保留
    """
    system_parts: list[str] = []
    converted: list[dict] = []
    for m in messages:
        role = m.get("role", "")
        content = (m.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            system_parts.append(content)
        else:
            # Anthropic 只允许 user / assistant
            converted.append({"role": role if role in ("user", "assistant") else "user",
                              "content": content})
    return "\n\n".join(system_parts), converted


async def call_anthropic(
    messages: list[dict],
    *,
    model: str | None = None,
    max_tokens: int = 4096,
    temperature: float = 0.2,
    timeout: float = 120.0,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> str:
    """
    调用 Anthropic Messages API，返回 assistant 文本块

    Args:
        messages: OpenAI 风格 [{role, content}, ...]
        model: 默认 Config.LLM_GENERATOR_MODEL
        max_tokens / temperature: 生成参数
        timeout: 单次请求超时
        max_retries: 429/5xx 时最大重试次数

    Returns: assistant text（可能含多块，已拼接）
    Raises: RuntimeError（API key 缺失 / 连续失败）
    """
    if not Config.ANTHROPIC_API_KEY:
        raise RuntimeError(
            "ANTHROPIC_API_KEY 未配置，请在 backend/.env 中补充，"
            "或设置 LLM_GENERATOR_PROVIDER=mock 进入离线 dry-run"
        )

    model_name = model or Config.LLM_GENERATOR_MODEL
    system_text, conv_messages = _convert_messages(messages)
    if not conv_messages:
        raise RuntimeError("messages 不能为空（至少需要一条 user）")

    payload = {
        "model": model_name,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": conv_messages,
    }
    if system_text:
        payload["system"] = system_text

    url = f"{Config.ANTHROPIC_BASE_URL.rstrip('/')}/v1/messages"
    headers = {
        "x-api-key": Config.ANTHROPIC_API_KEY,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }

    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            async with _get_client() as client:
                resp = await client.post(
                    url, json=payload,
                    headers=headers,
                    timeout=httpx.Timeout(connect=10.0, read=timeout, write=30.0, pool=10.0),
                )
                if resp.status_code == 429 or resp.status_code >= 500:
                    # 限流 / 5xx：退避重试
                    retry_after = resp.headers.get("retry-after")
                    if retry_after and retry_after.isdigit():
                        delay = float(retry_after)
                    else:
                        delay = DEFAULT_BASE_DELAY * (2 ** attempt) + (0.1 * attempt)
                    last_err = RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                    if attempt < max_retries:
                        logger.warning("Anthropic %s（attempt %d），%.1fs 后重试: %s",
                                       resp.status_code, attempt, delay, str(last_err)[:120])
                        await asyncio.sleep(delay)
                        continue
                    raise last_err

                if resp.status_code != 200:
                    raise RuntimeError(f"Anthropic HTTP {resp.status_code}: {resp.text[:300]}")

                data = resp.json()
                # Anthropic 返回 {"content": [{"type": "text", "text": "..."}, ...]}
                blocks = data.get("content") or []
                texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
                return "\n".join(texts).strip()

        except (httpx.TimeoutException, httpx.NetworkError) as e:
            last_err = e
            if attempt < max_retries:
                delay = DEFAULT_BASE_DELAY * (2 ** attempt)
                logger.warning("Anthropic 网络异常（attempt %d），%.1fs 后重试: %s",
                               attempt, delay, str(e)[:120])
                await asyncio.sleep(delay)
                continue
            raise RuntimeError(f"Anthropic 网络异常（{max_retries} 次重试后仍失败）: {e}")

    # 不应到达
    raise RuntimeError(f"Anthropic 调用失败: {last_err}")


async def call_anthropic_batch(
    items: list[dict],
    *,
    concurrency: int | None = None,
    **kwargs,
) -> list[dict]:
    """
    批量并发调用，保持 items 顺序返回；items 中每项形如:
      {"messages": [...], "meta": {...}, "model": ...}

    Returns: [{"text": str, "meta": {...}, "ok": bool, "error": str|None}, ...]
    """
    limit = concurrency or Config.LLM_GENERATOR_CONCURRENCY
    sem = asyncio.Semaphore(limit)
    results: list[dict | None] = [None] * len(items)

    async def _run(idx: int, item: dict) -> None:
        meta = item.get("meta", {})
        model = item.get("model")
        async with sem:
            t0 = time.time()
            try:
                text = await call_anthropic(item["messages"], model=model, **kwargs)
                results[idx] = {
                    "text": text,
                    "meta": meta,
                    "ok": True,
                    "error": None,
                    "latency_ms": int((time.time() - t0) * 1000),
                }
            except Exception as e:
                results[idx] = {
                    "text": "",
                    "meta": meta,
                    "ok": False,
                    "error": str(e)[:300],
                    "latency_ms": int((time.time() - t0) * 1000),
                }

    await asyncio.gather(*[_run(i, it) for i, it in enumerate(items)])
    return [r for r in results if r is not None]