"""用户认证与会话持久化单元测试（使用临时 users.db，不污染真实数据）"""
import sqlite3

import pytest

from config import Config
import core.auth as auth


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(Config, "USERS_DB_PATH", str(tmp_path / "users.db"))
    return tmp_path


# ── 密码哈希 ──
def test_hash_verify_roundtrip():
    h, salt = auth.hash_password("s3cret!")
    assert h and salt
    assert auth.verify_password("s3cret!", salt, h)
    assert not auth.verify_password("wrong", salt, h)


def test_hash_salt_randomness():
    h1, s1 = auth.hash_password("pw")
    h2, s2 = auth.hash_password("pw")
    assert s1 != s2 and h1 != h2  # 相同密码不同盐 → 不同哈希


# ── 注册 / 登录 ──
def test_register_and_login(db):
    user = auth.register_user("alice", "pass123")
    assert user["username"] == "alice" and user["id"] > 0

    assert auth.register_user("alice", "other") is None  # 用户名唯一

    logged = auth.login_user("alice", "pass123")
    assert logged and logged["id"] == user["id"]

    assert auth.login_user("alice", "bad-password") is None
    assert auth.login_user("nobody", "pass123") is None


# ── Token 生命周期 ──
def test_token_lifecycle(db):
    user = auth.register_user("bob", "pw")
    token = auth.create_token(user["id"])

    got = auth.get_user_by_token(token)
    assert got and got["id"] == user["id"]

    assert auth.get_user_by_token("bad-token") is None
    assert auth.get_user_by_token("") is None

    auth.revoke_token(token)
    assert auth.get_user_by_token(token) is None


def test_token_expiry(db):
    user = auth.register_user("carol", "pw")
    token = auth.create_token(user["id"])

    # 把 token 时间改到 2000 年 → 必然过期（避免 Windows mktime 对 1970 年的溢出）
    conn = sqlite3.connect(str(Config.USERS_DB_PATH))
    conn.execute("UPDATE tokens SET created_at = '2000-01-01 00:00:00' WHERE token = ?", (token,))
    conn.commit()
    conn.close()

    assert auth.get_user_by_token(token) is None


# ── 会话持久化 ──
def test_conversation_crud_and_ownership(db):
    user = auth.register_user("dave", "pw")
    other = auth.register_user("eve", "pw")

    cid = auth.create_conversation(user["id"], domain="finance", title="测试会话")
    assert cid > 0

    auth.save_message(cid, "user", question="统计数量", sql="SELECT 1")
    auth.save_message(cid, "assistant", question="",
                      columns=["a"], rows=list(range(80)), row_count=80)

    msgs = auth.get_conversation_messages(cid, user["id"])
    assert len(msgs) == 2
    assert msgs[0]["sql"] == "SELECT 1"
    assert msgs[1]["columns"] == ["a"]
    assert len(msgs[1]["rows"]) == 50  # 结果只存前 50 行
    assert msgs[1]["row_count"] == 80

    convs = auth.list_conversations(user["id"])
    assert len(convs) == 1 and convs[0]["message_count"] == 2
    assert convs[0]["domain"] == "finance"

    # 归属校验：他人不可读、不可删
    assert auth.get_conversation_messages(cid, other["id"]) is None
    assert auth.delete_conversation(cid, other["id"]) is False

    assert auth.delete_conversation(cid, user["id"]) is True
    assert auth.get_conversation_messages(cid, user["id"]) is None


def test_conversation_limit(db):
    """超过会话上限时淘汰最旧会话"""
    user = auth.register_user("frank", "pw")
    limit = Config.MAX_CONVERSATIONS_PER_USER
    for i in range(limit + 3):
        auth.create_conversation(user["id"], title=f"会话{i}")
    convs = auth.list_conversations(user["id"])
    assert len(convs) == limit


def test_list_conversations_pagination(db):
    """会话列表分页（limit/offset）"""
    user = auth.register_user("grant", "pw")
    for i in range(5):
        auth.create_conversation(user["id"], title=f"分页会话{i}")

    page1 = auth.list_conversations(user["id"], limit=2, offset=0)
    assert len(page1) == 2
    page2 = auth.list_conversations(user["id"], limit=2, offset=2)
    assert len(page2) == 2
    page3 = auth.list_conversations(user["id"], limit=2, offset=4)
    assert len(page3) == 1

    # 无重叠、总数一致
    ids = [c["id"] for c in page1 + page2 + page3]
    assert len(set(ids)) == 5
    # 按更新时间倒序（最新在前）
    assert auth.list_conversations(user["id"], limit=1, offset=0)[0]["title"] == "分页会话4"


def test_get_conversation_messages_absent(db):
    user = auth.register_user("grace", "pw")
    assert auth.get_conversation_messages(9999, user["id"]) is None
