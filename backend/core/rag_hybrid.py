"""
RAG 混合检索（BM25 + Cosine embedding via RRF）

设计：
- BM25 索引在 build_rag_index.py 末尾一次性构建并 pickle
- 查询时：cosine top-N + bm25 top-N → reciprocal_rank_fusion → top-M
- 与 rag.search_similar_* 协同：原 cosine 检索结果与 BM25 检索结果融合，
  原公共 API 签名保持不变

依赖：jieba（分词）+ rank_bm25.BM25Okapi
"""
import logging
import pickle
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# BM25 pickle 缓存目录（与 ChromaDB 同级）
_BM25_DIR = Path(__file__).parent.parent / "data" / "rag_index"


def tokenize(text: str) -> list[str]:
    """
    中文友好的分词：jieba 优先；缺失时回退到字符 bigram
    （保证无 jieba 的部署不崩）
    """
    text = (text or "").strip()
    if not text:
        return []
    try:
        import jieba
        # jieba.cut 是 generator；过滤空白
        return [t for t in jieba.cut_for_search(text) if t.strip()]
    except Exception:
        # 回退：字符 bigram（与 core/text2sql._char_bigrams 一致思路）
        toks = []
        for ch in text:
            toks.append(ch)
        # 额外加 bigram 缓解单字粒度过细
        for i in range(len(text) - 1):
            toks.append(text[i:i + 2])
        return toks


class BM25Index:
    """
    简单 BM25 索引包装：
    - 构造时传入 corpus_ids 与对应的 tokenized 文档
    - query 返回 [(id, bm25_score), ...] 排序后的列表
    """

    def __init__(self, corpus_ids: list[str], tokenized_corpus: list[list[str]]):
        if len(corpus_ids) != len(tokenized_corpus):
            raise ValueError("corpus_ids 与 tokenized_corpus 长度不一致")
        self.corpus_ids = corpus_ids
        if not corpus_ids:
            # 空语料直接降级（BM25Okapi 对空 corpus 会 ZeroDivision）
            self._bm25 = None
            return
        try:
            from rank_bm25 import BM25Okapi
            self._bm25 = BM25Okapi(tokenized_corpus)
        except ImportError:
            logger.warning("rank_bm25 未安装；BM25Index 退化为空（仅返回空列表）")
            self._bm25 = None

    def query(self, query_tokens: list[str], top_k: int = 30) -> list[tuple[str, float]]:
        if self._bm25 is None or not self.corpus_ids:
            return []
        scores = self._bm25.get_scores(query_tokens)
        # 排序取 top_k
        pairs = list(zip(self.corpus_ids, scores))
        pairs.sort(key=lambda x: x[1], reverse=True)
        # 过滤 0 分
        pairs = [(i, s) for i, s in pairs if s > 0]
        return pairs[:top_k]


def build_bm25_index(records: list[dict], id_key: str = "id",
                     text_key: str = "text") -> BM25Index:
    """
    从 {id, text} 列表构建 BM25Index
    """
    corpus_ids = [str(r[id_key]) for r in records]
    tokenized = [tokenize(str(r[text_key])) for r in records]
    return BM25Index(corpus_ids, tokenized)


def save_bm25_index(index: BM25Index, path: Path) -> None:
    """pickle 到磁盘"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as f:
        pickle.dump({
            "corpus_ids": index.corpus_ids,
            "tokenized_corpus": [tokenize(t) for t in []],  # 占位；真实序列化见下
        }, f)


def save_bm25_corpus(corpus_ids: list[str], texts: list[str], path: Path) -> None:
    """
    把 (id, raw_text) 一并存盘——pickle 时 tokenized_corpus 一起序列化，
    避免下游重新分词（jieba 行为可能升级）
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tokenized = [tokenize(t) for t in texts]
    with path.open("wb") as f:
        pickle.dump({"corpus_ids": corpus_ids, "tokenized_corpus": tokenized}, f)


def load_bm25_index(path: Path) -> Optional[BM25Index]:
    """从 pickle 恢复；失败返回 None（graceful degrade）"""
    if not path.exists():
        return None
    try:
        with path.open("rb") as f:
            data = pickle.load(f)
        return BM25Index(data["corpus_ids"], data["tokenized_corpus"])
    except Exception as e:
        logger.warning("加载 BM25 索引失败 (%s): %s", path, e)
        return None


# ── Reciprocal Rank Fusion ────────────────────────────────────────────────

def reciprocal_rank_fusion(
    *rankings: list[tuple[str, float]],
    k: int = 60,
) -> list[tuple[str, float]]:
    """
    经典 RRF: fused_score(id) = Σ 1 / (k + rank_i)
    多 ranking 列表融合；同一 id 出现在多列表中得分累加。
    """
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, (doc_id, _score) in enumerate(ranking, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda x: x[1], reverse=True)


# ── 混合检索 ──────────────────────────────────────────────────────────────

def hybrid_search_sync(
    *,
    query: str,
    cosine_results: list[dict],
    bm25_index: Optional[BM25Index],
    cosine_id_map: Optional[dict[str, dict]] = None,
    fused_top_k: int = 20,
    rrf_k: int = 60,
) -> list[dict]:
    """
    把 cosine top-N 与 BM25 top-N 融合成 top-M
    Args:
        query: 原始查询（已含 augmented 信号）
        cosine_results: rag.search_* 的输出 [{id|question, score, ...}, ...]
        bm25_index: BM25Index（来自 pickle）
        cosine_id_map: cosine_results 的 id → 整条记录的映射（无则按列表自身）
        fused_top_k: 返回数量

    Returns: 排序后的 [{..., "score": float}, ...]
    """
    # cosine ranking: 按 score 降序
    cos_pairs: list[tuple[str, float]] = []
    for i, r in enumerate(cosine_results):
        rid = str(r.get("id") or r.get("qid") or r.get("question") or i)
        cos_pairs.append((rid, float(r.get("score", 0.0))))

    # bm25 ranking
    bm_pairs: list[tuple[str, float]] = []
    if bm25_index is not None:
        toks = tokenize(query)
        bm_pairs = bm25_index.query(toks, top_k=len(bm25_index.corpus_ids))

    # RRF 融合
    fused = reciprocal_rank_fusion(cos_pairs, bm_pairs, k=rrf_k)
    if not fused:
        return cosine_results[:fused_top_k]

    # 把融合后的分数合并回原始记录
    by_id: dict[str, dict] = {}
    if cosine_id_map:
        by_id.update(cosine_id_map)
    for r in cosine_results:
        rid = str(r.get("id") or r.get("qid") or r.get("question") or "")
        if rid and rid not in by_id:
            by_id[rid] = r

    out = []
    for rid, fused_score in fused[:fused_top_k]:
        rec = by_id.get(rid)
        if rec is None:
            # BM25 独有但 cosine 未召回：BM25 索引只存 (id, 分词)，无完整记录可回填，
            # 跳过以免产出缺 task/qid、question=原始 id 的幽灵条目。
            continue
        out.append({**rec, "score": round(fused_score, 4)})
    return out


# ── 文件路径助手 ──────────────────────────────────────────────────────────

def bm25_path(collection: str) -> Path:
    return _BM25_DIR / f"bm25_{collection}.pkl"


def is_hybrid_ready(collection: str) -> bool:
    return bm25_path(collection).exists()