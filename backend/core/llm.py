"""
共享 LLM 调用：封装 DeepSeek API（带代理、超时、自动重试）
"""
import asyncio
import httpx
import logging

from config import Config

logger = logging.getLogger(__name__)

# 每次请求的最大重试次数（网络波动自动重试，避免任务失败）
MAX_RETRIES = 2


async def call_deepseek(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 60.0,
) -> str:
    """调用 DeepSeek API，返回回复文本（带连接超时和自动重试）"""
    proxy = Config.HTTP_PROXY if Config.HTTP_PROXY else None
    logger.info("Calling DeepSeek API: proxy=%s, base_url=%s", proxy, Config.DEEPSEEK_BASE_URL)
    # 分离连接/读取超时：连接慢但读取正常时不误杀
    http_timeout = httpx.Timeout(
        connect=10.0,  # 连接超时 10s
        read=timeout,  # 读取超时（由调用方指定）
        write=30.0,
        pool=10.0,
    )

    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=http_timeout, proxy=proxy) as client:
                resp = await client.post(
                    f"{Config.DEEPSEEK_BASE_URL}/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {Config.DEEPSEEK_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": "deepseek-chat",
                        "messages": messages,
                        "temperature": temperature,
                        "max_tokens": max_tokens,
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"]
        except Exception as e:
            last_error = e
            logger.warning("DeepSeek API attempt %d failed: %s", attempt + 1, e)
            if attempt < MAX_RETRIES:
                await asyncio.sleep(1.5 * (attempt + 1))  # 退避重试
                continue

    raise RuntimeError(f"DeepSeek API 调用失败: {last_error}")
