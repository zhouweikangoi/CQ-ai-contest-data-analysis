"""
RAG 健康自检单测（防"升级了但静默失效"）。

背景（真实踩坑）：embedding 换成 bge-m3(1024 维) 但索引还是旧模型 512 维、
BM25 索引文件从未生成、reranker 模型未下载——三者都会**静默降级**
（检索异常被 try/except 吞成空串），线上完全看不出"升级没生效"。
health_snapshot() 把这三件事显式暴露出来。
"""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from core import rag  # noqa: E402


def _fake_index(tmp_path: Path, dims: dict) -> Path:
    """造一个只含 collections(name, dimension) 的 chroma.sqlite3（不依赖 chromadb）"""
    idx = tmp_path / "rag_index"
    idx.mkdir()
    conn = sqlite3.connect(str(idx / "chroma.sqlite3"))
    conn.execute("CREATE TABLE collections (name TEXT, dimension INTEGER)")
    conn.executemany("INSERT INTO collections VALUES (?, ?)", list(dims.items()))
    conn.commit()
    conn.close()
    return idx


def _no_rerank_noise(monkeypatch):
    """固定重排状态，避免单测受本机模型缓存影响"""
    monkeypatch.setattr(rag, "_rerank_status",
                        lambda: {"model": "BAAI/bge-reranker-base", "status": "cached"})


def test_health_flags_dim_mismatch(tmp_path, monkeypatch):
    """索引 512 维 + 模型 bge-m3(1024 维) → 不健康，且给出重建命令（本次真实故障）"""
    monkeypatch.setattr(rag, "_INDEX_DIR", _fake_index(tmp_path, {
        rag.COLL_TABLE_QA: 512, rag.COLL_SQL_FEWSHOT: 512}))
    monkeypatch.setattr(rag, "_EMBED_MODEL", "BAAI/bge-m3")
    monkeypatch.setattr(rag, "is_hybrid_ready", lambda coll="": True)
    _no_rerank_noise(monkeypatch)

    snap = rag.health_snapshot()
    assert snap["expected_dim"] == 1024
    assert all(v["dim_ok"] is False for v in snap["collections"].values())
    assert snap["healthy"] is False
    assert any("build_rag_index" in p for p in snap["problems"])


def test_health_ok_when_dims_and_bm25_match(tmp_path, monkeypatch):
    """索引维度与模型一致 + BM25 就绪 → healthy"""
    monkeypatch.setattr(rag, "_INDEX_DIR", _fake_index(tmp_path, {
        rag.COLL_TABLE_QA: 512, rag.COLL_SQL_FEWSHOT: 512}))
    monkeypatch.setattr(rag, "_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")
    monkeypatch.setattr(rag, "is_hybrid_ready", lambda coll="": True)
    _no_rerank_noise(monkeypatch)

    snap = rag.health_snapshot()
    assert all(v["dim_ok"] is True for v in snap["collections"].values())
    assert snap["healthy"] is True
    assert snap["problems"] == []


def test_health_reports_missing_bm25(tmp_path, monkeypatch):
    """BM25 索引缺失 → 报问题（本次真实踩坑：混合检索静默退化为纯向量）"""
    monkeypatch.setattr(rag, "_INDEX_DIR", _fake_index(tmp_path, {
        rag.COLL_TABLE_QA: 512, rag.COLL_SQL_FEWSHOT: 512}))
    monkeypatch.setattr(rag, "_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")
    monkeypatch.setattr(rag, "is_hybrid_ready", lambda coll="": False)
    _no_rerank_noise(monkeypatch)

    snap = rag.health_snapshot()
    assert snap["healthy"] is False
    assert any("BM25" in p for p in snap["problems"])


def test_health_reports_uncached_rerank(tmp_path, monkeypatch):
    """重排模型未缓存 → 提示（首次会联网下载，失败则本进程静默关闭重排）"""
    monkeypatch.setattr(rag, "_INDEX_DIR", _fake_index(tmp_path, {
        rag.COLL_TABLE_QA: 512, rag.COLL_SQL_FEWSHOT: 512}))
    monkeypatch.setattr(rag, "_EMBED_MODEL", "BAAI/bge-small-zh-v1.5")
    monkeypatch.setattr(rag, "is_hybrid_ready", lambda coll="": True)
    monkeypatch.setattr(rag, "_rerank_status",
                        lambda: {"model": "BAAI/bge-reranker-base", "status": "not_cached"})
    from config import Config
    monkeypatch.setattr(Config, "RERANK_ENABLED", True)

    snap = rag.health_snapshot()
    assert any("未缓存" in p for p in snap["problems"])


def test_health_unknown_model_not_false_alarm(tmp_path, monkeypatch):
    """未登记维度的模型：dim_ok 记 None（不误报不一致），但提示无法校验"""
    monkeypatch.setattr(rag, "_INDEX_DIR", _fake_index(tmp_path, {
        rag.COLL_TABLE_QA: 512, rag.COLL_SQL_FEWSHOT: 512}))
    monkeypatch.setattr(rag, "_EMBED_MODEL", "someone/unknown-model")
    monkeypatch.setattr(rag, "is_hybrid_ready", lambda coll="": True)
    _no_rerank_noise(monkeypatch)

    snap = rag.health_snapshot()
    assert snap["expected_dim"] is None
    assert all(v["dim_ok"] is None for v in snap["collections"].values())
    assert any("未登记维度" in p for p in snap["problems"])


def test_health_missing_index_dir(tmp_path, monkeypatch):
    """索引目录不存在（全新环境）→ 不抛异常，index_dim=None"""
    monkeypatch.setattr(rag, "_INDEX_DIR", tmp_path / "not_built")
    monkeypatch.setattr(rag, "_EMBED_MODEL", "BAAI/bge-m3")
    monkeypatch.setattr(rag, "is_hybrid_ready", lambda coll="": False)
    _no_rerank_noise(monkeypatch)

    snap = rag.health_snapshot()
    assert all(v["index_dim"] is None for v in snap["collections"].values())
    assert snap["healthy"] is False
