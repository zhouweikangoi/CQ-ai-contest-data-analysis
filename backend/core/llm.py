"""
共享 LLM 调用：封装 DeepSeek API（带代理、超时、错误处理）
"""
import httpx
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import Config


async def call_deepseek(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 60.0,
) -> str:
    """调用 DeepSeek API，返回回复文本"""
    proxy = Config.HTTP_PROXY if Config.HTTP_PROXY else None
    async with httpx.AsyncClient(timeout=timeout, proxy=proxy) as client:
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
