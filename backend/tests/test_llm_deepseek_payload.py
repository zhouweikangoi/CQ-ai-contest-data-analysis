"""
DeepSeek 请求体构造单测（离线，不调网络）：
1. 模型名来自配置，不再写死；默认是官方现行 ID deepseek-flash
2. 默认关闭思考模式（thinking.type = disabled），避免推理 token 挤占正文
3. 非 DeepSeek 模型（第三方 OpenAI 兼容代理）不下发 thinking 字段
4. 旧的退役别名 deepseek-chat 不再出现在默认请求体里

背景：deepseek-chat / deepseek-reasoner 已于 2026-07-24 退役，官方 /v1/models
只返回 deepseek-flash 与 deepseek-v4-pro；旧名仅靠兼容路由转发，随时可能失效。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import Config
import core.llm as llm

MSGS = [{"role": "user", "content": "统计客户数量"}]


@pytest.fixture
def cfg(monkeypatch):
    """临时改配置，退出时自动还原"""

    def _set(model=None, thinking=None):
        if model is not None:
            monkeypatch.setattr(Config, "DEEPSEEK_MODEL", model)
        if thinking is not None:
            monkeypatch.setattr(Config, "DEEPSEEK_THINKING", thinking)

    return _set


def test_default_model_is_current_id():
    """默认模型必须是官方现行 ID，不能是已退役的 deepseek-chat"""
    assert Config.DEEPSEEK_MODEL == "deepseek-flash"
    assert Config.DEEPSEEK_MODEL != "deepseek-chat"


def test_default_thinking_disabled():
    assert Config.DEEPSEEK_THINKING == "disabled"


def test_payload_uses_configured_model(cfg):
    cfg(model="deepseek-v4-pro")
    payload = llm._deepseek_payload(MSGS, 0.1, 512, stream=False)
    assert payload["model"] == "deepseek-v4-pro"
    assert payload["thinking"] == {"type": "disabled"}


def test_payload_disables_thinking_by_default():
    payload = llm._deepseek_payload(MSGS, 0.1, 512, stream=False)
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["stream"] is False
    assert payload["max_tokens"] == 512


def test_payload_can_enable_thinking(cfg):
    cfg(thinking="enabled")
    payload = llm._deepseek_payload(MSGS, 0.1, 512, stream=False)
    assert payload["thinking"] == {"type": "enabled"}


def test_no_thinking_field_for_non_deepseek_model(cfg):
    """换成第三方 OpenAI 兼容代理的模型名时，不下发 thinking 未知字段"""
    cfg(model="Qwen3-8B")
    payload = llm._deepseek_payload(MSGS, 0.1, 512, stream=False)
    assert "thinking" not in payload


def test_no_thinking_field_when_config_blank(cfg):
    cfg(thinking="")
    payload = llm._deepseek_payload(MSGS, 0.1, 512, stream=False)
    assert "thinking" not in payload


def test_request_kwargs_url_and_stream_flag():
    kw = llm._build_request_kwargs(MSGS, 0.2, 256, 30.0, stream=True)
    assert kw["url"].endswith("/v1/chat/completions")
    assert kw["json"]["stream"] is True
    assert kw["json"]["temperature"] == 0.2
    assert kw["json"]["model"] == Config.DEEPSEEK_MODEL
