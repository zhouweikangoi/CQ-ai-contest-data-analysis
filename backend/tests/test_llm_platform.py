"""
平台推理服务适配层单测（离线，不依赖真实 AppCode/网络）：
1. mindie 风格：/generate 请求体（inputs/parameters）与 generated_text 解析
2. openai 风格：/v1/chat/completions 请求体（model/messages）与 choices 解析
3. 流式：mindie 的 token.text 增量、openai 的 delta.content
4. provider 分发：LLM_PROVIDER=deepseek / platform 各自路由
"""
import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import Config
import core.llm as llm


# ── 假 httpx 客户端 ──

class _FakeResp:
    def __init__(self, data=None, lines=None, status=200):
        self._data = data
        self._lines = lines or []
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._data

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeStreamCtx:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


class _FakeClient:
    def __init__(self, resp, captured):
        self._resp = resp
        self._captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, **kwargs):
        self._captured.update(url=url, json=kwargs.get("json"), headers=kwargs.get("headers"))
        return self._resp

    def stream(self, method, url, **kwargs):
        self._captured.update(url=url, json=kwargs.get("json"), headers=kwargs.get("headers"))
        return _FakeStreamCtx(self._resp)


def _install(monkeypatch, resp):
    captured: dict = {}
    monkeypatch.setattr(llm, "_get_client", lambda **kw: _FakeClient(resp, captured))
    monkeypatch.setattr(Config, "PLATFORM_BASE_URL", "https://example.com/ingress/svc-1/")
    monkeypatch.setattr(Config, "PLATFORM_APPCODE", "APPCODE-TEST")
    return captured


async def _collect(agen):
    return "".join([piece async for piece in agen])


# ── 1. mindie 非流式 ──

def test_mindie_payload_and_parse(monkeypatch):
    monkeypatch.setattr(Config, "PLATFORM_API_STYLE", "mindie")
    captured = _install(monkeypatch, _FakeResp({"generated_text": "select 1"}))

    out = asyncio.run(
        llm.call_platform(
            [{"role": "system", "content": "你是SQL专家"}, {"role": "user", "content": "统计订单数"}],
            temperature=0.0,
            max_tokens=128,
        )
    )

    assert out == "select 1"
    assert captured["url"].endswith("/generate")
    assert captured["json"]["inputs"] == "你是SQL专家\n\n统计订单数"
    assert captured["json"]["parameters"]["max_new_tokens"] == 128
    assert captured["json"]["parameters"]["do_sample"] is False
    assert captured["headers"]["Authorization"] == "Bearer APPCODE-TEST"


# ── 2. openai 非流式 ──

def test_openai_payload_and_parse(monkeypatch):
    monkeypatch.setattr(Config, "PLATFORM_API_STYLE", "openai")
    monkeypatch.setattr(Config, "PLATFORM_MODEL", "Qwen3-8B")
    captured = _install(
        monkeypatch,
        _FakeResp({"choices": [{"message": {"role": "assistant", "content": "select 2"}}]}),
    )

    messages = [{"role": "user", "content": "统计订单数"}]
    out = asyncio.run(llm.call_platform(messages, temperature=0.1, max_tokens=64))

    assert out == "select 2"
    assert captured["url"].endswith("/v1/chat/completions")
    assert captured["json"]["model"] == "Qwen3-8B"
    assert captured["json"]["messages"] == messages
    assert captured["json"]["stream"] is False


# ── 3. 流式解析 ──

def test_mindie_stream_tokens(monkeypatch):
    monkeypatch.setattr(Config, "PLATFORM_API_STYLE", "mindie")
    lines = [
        'data: {"token":{"id":1,"text":"select"},"generated_text":null}',
        "",
        'data: {"token":{"id":2,"text":" 1"},"generated_text":null}',
        'data: [DONE]',
    ]
    captured = _install(monkeypatch, _FakeResp(lines=lines))

    out = asyncio.run(_collect(llm.call_platform_stream([{"role": "user", "content": "hi"}])))
    assert out == "select 1"
    assert captured["url"].endswith("/generate_stream")


def test_openai_stream_deltas(monkeypatch):
    monkeypatch.setattr(Config, "PLATFORM_API_STYLE", "openai")
    lines = [
        'data: {"choices":[{"delta":{"content":"select"}}]}',
        'data: {"choices":[{"delta":{"content":" 1"}}]}',
        'data: [DONE]',
    ]
    _install(monkeypatch, _FakeResp(lines=lines))

    out = asyncio.run(_collect(llm.call_platform_stream([{"role": "user", "content": "hi"}])))
    assert out == "select 1"


