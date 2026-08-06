"""对话落库/多轮历史转换单元测试（ask.py 纯逻辑部分）"""
import pytest

from api.ask import _history_from_messages, _save_turn
from config import Config
import core.auth as auth


def test_history_from_messages_basic():
    msgs = [
        {"role": "user", "question": "统计客户数量", "sql": None},
        {"role": "assistant", "sql": "SELECT COUNT(*) FROM clients", "question": ""},
    ]
    history = _history_from_messages(msgs)
    assert history == [
        {"role": "user", "content": "统计客户数量"},
        {"role": "assistant", "content": "SQL: SELECT COUNT(*) FROM clients"},
    ]


def test_history_skips_error_messages():
    msgs = [
        {"role": "user", "question": "统计数量", "sql": None},
        {"role": "assistant", "sql": None, "question": "", "error": "查询失败"},
    ]
    assert _history_from_messages(msgs) == [{"role": "user", "content": "统计数量"}]


def test_history_truncated_to_max_turns():
    msgs = []
    for i in range(8):  # 8 轮 = 16 条，最多保留 3 轮 = 6 条
        msgs.append({"role": "user", "question": f"问题{i}", "sql": None})
        msgs.append({"role": "assistant", "sql": f"SELECT {i}", "question": ""})
    history = _history_from_messages(msgs)
    assert len(history) == 6
    assert history[0]["content"] == "问题5"  # 从第 5 轮开始保留


def test_history_empty():
    assert _history_from_messages(None) == []
    assert _history_from_messages([]) == []


def test_save_turn_creates_conversation_and_persists(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "USERS_DB_PATH", str(tmp_path / "users.db"))
    user = auth.register_user("peter", "pw")

    # 无会话 → 自动创建并落库
    conv_id = _save_turn(user, None, "finance", "统计各客户类型的数量",
                         {"sql": "SELECT client_type, COUNT(*) FROM clients GROUP BY client_type",
                          "columns": ["client_type", "cnt"], "rows": [["个人", 100]], "row_count": 1})
    assert conv_id > 0

    convs = auth.list_conversations(user["id"])
    assert len(convs) == 1
    assert convs[0]["title"].startswith("统计各客户类型的数量")

    msgs = auth.get_conversation_messages(conv_id, user["id"])
    assert len(msgs) == 2
    assert msgs[0]["role"] == "user" and msgs[0]["question"] == "统计各客户类型的数量"
    assert msgs[1]["role"] == "assistant" and msgs[1]["sql"].startswith("SELECT")
    assert msgs[1]["row_count"] == 1

    # 复用已有会话 → 不新建，追加消息
    conv_id2 = _save_turn(user, conv_id, "finance", "那电信呢", {"error": "x"})
    assert conv_id2 == conv_id
    msgs = auth.get_conversation_messages(conv_id, user["id"])
    assert len(msgs) == 4  # 追加一轮
