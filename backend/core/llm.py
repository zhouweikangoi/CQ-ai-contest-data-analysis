"""
共享 LLM 调用：封装 DeepSeek API（带代理、超时、自动重试、流式输出）
"""
import asyncio
import json as _json
import httpx
import logging
from typing import AsyncGenerator

from config import Config

logger = logging.getLogger(__name__)

# 每次请求的最大重试次数（网络波动自动重试，避免任务失败）
MAX_RETRIES = 2


def _build_request_kwargs(
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    timeout: float,
    *,
    stream: bool = False,
) -> dict:
    """构建 httpx 请求参数（复用连接/超时配置）"""
    return dict(
        url=f"{Config.DEEPSEEK_BASE_URL}/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {Config.DEEPSEEK_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": "deepseek-chat",
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": stream,
        },
        timeout=httpx.Timeout(connect=10.0, read=timeout, write=30.0, pool=10.0),
    )


def _get_client() -> httpx.AsyncClient:
    """创建 httpx AsyncClient（代理配置在客户端级别）"""
    proxy = Config.HTTP_PROXY if Config.HTTP_PROXY else None
    if proxy:
        return httpx.AsyncClient(proxy=proxy)
    return httpx.AsyncClient()


async def call_deepseek(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 60.0,
) -> str:
    """调用 DeepSeek API，返回回复文本（带连接超时和自动重试）"""
    logger.info("Calling DeepSeek API: base_url=%s", Config.DEEPSEEK_BASE_URL)
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            kwargs = _build_request_kwargs(messages, temperature, max_tokens, timeout)
            async with _get_client() as client:
                resp = await client.post(**kwargs)
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"]
        except Exception as e:
            last_error = e
            logger.warning("DeepSeek API attempt %d failed: %s", attempt + 1, e)
            if attempt < MAX_RETRIES:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
    raise RuntimeError(f"DeepSeek API 调用失败: {last_error}")


async def call_deepseek_stream(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 120.0,
) -> AsyncGenerator[str, None]:
    """
    流式调用 DeepSeek API，逐 token yield 文本片段。
    用于 SSE 前端打字机效果。
    """
    logger.info("Calling DeepSeek API (stream): base_url=%s", Config.DEEPSEEK_BASE_URL)
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            kwargs = _build_request_kwargs(
                messages, temperature, max_tokens, timeout, stream=True
            )
            async with _get_client() as client:
                async with client.stream("POST", **kwargs) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        payload = line[6:].strip()
                        if payload == "[DONE]":
                            return
                        try:
                            chunk = _json.loads(payload)
                            delta = chunk["choices"][0].get("delta", {})
                            content = delta.get("content", "")
                            if content:
                                yield content
                        except (KeyError, _json.JSONDecodeError):
                            continue
                    return  # 流正常结束
        except Exception as e:
            last_error = e
            logger.warning("DeepSeek stream attempt %d failed: %s", attempt + 1, e)
            if attempt < MAX_RETRIES:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
    raise RuntimeError(f"DeepSeek API 流式调用失败: {last_error}")
