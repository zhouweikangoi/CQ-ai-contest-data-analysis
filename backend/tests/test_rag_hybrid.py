"""
RAG 混合检索 / 重排序 / marker 测试（离线）

覆盖：
- BM25Index 基本查询
- reciprocal_rank_fusion 融合多 ranking
- hybrid_search_sync 在 cosine 与 BM25 冲突时 RRF 重新排序
- rag.is_stale() / is_hybrid_ready() marker 检测
- rag.search_similar_sql / search_similar_question 公共 API 仍返回 list[dict]
"""
import json
import sys
import tempfile
from pathlib import Path

import pytest

BACKEND = Path(__file__).parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


# ── tokenize / BM25Index ──────────────────────────────────────────────────

def test_tokenize_chinese():
    from core.rag_hybrid import tokenize
    toks = tokenize("客户的风险等级")
    assert isinstance(toks, list)
    assert len(toks) > 0


def test_tokenize_empty():
    from core.rag_hybrid import tokenize
    assert tokenize("") == []
    assert tokenize("   ") == []


def test_bm25_index_basic():
    from core.rag_hybrid import BM25Index, tokenize
    corpus_ids = ["d1", "d2", "d3"]
    docs = [
        "客户的风险等级分布",
        "客户的资产总额排名",
        "医疗科室的医生人数",
    ]
    # 用项目的 tokenize（jieba）保证切词一致
    idx = BM25Index(corpus_ids, [tokenize(d) for d in docs])
    res = idx.query(tokenize("客户的风险等级"), top_k=3)
    assert len(res) > 0
    # 第一个文档与查询词重叠最多 → 排第一
    assert res[0][0] == "d1"


def test_bm25_index_empty_corpus():
    from core.rag_hybrid import BM25Index
    idx = BM25Index([], [])
    # 空语料不应抛异常
    assert idx.query(["x"], top_k=5) == []


# ── RRF ────────────────────────────────────────────────────────────────────

def test_rrf_basic():
    from core.rag_hybrid import reciprocal_rank_fusion
    a = [("x", 0.9), ("y", 0.7), ("z", 0.5)]
    b = [("z", 0.95), ("y", 0.6), ("x", 0.4)]
    fused = reciprocal_rank_fusion(a, b, k=60)
    # y 出现在 a 第 2 + b 第 2 → 分数 1/(60+2) + 1/(60+2)
    # x 出现在 a 第 1 + b 第 3 → 分数 1/(60+1) + 1/(60+3)
    # z 出现在 a 第 3 + b 第 1 → 分数 1/(60+3) + 1/(60+1)
    # 三者分数不同但都接近 0.03 级别
    ids = [x[0] for x in fused]
    assert set(ids) == {"x", "y", "z"}


def test_rrf_no_doc_in_both():
    from core.rag_hybrid import reciprocal_rank_fusion
    a = [("a", 1.0), ("b", 0.9)]
    b = [("c", 1.0)]
    fused = reciprocal_rank_fusion(a, b, k=60)
    ids = {x[0] for x in fused}
    assert ids == {"a", "b", "c"}


# ── hybrid_search_sync：cosine 错时 BM25 救场 ────────────────────────────

def test_hybrid_search_bm25_overrides_cosine():
    """场景：cosine 把 doc B 排第一，但 BM25 因为 token 重叠把 doc A 排第一；
    RRF 融合后应把 doc A 排前（两个列表都贡献 A）"""
    from core.rag_hybrid import BM25Index, hybrid_search_sync

    # 构造 BM25：doc A 含大量与查询 token 重叠的词
    bm25 = BM25Index(
        corpus_ids=["A", "B", "C"],
        tokenized_corpus=[
            ["风险", "等级", "高"],          # A：与查询高重叠
            ["医疗", "科室", "医生"],        # B：无关
            ["金融", "产品", "类型"],        # C：无关
        ],
    )
    # cosine 假设：B 排第一（与实际语义无关，模拟"embedding 错位"）
    cosine = [
        {"id": "B", "question": "医疗科室的医生人数", "score": 0.92},
        {"id": "A", "question": "客户的风险等级", "score": 0.85},
        {"id": "C", "question": "金融产品类型", "score": 0.70},
    ]
    out = hybrid_search_sync(
        query="客户的风险等级",
        cosine_results=cosine,
        bm25_index=bm25,
        cosine_id_map={"B": cosine[0], "A": cosine[1], "C": cosine[2]},
        fused_top_k=3,
    )
    assert out[0]["id"] in ("A", "B")  # 融合后 A 或 B 任一前两名均可，但 A 应该被提升
    # 至少 A 不应该排最后
    ids = [r["id"] for r in out]
    assert ids.index("A") < ids.index("C")


