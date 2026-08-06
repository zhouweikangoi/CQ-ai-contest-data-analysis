"""用户友好错误翻译单元测试"""
import pytest

from core.errors import friendly_error


def test_empty_passthrough():
    assert friendly_error(None) is None
    assert friendly_error("") == ""


@pytest.mark.parametrize("raw,hint_kw", [
    ("SQL 安全校验未通过: [S1] 禁止的操作: DROP", "数据修改"),
    ("SQL 安全校验未通过: [S2] 不支持的语句类型: INSERT", "可执行的查询语句"),
    ("SQL 安全校验未通过: [S3] SQL 执行校验失败: no such table: clients", "数据中不存在"),
    ("SQL 执行校验失败: no such column: customer_name", "没有匹配的字段"),
    ("SQL 安全校验未通过: [S3] SQL 执行校验失败: no such function: foo", "不支持的函数"),
    ("SQL 安全校验未通过: [S3] SQL 执行校验失败: near \"SELECT\": syntax error", "语法问题"),
    ("查询结果为空", "没有找到匹配的数据"),
    ("未找到可建模的数值列", "数值列"),
    ("数值数据不足（2 个），无法建模", "数据点太少"),
    ("LLM 未返回有效 SQL", "无法将您的问题转换为查询"),
    ("API 调用失败: timeout", "暂时不可用"),
    ("SQL 安全校验未通过: [S3] SQL 执行校验失败: table customers already exists", "安全校验"),
])
def test_known_patterns(raw, hint_kw):
    hint = friendly_error(raw)
    assert hint_kw in hint
    # 翻译结果不应再包含技术错误原文
    assert "S1" not in hint and "S3" not in hint and "no such" not in hint


def test_fallback_for_unknown():
    hint = friendly_error("some totally unknown technical error 42")
    assert hint == "查询未成功，请稍后重试或换一种问法"


def test_friendly_input_keeps_semantics():
    """已友好的文案翻译后保持友好语义（可能补充建议）"""
    hint = friendly_error("查询结果为空")
    assert "没有找到匹配的数据" in hint
    assert "SQL" not in hint
