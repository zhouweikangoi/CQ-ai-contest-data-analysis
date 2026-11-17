"""
共享 LLM 调用：封装 DeepSeek API / 平台推理服务（带超时、自动重试、流式输出）

通过 Config.LLM_PROVIDER 切换：
- "deepseek"（默认）：调用 https://api.deepseek.com
- "platform"：调用焕新社区·大模型开发平台部署的推理服务，再按
  Config.PLATFORM_API_STYLE 分两种接口风格：
    * "openai"：/v1/chat/completions（vLLM/Qwen3 等自建服务，接口与 DeepSeek 同构）
    * "mindie"：/generate、/generate_stream（九天等 atb_mindie 镜像的原生接口）

对外统一入口是 call_llm / call_llm_stream，call_deepseek / call_deepseek_stream
作为兼容别名保留（历史代码与测试仍在用）。

降级：配置 Config.LLM_FALLBACK_PROVIDER 后，主通道调用失败自动切到备用通道
（如 DeepSeek ↔ 平台推理服务互备）；流式只在"首个分片产出前"失败时降级。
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


# ---------------------------------------------------------------- 通用


def _get_client(*, use_proxy: bool = True) -> httpx.AsyncClient:
    """
    创建 httpx AsyncClient：
    - use_proxy=True（DeepSeek）：显式走 Config.HTTP_PROXY，未配置时沿用系统环境代理
    - use_proxy=False（平台推理服务，国内同网）：trust_env=False 强制直连，
      避免被系统 HTTP_PROXY 劫持（实测会把 127.0.0.1 的请求代理成 502）
    """
    if not use_proxy:
        # 平台推理服务默认强制直连：系统环境代理常被用来翻墙，会把这类请求
        # 代理成 502/424。但 **显式配置** 的 HTTP_PROXY 例外——某些环境（专线、
        # 内网出口、容器网关）必须经代理才能访问平台，这时以配置为准。
        # 用 trust_env=False + 显式 proxy，避免其它环境变量干扰。
        if Config.HTTP_PROXY:
            return httpx.AsyncClient(proxy=Config.HTTP_PROXY, trust_env=False)
        return httpx.AsyncClient(trust_env=False)
    proxy = Config.HTTP_PROXY or None
    if proxy:
        return httpx.AsyncClient(proxy=proxy)
    return httpx.AsyncClient()


def _deepseek_payload(
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    *,
    stream: bool,
) -> dict:
    """DeepSeek 请求体：模型名与思考模式均由配置决定（不再写死在代码里）"""
    payload = {
        "model": Config.DEEPSEEK_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": stream,
    }
    # 思考模式开关。只在指向 DeepSeek 官方模型时下发：换成第三方 OpenAI
    # 兼容代理（模型名不以 deepseek 开头）时省略，避免对方拒收未知字段。
    thinking = (Config.DEEPSEEK_THINKING or "").strip().lower()
    if thinking in ("enabled", "disabled") and Config.DEEPSEEK_MODEL.startswith("deepseek"):
        payload["thinking"] = {"type": thinking}
    return payload


def _build_request_kwargs(
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    timeout: float,
    *,
    stream: bool = False,
) -> dict:
    """构建 DeepSeek/OpenAI 风格请求参数（复用连接/超时配置）"""
    return dict(
        url=f"{Config.DEEPSEEK_BASE_URL}/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {Config.DEEPSEEK_API_KEY}",
            "Content-Type": "application/json",
        },
        json=_deepseek_payload(messages, temperature, max_tokens, stream=stream),
        timeout=httpx.Timeout(connect=10.0, read=timeout, write=30.0, pool=10.0),
    )


def _provider() -> str:
    return (Config.LLM_PROVIDER or "deepseek").strip().lower()


def _platform_style() -> str:
    return (Config.PLATFORM_API_STYLE or "openai").strip().lower()


def _platform_base() -> str:
    """平台服务调用地址，补上结尾斜杠便于拼接路径"""
    return Config.PLATFORM_BASE_URL.rstrip("/") + "/"


def _platform_headers() -> dict:
    return {
        "Authorization": f"Bearer {Config.PLATFORM_APPCODE}",
        "Content-Type": "application/json",
    }


def _platform_timeout(timeout: float) -> httpx.Timeout:
    return httpx.Timeout(connect=10.0, read=timeout, write=30.0, pool=10.0)


def _flatten_messages(messages: list[dict]) -> str:
    """
    MindIE 原生接口只接收单段文本：把多轮消息按顺序拼成一段指令。
    不加 role 前缀，避免引入模型训练时没见过的标记。
    """
    parts = [(m.get("content") or "").strip() for m in messages]
    return "\n\n".join(p for p in parts if p)


def _mindie_parameters(temperature: float, max_tokens: int) -> dict:
    params: dict = {"max_new_tokens": max_tokens}
    if temperature and temperature > 0:
        params.update(do_sample=True, temperature=temperature, top_p=0.9)
    else:
        params["do_sample"] = False
    return params


# ---------------------------------------------------------------- DeepSeek


async def call_deepseek_api(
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


async def call_deepseek_api_stream(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 120.0,
) -> AsyncGenerator[str, None]:
    """流式调用 DeepSeek API，逐 token yield 文本片段（SSE 打字机效果）"""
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


# ---------------------------------------------------------------- 平台推理服务


def _platform_payload(
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    *,
    stream: bool,
) -> dict:
    """按接口风格构造请求体"""
    if _platform_style() == "mindie":
        return {
            "inputs": _flatten_messages(messages),
            "parameters": _mindie_parameters(temperature, max_tokens),
        }
    return {
        "model": Config.PLATFORM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": stream,
    }


async def call_platform(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 60.0,
) -> str:
    """调用平台推理服务（自动区分 openai / mindie 风格），返回回复文本"""
    style = _platform_style()
    base = _platform_base()
    url = base + ("generate" if style == "mindie" else "v1/chat/completions")
    logger.info("Calling platform inference (%s): %s", style, url)

    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            async with _get_client(use_proxy=False) as client:
                resp = await client.post(
                    url,
                    headers=_platform_headers(),
                    json=_platform_payload(messages, temperature, max_tokens, stream=False),
                    timeout=_platform_timeout(timeout),
                )
                resp.raise_for_status()
                return _extract_text(resp.json(), style)
        except Exception as e:
            last_error = e
            # 403/413 这类错误的关键信息在响应体里（比如"input too long"），
            # httpx 的 HTTPStatusError 只带状态码，不打出来就查不下去
            detail = ""
            resp_ = getattr(e, "response", None)
            if resp_ is not None:
                try:
                    detail = " | body=" + (resp_.text or "")[:240].replace("\n", " ")
                except Exception:
                    pass
            logger.warning("Platform inference attempt %d failed: %s%s",
                           attempt + 1, e, detail)
            if attempt < MAX_RETRIES:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
    raise RuntimeError(f"平台推理服务调用失败: {last_error}")


def _extract_text(data: dict, style: str) -> str:
    """从两种风格的响应里取正文"""
    if style == "mindie":
        text = data.get("generated_text") or ""
        if isinstance(text, list):  # 少数版本返回数组
            text = text[0] if text else ""
        return str(text)
    content = data["choices"][0]["message"]["content"]
    return _strip_thinking(content)


_THINK_OPEN = "<think"


class _ThinkFilter:
    """
    流式过滤思维链：开头不确定时先缓冲，确认不是思维链后原样吐出；
    命中 </think> 后只输出其后的正文。
    """

    def __init__(self) -> None:
        self._buf = ""
        self._decided = False  # True = 已确定不是思维链，后续直通

    def feed(self, piece: str) -> list[str]:
        if self._decided:
            return [piece]
        self._buf += piece
        if "</think>" in self._buf:
            rest = self._buf.split("</think>", 1)[1].lstrip()
            self._buf, self._decided = "", True
            return [rest] if rest else []
        stripped = self._buf.lstrip()
        if len(stripped) >= len(_THINK_OPEN) and not stripped.startswith(_THINK_OPEN):
            out = self._buf
            self._buf, self._decided = "", True
            return [out]
        return []

    def flush(self) -> list[str]:
        """流结束时把仍缓冲的内容吐出（模型没走思维链的兜底）"""
        if self._buf and not self._decided:
            out = self._buf
            self._buf, self._decided = "", True
            return [out]
        return []


def _strip_thinking(text: str) -> str:
    """
    Qwen3 等模型默认输出 <think>...</think> 思维链：剥掉只留结论。
    未出现思维链时原样返回（九天等模型不受影响）。
    """
    if "</think>" in text:
        return text.split("</think>", 1)[1].lstrip()
    if text.lstrip().startswith(_THINK_OPEN):
        return ""  # 整段都还在思维链里
    return text


async def call_platform_stream(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 120.0,
) -> AsyncGenerator[str, None]:
    """流式调用平台推理服务（SSE 逐 token 输出）"""
    style = _platform_style()
    base = _platform_base()
    url = base + ("generate_stream" if style == "mindie" else "v1/chat/completions")
    logger.info("Calling platform inference (stream, %s): %s", style, url)

    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        try:
            async with _get_client(use_proxy=False) as client:
                async with client.stream(
                    "POST",
                    url,
                    headers=_platform_headers(),
                    json=_platform_payload(messages, temperature, max_tokens, stream=True),
                    timeout=_platform_timeout(timeout),
                ) as resp:
                    resp.raise_for_status()
                    emitted = ""
                    think = None if style == "mindie" else _ThinkFilter()
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        body = line[5:].strip()
                        if not body or body == "[DONE]":
                            continue
                        try:
                            chunk = _json.loads(body)
                        except _json.JSONDecodeError:
                            continue
                        for piece in _stream_pieces(chunk, style, emitted):
                            emitted += piece
                            if think is None:
                                yield piece
                            else:
                                for out in think.feed(piece):
                                    yield out
                    if think is not None:
                        for out in think.flush():
                            yield out
                    return
        except Exception as e:
            last_error = e
            logger.warning(
                "Platform inference stream attempt %d failed: %s", attempt + 1, e
            )
            if attempt < MAX_RETRIES:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
    raise RuntimeError(f"平台推理服务流式调用失败: {last_error}")


def _stream_pieces(chunk: dict, style: str, emitted: str) -> list[str]:
    """
    从单个 SSE 事件里取出待输出文本：
    - mindie 风格：token.text；若整段下发 generated_text，则只补发增量部分
    - openai 风格：choices[0].delta.content
    """
    if style == "mindie":
        token = chunk.get("token") or {}
        text = token.get("text")
        if text:
            return [text]
        full = chunk.get("generated_text")
        if isinstance(full, str) and full.startswith(emitted) and len(full) > len(emitted):
            return [full[len(emitted):]]
        return []
    try:
        delta = chunk["choices"][0].get("delta", {})
    except (KeyError, IndexError, TypeError):
        return []
    content = delta.get("content") or ""
    return [content] if content else []


# ---------------------------------------------------------------- 统一入口


def _fallback_provider() -> str:
    """备用通道（Config.LLM_FALLBACK_PROVIDER）；空或与主通道相同视为未配置"""
    fb = (Config.LLM_FALLBACK_PROVIDER or "").strip().lower()
    return "" if fb == _provider() else fb


async def _dispatch(
    provider: str,
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    timeout: float,
) -> str:
    if provider == "platform":
        return await call_platform(messages, temperature, max_tokens, timeout)
    return await call_deepseek_api(messages, temperature, max_tokens, timeout)


def _dispatch_stream(
    provider: str,
    messages: list[dict],
    temperature: float,
    max_tokens: int,
    timeout: float,
) -> AsyncGenerator[str, None]:
    if provider == "platform":
        return call_platform_stream(messages, temperature, max_tokens, timeout)
    return call_deepseek_api_stream(messages, temperature, max_tokens, timeout)


async def call_llm(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 60.0,
) -> str:
    """按 Config.LLM_PROVIDER 分发；配置了 LLM_FALLBACK_PROVIDER 时主通道失败自动降级。

    两个 provider 函数失败时都会抛 RuntimeError（内部已重试 MAX_RETRIES 次），
    因此这里只需处理"抛异常"一种降级场景；返回空串（如思维链被全部剥离）
    不算失败，由调用方按空结果处理，避免重复计费。
    """
    primary = _provider()
    try:
        return await _dispatch(primary, messages, temperature, max_tokens, timeout)
    except Exception as e:
        fb = _fallback_provider()
        # 备用通道与主通道相同时没有意义：重试同一个已判死的通道只会把
        # 失败响应再拖长一轮。允许常设 fallback=deepseek，这样「切到九天」
        # 仍然只是改 LLM_PROVIDER 一行，兜底自动就位。
        if not fb or fb == primary:
            raise
        logger.warning("主通道 %s 调用失败(%s)，降级到备用通道 %s",
                       primary, str(e)[:120], fb)
        return await _dispatch(fb, messages, temperature, max_tokens, timeout)


async def call_llm_stream(
    messages: list[dict],
    temperature: float = 0.1,
    max_tokens: int = 1024,
    timeout: float = 120.0,
) -> AsyncGenerator[str, None]:
    """流式分发；降级只在"首个分片产出前"失败时进行。

    已经吐字之后再失败不能换通道重来——那会把半截输出重复一遍。
    """
    primary = _provider()
    gen = _dispatch_stream(primary, messages, temperature, max_tokens, timeout)
    try:
        first = await gen.__anext__()
    except StopAsyncIteration:
        return
    except Exception as e:
        fb = _fallback_provider()
        if not fb or fb == primary:
            raise
        logger.warning("主通道 %s 流式调用失败(%s)，降级到备用通道 %s",
                       primary, str(e)[:120], fb)
        async for piece in _dispatch_stream(fb, messages, temperature, max_tokens, timeout):
            yield piece
        return
    yield first
    async for piece in gen:
        yield piece


# 兼容别名：历史代码/测试仍以 call_deepseek* 作为统一入口导入
call_deepseek = call_llm
call_deepseek_stream = call_llm_stream