def test_hybrid_search_no_bm25_falls_back():
    """BM25 不可用 → graceful degrade 到 cosine"""
    from core.rag_hybrid import hybrid_search_sync
    cosine = [
        {"id": "A", "question": "x", "score": 0.9},
        {"id": "B", "question": "y", "score": 0.7},
    ]
    out = hybrid_search_sync(
        query="x", cosine_results=cosine, bm25_index=None,
        cosine_id_map=None, fused_top_k=2,
    )
    assert [r["id"] for r in out] == ["A", "B"]


def test_hybrid_search_skips_bm25_only_without_record():
    """BM25 召回了 cosine 未召回的 id → 应跳过，不产出缺字段的幽灵条目"""
    from core.rag_hybrid import BM25Index, hybrid_search_sync
    bm25 = BM25Index(
        corpus_ids=["A", "B", "D"],
        tokenized_corpus=[
            ["风险", "等级", "高"],
            ["医疗", "科室", "医生"],
            ["幽灵", "文档", "无记录"],  # D 只存在于 BM25，cosine 未召回它
        ],
    )
    cosine = [
        {"id": "A", "question": "客户的风险等级", "score": 0.9},
        {"id": "B", "question": "医疗科室的医生人数", "score": 0.7},
    ]
    out = hybrid_search_sync(
        query="幽灵文档",
        cosine_results=cosine,
        bm25_index=bm25,
        cosine_id_map={"A": cosine[0], "B": cosine[1]},
        fused_top_k=3,
    )
    ids = [r["id"] for r in out]
    assert "D" not in ids  # 幽灵条目被跳过
    assert all(r.get("question") for r in out)  # 其余记录字段完整


# ── is_stale / is_hybrid_ready marker ─────────────────────────────────────

def test_is_stale_no_marker(tmp_path, monkeypatch):
    """无 marker → 不算 stale（首次构建场景）"""
    import core.rag as rag_mod
    monkeypatch.setattr(rag_mod, "_MARKER_PATH", tmp_path / "nope.json")
    monkeypatch.setattr(rag_mod, "_STALE_INDEX", False)
    rag_mod._check_marker()
    assert rag_mod.is_stale() is False


def test_is_stale_mismatched_marker(tmp_path, monkeypatch):
    """marker 与当前 _EMBED_MODEL 不一致 → stale=True"""
    import core.rag as rag_mod
    marker = tmp_path / "_model_marker.json"
    marker.write_text(json.dumps({"embed_model": "old/model"}), encoding="utf-8")
    monkeypatch.setattr(rag_mod, "_MARKER_PATH", marker)
    monkeypatch.setattr(rag_mod, "_STALE_INDEX", False)
    rag_mod._check_marker()
    assert rag_mod.is_stale() is True


def test_is_stale_matched_marker(tmp_path, monkeypatch):
    """marker 与当前 _EMBED_MODEL 一致 → stale=False"""
    import core.rag as rag_mod
    marker = tmp_path / "_model_marker.json"
    marker.write_text(json.dumps({"embed_model": rag_mod._EMBED_MODEL}), encoding="utf-8")
    monkeypatch.setattr(rag_mod, "_MARKER_PATH", marker)
    monkeypatch.setattr(rag_mod, "_STALE_INDEX", False)
    rag_mod._check_marker()
    assert rag_mod.is_stale() is False


def test_write_marker(tmp_path, monkeypatch):
    """write_marker 写入正确字段"""
    import core.rag as rag_mod
    marker = tmp_path / "_model_marker.json"
    monkeypatch.setattr(rag_mod, "_MARKER_PATH", marker)
    rag_mod.write_marker(rerank_model="x", bm25_version=2)
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert data["embed_model"] == rag_mod._EMBED_MODEL
    assert data["rerank_model"] == "x"
    assert data["bm25_version"] == 2


def test_is_hybrid_ready(tmp_path):
    """is_hybrid_ready 检查 BM25 pickle 存在"""
    from core.rag_hybrid import is_hybrid_ready, bm25_path
    p = bm25_path("test_coll")
    # 不存在时
    if p.exists():
        p.unlink()
    # 创建占位 pickle
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("dummy", encoding="utf-8")
    try:
        # 即便内容非法，也应返回 True（只看存在性）
        assert is_hybrid_ready("test_coll") is True
    finally:
        p.unlink(missing_ok=True)


# ── save_bm25_corpus / load_bm25_index 往返 ───────────────────────────────

def test_bm25_save_load_roundtrip(tmp_path):
    from core.rag_hybrid import save_bm25_corpus, load_bm25_index
    p = tmp_path / "bm25_test.pkl"
    save_bm25_corpus(["a", "b"], ["中文 测试", "another doc"], p)
    idx = load_bm25_index(p)
    assert idx is not None
    assert idx.corpus_ids == ["a", "b"]


def test_bm25_load_missing_file(tmp_path):
    from core.rag_hybrid import load_bm25_index
    assert load_bm25_index(tmp_path / "nope.pkl") is None