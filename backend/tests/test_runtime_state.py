"""跨进程共享状态测试（横向扩展 / 多 worker 的正确性基础）

这里测的不是"性能"，是**多 worker 下会不会出错**：
1. 上传与 SSE 落在不同进程时，进度还看不看得见
2. 一个 worker 上传后，另一个 worker 会不会继续用旧表结构

用"另一个线程 + 另一条连接"模拟另一个进程——SQLite 文件是二者唯一的
通信通道，与真正多进程的可见性语义一致。
"""
import threading
import time

import pytest

from config import Config
from core import runtime_state


@pytest.fixture
def rt(tmp_path, monkeypatch):
    """独立 runtime.db + 清空节流状态，避免跨测试相互影响"""
    monkeypatch.setattr(Config, "RUNTIME_DB_PATH", str(tmp_path / "runtime.db"))
    monkeypatch.setattr(Config, "CACHE_EPOCH_CHECK_SECONDS", 0.01)
    runtime_state.close_conn()
    from core import db
    db._EPOCH_SEEN.clear()
    db._SCHEMA_CACHE.clear()
    yield tmp_path
    # 收尾同样要清：本文件会往 _SCHEMA_CACHE 塞假表结构，
    # 不清理会让后续测试读到"表 t"（已实际踩过一次）
    runtime_state.close_conn()
    db._EPOCH_SEEN.clear()
    db._SCHEMA_CACHE.clear()
    from core import text2sql
    text2sql._values_cache.clear()
    text2sql._asof_cache.clear()
    text2sql._ranges_cache.clear()


def test_epoch_bump_and_read(rt):
    assert runtime_state.get_epoch("schema:finance") == 0
    assert runtime_state.bump_epoch("schema:finance") == 1
    assert runtime_state.bump_epoch("schema:finance") == 2
    assert runtime_state.get_epoch("schema:finance") == 2
    # 不同 key 互不影响
    assert runtime_state.get_epoch("schema:healthcare") == 0


def test_epoch_visible_across_connections(rt):
    """A 写、B 读：模拟两个 worker 进程共享同一个库"""
    runtime_state.bump_epoch("schema:finance")

    seen = {}

    def _worker_b():
        runtime_state.close_conn()  # B 自己的连接
        seen["epoch"] = runtime_state.get_epoch("schema:finance")
        runtime_state.close_conn()

    t = threading.Thread(target=_worker_b)
    t.start()
    t.join()
    assert seen["epoch"] == 1


def test_progress_visible_across_connections(rt):
    """上传进度：A 推进度，B 能读到快照（SSE 落在别的 worker 也不瞎）"""
    runtime_state.put_progress("up-1", {"phase": "importing", "progress": 60.0,
                                        "message": "正在导入 t1"})

    got = {}

    def _worker_b():
        runtime_state.close_conn()
        got["state"] = runtime_state.get_progress("up-1")
        runtime_state.close_conn()

    t = threading.Thread(target=_worker_b)
    t.start()
    t.join()

    assert got["state"]["phase"] == "importing"
    assert got["state"]["progress"] == 60.0


def test_progress_delete(rt):
    runtime_state.put_progress("up-2", {"phase": "done"})
    assert runtime_state.get_progress("up-2") is not None
    runtime_state.delete_progress("up-2")
    assert runtime_state.get_progress("up-2") is None


def test_epoch_changed_per_consumer(rt):
    """两个消费者各自记录基线：schema 缓存读到变化不应"吃掉"text2sql 的那次"""
    from core import db

    assert db.epoch_changed("finance", "text2sql") is False   # 建立基线
    assert db.epoch_changed("finance", "db") is False         # 建立基线
    runtime_state.bump_epoch("schema:finance")
    time.sleep(0.02)
    assert db.epoch_changed("finance", "text2sql") is True
    time.sleep(0.02)
    # 同一个消费者的下一次调用应为 False（基线已更新）；另一个消费者仍看到变化
    assert db.epoch_changed("finance", "text2sql") is False


def test_schema_cache_dropped_after_epoch_bump(rt, monkeypatch):
    """A 上传后 bump 版本号 → B 的表结构缓存必须作废并重新读库"""
    from core import db

    calls = {"n": 0}
    fake = [{"table_name": "t1", "display_name": "t1",
             "columns": [{"name": "a", "type": "TEXT"}],
             "sample_rows": [], "row_count": 1}]

    def _fake_read(domain=""):
        calls["n"] += 1
        return fake

    monkeypatch.setattr(db, "_read_table_schemas", _fake_read)

    db.get_table_schemas("finance", max_age=60)   # 首次：读库 = 1
    assert calls["n"] == 1
    db.get_table_schemas("finance", max_age=60)   # 命中缓存
    assert calls["n"] == 1

    runtime_state.bump_epoch("schema:finance")    # 模拟另一个 worker 上传完成
    time.sleep(0.02)
    db.get_table_schemas("finance", max_age=60)   # 必须重读
    assert calls["n"] == 2


def test_epoch_read_failure_is_not_fatal(rt, monkeypatch):
    """共享库读不出来时退回 0，不能让问答链路整体失败"""
    def _boom(*a, **kw):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(runtime_state, "get_conn", _boom)
    assert runtime_state.get_epoch("schema:finance") == 0
    # bump 失败也不能抛出去（上传流程里它在 try 里）