def test_stream_pieces_partial_generated_text():
    # 整段下发时只补发增量，避免重复输出
    assert llm._stream_pieces({"generated_text": "abc"}, "mindie", "a") == ["bc"]
    assert llm._stream_pieces({"generated_text": "abc"}, "mindie", "abc") == []
    # 兼容非 mindie 风格的 token 结构
    assert llm._stream_pieces({"token": {"text": "x"}}, "mindie", "") == ["x"]


# ── 4. 参数与消息拍平 ──

def test_mindie_parameters_sampling_switch():
    greedy = llm._mindie_parameters(0.0, 32)
    assert greedy == {"max_new_tokens": 32, "do_sample": False}
    sampled = llm._mindie_parameters(0.7, 32)
    assert sampled["do_sample"] is True
    assert sampled["temperature"] == 0.7


def test_flatten_messages_skips_empty():
    tiered = llm._flatten_messages(
        [{"role": "system", "content": "  A  "}, {"role": "user", "content": ""}, {"role": "user", "content": "B"}]
    )
    assert tiered == "A\n\nB"


# ── 5. provider 分发 ──

def test_dispatch_defaults_to_deepseek(monkeypatch):
    monkeypatch.setattr(Config, "LLM_PROVIDER", "deepseek")
    called = {}

    async def fake_deepseek(messages, temperature=0.1, max_tokens=1024, timeout=60.0):
        called["deepseek"] = True
        return "D"

    monkeypatch.setattr(llm, "call_deepseek_api", fake_deepseek)
    assert asyncio.run(llm.call_llm([{"role": "user", "content": "x"}])) == "D"
    assert called.get("deepseek")


def test_dispatch_to_platform(monkeypatch):
    monkeypatch.setattr(Config, "LLM_PROVIDER", "platform")
    called = {}

    async def fake_platform(messages, temperature=0.1, max_tokens=1024, timeout=60.0):
        called["platform"] = True
        return "P"

    monkeypatch.setattr(llm, "call_platform", fake_platform)
    assert asyncio.run(llm.call_llm([{"role": "user", "content": "x"}])) == "P"
    assert called.get("platform")


def test_legacy_alias_is_dispatcher(monkeypatch):
    # 历史代码 from core.llm import call_deepseek 仍应走 provider 分发
    assert llm.call_deepseek is llm.call_llm
    monkeypatch.setattr(Config, "LLM_PROVIDER", "platform")

    async def fake_platform(messages, temperature=0.1, max_tokens=1024, timeout=60.0):
        return "P2"

    monkeypatch.setattr(llm, "call_platform", fake_platform)
    assert asyncio.run(llm.call_deepseek([{"role": "user", "content": "x"}])) == "P2"


# ── 6. 思维链过滤（Qwen3 默认带 <think>） ──

def test_strip_thinking_non_stream():
    assert llm._strip_thinking("<think>\n先想…\n</think>\n\nSELECT 1") == "SELECT 1"
    assert llm._strip_thinking("SELECT 2") == "SELECT 2"
    assert llm._strip_thinking("<think>还在想") == ""


def test_openai_extract_text_strips_thinking(monkeypatch):
    monkeypatch.setattr(Config, "PLATFORM_API_STYLE", "openai")
    _install(monkeypatch, _FakeResp({"choices": [{"message": {"content": "<think>x</think>\nselect 9"}}]}))
    assert asyncio.run(llm.call_platform([{"role": "user", "content": "q"}])) == "select 9"


def test_openai_stream_filters_thinking(monkeypatch):
    monkeypatch.setattr(Config, "PLATFORM_API_STYLE", "openai")
    lines = [
        'data: {"choices":[{"delta":{"content":"<thi"}}]}',
        'data: {"choices":[{"delta":{"content":"nk>推理中"}}]}',
        'data: {"choices":[{"delta":{"content":"</think>SELECT"}}]}',
        'data: {"choices":[{"delta":{"content":" 1"}}]}',
        'data: [DONE]',
    ]
    _install(monkeypatch, _FakeResp(lines=lines))
    out = asyncio.run(_collect(llm.call_platform_stream([{"role": "user", "content": "hi"}])))
    assert out == "SELECT 1"


def test_openai_stream_without_thinking_passthrough(monkeypatch):
    monkeypatch.setattr(Config, "PLATFORM_API_STYLE", "openai")
    lines = [
        'data: {"choices":[{"delta":{"content":"SELECT"}}]}',
        'data: {"choices":[{"delta":{"content":": ok"}}]}',
        'data: [DONE]',
    ]
    _install(monkeypatch, _FakeResp(lines=lines))
    out = asyncio.run(_collect(llm.call_platform_stream([{"role": "user", "content": "hi"}])))
    assert out == "SELECT: ok"


# ── 7. 配置校验 ──

def test_validate_requires_platform_fields(monkeypatch):
    monkeypatch.setattr(Config, "LLM_PROVIDER", "platform")
    monkeypatch.setattr(Config, "PLATFORM_BASE_URL", "")
    with pytest.raises(RuntimeError):
        Config.validate()

    monkeypatch.setattr(Config, "PLATFORM_BASE_URL", "https://example.com/svc/")
    monkeypatch.setattr(Config, "PLATFORM_APPCODE", "code")
    Config.validate()  # 不再抛错


# ── 8. 跨 provider 降级（主通道失败 → 备用通道） ──

def _fail_deepseek(monkeypatch, msg: str = "deepseek down"):
    async def boom(messages, temperature=0.1, max_tokens=1024, timeout=60.0):
        raise RuntimeError(msg)
    monkeypatch.setattr(llm, "call_deepseek_api", boom)


def test_fallback_to_platform_on_deepseek_failure(monkeypatch):
    """主通道 DeepSeek 失败 → 自动切到备用 platform"""
    monkeypatch.setattr(Config, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(Config, "LLM_FALLBACK_PROVIDER", "platform")
    _fail_deepseek(monkeypatch)

    called = {}

    async def fake_platform(messages, temperature=0.1, max_tokens=1024, timeout=60.0):
        called["platform"] = True
        return "P2"

    monkeypatch.setattr(llm, "call_platform", fake_platform)
    assert asyncio.run(llm.call_llm([{"role": "user", "content": "x"}])) == "P2"
    assert called.get("platform")


def test_no_fallback_when_unset(monkeypatch):
    """未配置备用通道 → 失败直接抛出（保持原行为）"""
    monkeypatch.setattr(Config, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(Config, "LLM_FALLBACK_PROVIDER", "")
    _fail_deepseek(monkeypatch)
    with pytest.raises(RuntimeError):
        asyncio.run(llm.call_llm([{"role": "user", "content": "x"}]))


def test_fallback_skipped_when_same_provider(monkeypatch):
    """备用通道与主通道相同 → 不重试（同一通道失败两次没有意义）"""
    monkeypatch.setattr(Config, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(Config, "LLM_FALLBACK_PROVIDER", "deepseek")
    _fail_deepseek(monkeypatch)
    with pytest.raises(RuntimeError):
        asyncio.run(llm.call_llm([{"role": "user", "content": "x"}]))


def test_validate_checks_fallback_provider(monkeypatch):
    """备用通道配了就要能用：缺参数时启动即报错，而不是降级时才发现"""
    monkeypatch.setattr(Config, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(Config, "DEEPSEEK_API_KEY", "k")
    monkeypatch.setattr(Config, "LLM_FALLBACK_PROVIDER", "platform")
    monkeypatch.setattr(Config, "PLATFORM_BASE_URL", "")
    monkeypatch.setattr(Config, "PLATFORM_APPCODE", "")
    with pytest.raises(RuntimeError):
        Config.validate()


def test_stream_fallback_before_first_chunk(monkeypatch):
    """流式：首个分片产出前失败 → 降级到备用通道"""
    monkeypatch.setattr(Config, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(Config, "LLM_FALLBACK_PROVIDER", "platform")

    async def boom_stream(messages, temperature=0.1, max_tokens=1024, timeout=120.0):
        raise RuntimeError("deepseek stream down")
        yield  # pragma: no cover — 使其成为 async generator

    async def ok_stream(messages, temperature=0.1, max_tokens=1024, timeout=120.0):
        yield "SELECT"
        yield " 1"

    monkeypatch.setattr(llm, "call_deepseek_api_stream", boom_stream)
    monkeypatch.setattr(llm, "call_platform_stream", ok_stream)

    out = asyncio.run(_collect(llm.call_llm_stream([{"role": "user", "content": "x"}])))
    assert out == "SELECT 1"


def test_stream_no_fallback_after_first_chunk(monkeypatch):
    """流式：已经吐字后失败 → 不降级（避免半截输出重复），异常向上抛"""
    monkeypatch.setattr(Config, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(Config, "LLM_FALLBACK_PROVIDER", "platform")

    async def half_stream(messages, temperature=0.1, max_tokens=1024, timeout=120.0):
        yield "SELECT"
        raise RuntimeError("mid-stream failure")

    async def should_not_call(messages, temperature=0.1, max_tokens=1024, timeout=120.0):
        raise AssertionError("已吐字后不应降级重来")
        yield  # pragma: no cover

    monkeypatch.setattr(llm, "call_deepseek_api_stream", half_stream)
    monkeypatch.setattr(llm, "call_platform_stream", should_not_call)

    async def run():
        return [piece async for piece in
                llm.call_llm_stream([{"role": "user", "content": "x"}])]

    with pytest.raises(RuntimeError):
        asyncio.run(run())
