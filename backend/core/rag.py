"""
RAG 向量检索模块 — 基于 ChromaDB + sentence-transformers

两个 collection：
1. table_qa_questions  — 787 道非结构化题目（语义匹配替代 bigram）
2. sql_few_shot         — 高质量 question-SQL 对（动态 few-shot 注入）

设计原则：
- 懒加载：首次使用时才初始化 embedding 模型和 collection
- 异步化：embedding 推理在线程池执行（to_thread），不阻塞 FastAPI 事件循环
  （此前同步推理在 async 端点内直接调用，首次加载 ~75s 会卡死整个服务）
- 并发保护：模型加载加锁，防止多请求竞争重复加载
- 降级：模型加载失败时回退到 bigram 字符串匹配
- 持久化：索引存储在 backend/data/rag_index/；运行时成功的 question-SQL
  对持续写入 sql_few_shot（越用越准），重启无需重建
- 预热：应用启动后后台线程预加载模型，首次提问不等待

Phase 2 升级：
- Embedding 模型切换到 BAAI/bge-m3（1024 维，更好的中文召回）
- 检索链路：cosine top-N → BM25 RRF 融合 → cross-encoder 重排 → top-K
- 模型版本标记 _model_marker.json：切换模型后必须重建索引
- 公共 API 签名保持不变
"""
import asyncio
import json
import logging
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# 索引持久化目录
_INDEX_DIR = Path(__file__).parent.parent / "data" / "rag_index"

# Embedding 模型名（Phase 2：升级为 bge-m3，更好的中文召回；1024 维）
# 模型已缓存在本地（~/.cache/huggingface），启动/查询不需要联网下载。
# 若确需重新下载：**不要设 HF_ENDPOINT=hf-mirror**（实测其对 HEAD 请求返回 307
# 跳转到不可达的 huggingface.co，huggingface_hub 会下载失败），直接走系统代理即可。
# 注意：切换模型后必须重建索引（维度不兼容）；由 _model_marker.json 检测
_EMBED_MODEL = "BAAI/bge-m3"

# Collection 名称
COLL_TABLE_QA = "table_qa_questions"
COLL_SQL_FEWSHOT = "sql_few_shot"

# 全局单例（+ 加载锁：防并发重复加载/初始化）
_model = None
_client = None
_model_lock = threading.Lock()
_client_lock = threading.Lock()

# 模型版本标记文件（用于检测索引是否需要重建）
_MARKER_PATH = _INDEX_DIR / "_model_marker.json"
_STALE_INDEX = False  # 索引与当前 _EMBED_MODEL 不一致时为 True

# BM25 索引缓存（collection → BM25Index）；懒加载
_BM25_CACHE: dict[str, object] = {}


def _get_model():
    """懒加载 embedding 模型（带锁，防并发重复加载）"""
    global _model
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        try:
            from sentence_transformers import SentenceTransformer
            # 本地缓存优先：SentenceTransformer 默认会先联网问 HuggingFace Hub
            # 对比版本（国内直连 HF 慢+重试，实测 26~70s），而模型早已缓存在
            # ~/.cache/huggingface；local_files_only 直接读缓存只要 0.2s。
            import time as _t
            _t0 = _t.time()
            try:
                _model = SentenceTransformer(_EMBED_MODEL, local_files_only=True)
                logger.info("RAG embedding model loaded (local cache): %s in %.1fs",
                            _EMBED_MODEL, _t.time() - _t0)
            except Exception as _local_err:
                logger.warning("本地无 %s 缓存(%s)，回退联网下载（首次较慢）",
                               _EMBED_MODEL, str(_local_err)[:80])
                _model = SentenceTransformer(_EMBED_MODEL)
                logger.info("RAG embedding model loaded (downloaded): %s in %.1fs",
                            _EMBED_MODEL, _t.time() - _t0)
        except Exception as e:
            logger.warning("Failed to load embedding model: %s", e)
            _model = None
    return _model


def _get_client():
    """懒加载 ChromaDB 客户端（持久化到磁盘，带锁）"""
    global _client
    if _client is not None:
        return _client
    with _client_lock:
        if _client is not None:
            return _client
        try:
            import chromadb
            _INDEX_DIR.mkdir(parents=True, exist_ok=True)
            _client = chromadb.PersistentClient(path=str(_INDEX_DIR))
            logger.info("ChromaDB initialized at %s", _INDEX_DIR)
        except Exception as e:
            logger.warning("Failed to init ChromaDB: %s", e)
            _client = None
    return _client


def _embed_sync(texts: list[str]) -> list[list[float]]:
    """文本 -> 向量（同步实现，运行在线程池中）"""
    model = _get_model()
    if model is None:
        raise RuntimeError("Embedding model not available")
    embeddings = model.encode(texts, show_progress_bar=False, normalize_embeddings=True)
    return embeddings.tolist()


async def _embed(texts: list[str]) -> list[list[float]]:
    """文本 -> 向量（异步：推理放线程池，不阻塞事件循环）"""
    return await asyncio.to_thread(_embed_sync, texts)


def warmup() -> None:
    """预热：后台线程加载 embedding 模型（应用启动后调用，不阻塞启动）"""
    def _load():
        try:
            _get_model()
            _get_client()
            _check_marker()
            # Phase 2：顺便预热 reranker
            try:
                from core import rag_rerank
                rag_rerank.warmup_reranker()
            except Exception:
                pass
            logger.info("RAG warmup done: model + chroma ready")
        except Exception as e:
            logger.warning("RAG warmup failed: %s", e)
    threading.Thread(target=_load, daemon=True, name="rag-warmup").start()


def _check_marker() -> None:
    """
    检测 _model_marker.json 是否与当前 _EMBED_MODEL 一致。
    不一致 → _STALE_INDEX=True，日志告警。
    无 marker → 首次构建，不报警（兼容空目录启动）。
    """
    global _STALE_INDEX
    if not _MARKER_PATH.exists():
        _STALE_INDEX = False
        return
    try:
        data = json.loads(_MARKER_PATH.read_text(encoding="utf-8"))
        marked = data.get("embed_model", "")
        if marked and marked != _EMBED_MODEL:
            logger.warning(
                "RAG 索引标记的 embedding 模型 (%s) 与当前配置 (%s) 不一致；"
                "查询结果可能不正确，请运行 `python scripts/build_rag_index.py --force` 重建",
                marked, _EMBED_MODEL,
            )
            _STALE_INDEX = True
        else:
            _STALE_INDEX = False
    except Exception as e:
        logger.warning("读取 RAG marker 失败: %s", e)


def is_stale() -> bool:
    """索引 embedding 与当前配置不一致 → True"""
    return _STALE_INDEX


def write_marker(rerank_model: str = "", bm25_version: int = 1) -> None:
    """build_rag_index.py 末尾调用：写入 marker"""
    try:
        _MARKER_PATH.parent.mkdir(parents=True, exist_ok=True)
        _MARKER_PATH.write_text(json.dumps({
            "embed_model": _EMBED_MODEL,
            "rerank_model": rerank_model,
            "bm25_version": bm25_version,
            "built_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%S"),
        }, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        logger.warning("写入 RAG marker 失败: %s", e)


def is_hybrid_ready(collection: str = COLL_SQL_FEWSHOT) -> bool:
    """BM25 索引 pickle 是否存在"""
    try:
        from core.rag_hybrid import bm25_path
        return bm25_path(collection).exists()
    except Exception:
        return False


def _get_bm25(collection: str):
    """懒加载 BM25Index（缓存）；不可用返回 None（graceful degrade）"""
    if collection in _BM25_CACHE:
        return _BM25_CACHE[collection]
    try:
        from core.rag_hybrid import load_bm25_index, bm25_path
        idx = load_bm25_index(bm25_path(collection))
        _BM25_CACHE[collection] = idx  # 即便 None 也缓存，避免反复尝试
        return idx
    except Exception:
        return None


# ─── 题目匹配 RAG ─────────────────────────────────────────────

def build_table_qa_index(questions_by_task: dict[str, list[dict]]) -> int:
    """
    构建题目匹配索引

    Args:
        questions_by_task: {task_name: [{"id": ..., "question": ...}, ...]}

    Returns: 索引的题目数量
    """
    client = _get_client()
    if client is None:
        return 0

    # 删除旧 collection 重建
    try:
        client.delete_collection(COLL_TABLE_QA)
    except Exception:
        pass

    coll = client.get_or_create_collection(
        COLL_TABLE_QA,
        metadata={"hnsw:space": "cosine"}
    )

    all_texts = []
    all_ids = []
    all_metadatas = []

    for task, questions in questions_by_task.items():
        for q in questions:
            qid = str(q.get("id", ""))
            text = str(q.get("question", ""))
            if not text or not qid:
                continue
            all_texts.append(text)
            all_ids.append(f"{task}_{qid}")
            all_metadatas.append({
                "task": task,
                "qid": qid,
                "question": text,
            })

    if not all_texts:
        return 0

    # 分批 embedding（每批 100 条，避免内存溢出）
    batch_size = 100
    for i in range(0, len(all_texts), batch_size):
        batch_texts = all_texts[i:i + batch_size]
        batch_ids = all_ids[i:i + batch_size]
        batch_metas = all_metadatas[i:i + batch_size]
        embeddings = _embed_sync(batch_texts)
        coll.add(
            ids=batch_ids,
            embeddings=embeddings,
            metadatas=batch_metas,
            documents=batch_texts,
        )

    count = coll.count()
    logger.info("Table QA index built: %d questions", count)
    return count


async def search_similar_question(question: str, top_k: int = 3) -> list[dict]:
    """
    语义检索最相似的题目

    Phase 2 升级链路：cosine top-N → BM25 RRF 融合 → cross-encoder 重排 → top-K
    公共签名不变；中间失败时 graceful degrade 到原始 cosine。

    Args:
        question: 用户问题
        top_k: 返回前 K 个

    Returns: [{"task": str, "qid": str, "question": str, "score": float}, ...]
    """
    client = _get_client()
    if client is None:
        return []

    try:
        coll = client.get_collection(COLL_TABLE_QA)
    except Exception:
        return []

    if coll.count() == 0:
        return []

    # 扩大 cosine 召回上限给融合留余地
    cosine_top_n = max(top_k * 5, 15)
    query_emb = (await _embed([question]))[0]
    results = coll.query(
        query_embeddings=[query_emb],
        n_results=cosine_top_n,
        include=["metadatas", "distances"],
    )

    matches: list[dict] = []
    if results and results["metadatas"]:
        for meta, dist in zip(results["metadatas"][0], results["distances"][0]):
            matches.append({
                "task": meta["task"],
                "qid": meta["qid"],
                "question": meta["question"],
                "id": f"{meta['task']}_{meta['qid']}",  # 给 BM25/融合用的稳定 id
                "score": round(1 - dist, 4),
            })

    # Phase 2：BM25 融合 + rerank（graceful degrade）
    matches = await _hybrid_then_rerank(question, matches, COLL_TABLE_QA, fused_top_k=top_k)
    return matches[:top_k]


def search_similar_question_sync(question: str, top_k: int = 3) -> list[dict]:
    """
    同步版题目检索（供非 async 上下文调用，如 bigram 匹配链）。

    模型未加载时返回空列表（调用方降级 bigram）；已预热时同步推理
    （~50-200ms），阻塞时间可接受。
    """
    if _model is None or _client is None:
        return []
    try:
        coll = _client.get_collection(COLL_TABLE_QA)
        if coll.count() == 0:
            return []
        query_emb = _embed_sync([question])[0]
        results = coll.query(
            query_embeddings=[query_emb],
            n_results=top_k,
            include=["metadatas", "distances"],
        )
        matches = []
        if results and results["metadatas"]:
            for meta, dist in zip(results["metadatas"][0], results["distances"][0]):
                matches.append({
                    "task": meta["task"],
                    "qid": meta["qid"],
                    "question": meta["question"],
                    "score": round(1 - dist, 4),
                })
        return matches
    except Exception:
        return []


# ─── SQL Few-shot RAG ─────────────────────────────────────────

def build_sql_fewshot_index(examples: list[dict]) -> int:
    """
    构建 SQL few-shot 示例索引

    Args:
        examples: [{"question": str, "sql": str, "domain": str}, ...]

    Returns: 索引的示例数量
    """
    client = _get_client()
    if client is None:
        return 0

    try:
        client.delete_collection(COLL_SQL_FEWSHOT)
    except Exception:
        pass

    coll = client.get_or_create_collection(
        COLL_SQL_FEWSHOT,
        metadata={"hnsw:space": "cosine"}
    )

    all_texts = []
    all_ids = []
    all_metadatas = []

    for i, ex in enumerate(examples):
        text = str(ex.get("question", ""))
        sql = str(ex.get("sql", ""))
        if not text or not sql:
            continue
        all_texts.append(text)
        all_ids.append(f"sql_ex_{i}")
        all_metadatas.append({
            "question": text,
            "sql": sql,
            "domain": ex.get("domain", ""),
        })

    if not all_texts:
        return 0

    batch_size = 100
    for i in range(0, len(all_texts), batch_size):
        batch_texts = all_texts[i:i + batch_size]
        batch_ids = all_ids[i:i + batch_size]
        batch_metas = all_metadatas[i:i + batch_size]
        embeddings = _embed_sync(batch_texts)
        coll.add(
            ids=batch_ids,
            embeddings=embeddings,
            metadatas=batch_metas,
            documents=batch_texts,
        )

    count = coll.count()
    logger.info("SQL few-shot index built: %d examples", count)
    return count


async def search_similar_sql(question: str, domain: str = "", top_k: int = 3) -> list[dict]:
    """
    语义检索最相似的 SQL 示例（用于 few-shot 注入）

    Phase 2 升级链路：cosine top-N → BM25 RRF 融合 → cross-encoder 重排 → top-K
    domain 过滤在 cosine 与 BM25 双侧均生效（避免跨域污染）。

    Args:
        question: 用户问题
        domain: 数据域（可选过滤）
        top_k: 返回前 K 个

    Returns: [{"question": str, "sql": str, "score": float}, ...]
    """
    client = _get_client()
    if client is None:
        return []

    try:
        coll = client.get_collection(COLL_SQL_FEWSHOT)
    except Exception:
        return []

    if coll.count() == 0:
        return []

    cosine_top_n = max(top_k * 5, 15)
    query_emb = (await _embed([question]))[0]

    # 如果有 domain 过滤，使用 where 条件
    where_filter = {"domain": domain} if domain else None

    results = coll.query(
        query_embeddings=[query_emb],
        n_results=cosine_top_n,
        include=["metadatas", "distances"],
        where=where_filter,
    )

    matches: list[dict] = []
    if results and results["metadatas"]:
        for meta, dist in zip(results["metadatas"][0], results["distances"][0]):
            # 用 question 作为 BM25/融合用的稳定 id（同一问题在不同检索中稳定）
            rid = meta.get("question", "")
            matches.append({
                "question": meta["question"],
                "sql": meta["sql"],
                "domain": meta.get("domain", ""),
                "id": rid,
                "score": round(1 - dist, 4),
            })

    # Phase 2：BM25 融合（仅同 domain 子集）+ rerank
    matches = await _hybrid_then_rerank(question, matches, COLL_SQL_FEWSHOT,
                                        fused_top_k=top_k, domain=domain)
    return matches[:top_k]


async def _hybrid_then_rerank(
    question: str,
    cosine_matches: list[dict],
    collection: str,
    *,
    fused_top_k: int = 5,
    domain: str = "",
) -> list[dict]:
    """
    串联：cosine matches → BM25 RRF → cross-encoder rerank
    任一阶段失败时 graceful degrade（沿用上一步结果）。
    """
    if not cosine_matches:
        return cosine_matches

    # BM25 融合
    fused = cosine_matches
    try:
        bm25 = _get_bm25(collection)
        if bm25 is not None and bm25.corpus_ids:
            from core.rag_hybrid import hybrid_search_sync
            # 构造 cosine_id_map（id → 整条记录）
            id_map = {m.get("id") or m.get("question", ""): m for m in cosine_matches}
            fused = hybrid_search_sync(
                query=question,
                cosine_results=cosine_matches,
                bm25_index=bm25,
                cosine_id_map=id_map,
                fused_top_k=fused_top_k * 4,
            )
    except Exception as e:
        logger.warning("BM25 融合失败（沿用 cosine 结果）: %s", e)

    # Cross-encoder rerank
    try:
        from core import rag_rerank
        if rag_rerank.is_rerank_enabled():
            fused = await rag_rerank.rerank(question, fused, top_k=fused_top_k)
    except Exception as e:
        logger.warning("Rerank 失败（沿用融合结果）: %s", e)

    return fused


async def add_sql_example(question: str, sql: str, domain: str) -> bool:
    """
    把一次成功的 question-SQL 对持久化写入 sql_few_shot 索引（越用越准）。

    去重：先按语义查相似度，> 0.98 视为已存在则跳过；embedding 失败则静默跳过。
    """
    try:
        client = _get_client()
        if client is None:
            return False
        coll = client.get_or_create_collection(
            COLL_SQL_FEWSHOT, metadata={"hnsw:space": "cosine"}
        )
        query_emb = (await _embed([question]))[0]
        existing = coll.query(
            query_embeddings=[query_emb],
            n_results=1,
            include=["distances"],
            where={"domain": domain},
        )
        if existing and existing["distances"] and existing["distances"][0]:
            sim = 1 - existing["distances"][0][0]
            if sim > 0.98:
                return False
        coll.add(
            ids=[f"runtime_{question[:40]}_{abs(hash(question)) % 100000}"],
            embeddings=[query_emb],
            metadatas=[{"question": question, "sql": sql, "domain": domain}],
            documents=[question],
        )
        return True
    except Exception as e:
        logger.warning("add_sql_example failed: %s", e)
        return False


# ─── 初始化入口 ────────────────────────────────────────────────

def init_indexes(
    table_qa_questions: Optional[dict[str, list[dict]]] = None,
    sql_examples: Optional[list[dict]] = None,
) -> dict[str, int]:
    """
    统一初始化入口：按需构建索引

    Returns: {"table_qa": count, "sql_fewshot": count}
    """
    result = {"table_qa": 0, "sql_fewshot": 0}

    # 检查索引是否已存在
    client = _get_client()
    if client is None:
        return result

    if table_qa_questions is not None:
        try:
            coll = client.get_collection(COLL_TABLE_QA)
            if coll.count() == 0:
                result["table_qa"] = build_table_qa_index(table_qa_questions)
            else:
                result["table_qa"] = coll.count()
        except Exception:
            result["table_qa"] = build_table_qa_index(table_qa_questions)

    if sql_examples is not None:
        try:
            coll = client.get_collection(COLL_SQL_FEWSHOT)
            if coll.count() == 0:
                result["sql_fewshot"] = build_sql_fewshot_index(sql_examples)
            else:
                result["sql_fewshot"] = coll.count()
        except Exception:
            result["sql_fewshot"] = build_sql_fewshot_index(sql_examples)

    return result


def is_available() -> bool:
    """检查 RAG 模块是否可用（模型+数据库都就绪；不触发加载，避免阻塞）"""
    # 首次调用时检测 marker（不阻塞）
    if not hasattr(is_available, "_marker_checked"):
        _check_marker()
        is_available._marker_checked = True
    return _model is not None and _client is not None


# ─── 健康自检（防止"升级了但静默失效"）──────────────────────────────

# 已知 embedding 模型的向量维度（索引一致性自检用；未登记的模型记为"未校验"）
_MODEL_DIMS = {
    "BAAI/bge-m3": 1024,
    "BAAI/bge-small-zh-v1.5": 512,
    "shibing624/text2vec-base-chinese": 768,
    "sentence-transformers/all-MiniLM-L6-v2": 384,
}


def _index_dims() -> dict[str, int]:
    """直接读 Chroma 的 sqlite 取各 collection 的向量维度（不起 chroma、不加载模型）"""
    db = _INDEX_DIR / "chroma.sqlite3"
    if not db.exists():
        return {}
    import sqlite3
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return {n: int(d) for n, d in conn.execute(
                "SELECT name, dimension FROM collections")}
        finally:
            conn.close()
    except Exception:
        return {}


def _cache_status(model: str) -> str:
    """HF 本地缓存状态（cached / not_cached / unknown，均不触发下载）"""
    try:
        from huggingface_hub import try_to_load_from_cache
        hit = try_to_load_from_cache(model, "config.json")
        return "cached" if isinstance(hit, str) else "not_cached"
    except Exception:
        return "unknown"


def _rerank_status() -> dict:
    """重排模型状态（loaded / load_failed / cached / not_cached），不触发加载"""
    try:
        from core import rag_rerank
        model = rag_rerank.DEFAULT_MODEL
        if getattr(rag_rerank, "_reranker", None) is not None:
            status = "loaded"
        elif getattr(rag_rerank, "_load_failed", False):
            status = "load_failed"          # 本进程内已放弃重排（静默降级）
        else:
            status = _cache_status(model)
        return {"model": model, "status": status}
    except Exception as e:
        return {"model": "", "status": f"unavailable: {str(e)[:60]}"}


def health_snapshot() -> dict:
    """
    RAG 组件健康快照：索引维度 vs 当前模型、BM25 索引与依赖、重排模型缓存。

    动机：换 embedding 模型（维度不兼容）、BM25 未建索引、reranker 未下载这三类
    问题都会**静默降级**（检索异常被 try/except 吞成空串），线上看不出"升级没生效"。
    启动日志 + /api/metrics 暴露后即可一眼发现。
    """
    from config import Config

    dims = _index_dims()
    expected = _MODEL_DIMS.get(_EMBED_MODEL)
    collections = {}
    for coll in (COLL_TABLE_QA, COLL_SQL_FEWSHOT):
        actual = dims.get(coll)
        collections[coll] = {
            "index_dim": actual,
            "dim_ok": None if (actual is None or expected is None) else actual == expected,
            "bm25_ready": is_hybrid_ready(coll),
        }

    try:
        import rank_bm25  # noqa: F401
        bm25_dep = True
    except Exception:
        bm25_dep = False

    problems: list[str] = []
    if expected is None:
        problems.append(f"embedding 模型 {_EMBED_MODEL} 未登记维度，无法校验索引一致性")
    else:
        for name, info in collections.items():
            if info["index_dim"] and info["index_dim"] != expected:
                problems.append(
                    f"{name} 索引 {info['index_dim']} 维 ≠ 当前模型 {expected} 维 → "
                    "检索静默失效，请运行 python scripts/build_rag_index.py --force")
    if not bm25_dep:
        problems.append("rank_bm25 未安装 → 混合检索退化（pip install rank_bm25）")
    else:
        for name, info in collections.items():
            if not info["bm25_ready"]:
                problems.append(
                    f"{name} 缺 BM25 索引 → 混合检索退化，请运行 scripts/build_rag_index.py")

    rerank = _rerank_status()
    if Config.RERANK_ENABLED and rerank["status"] == "not_cached":
        problems.append(
            f"重排模型 {rerank['model']} 未缓存 → 首次检索会联网下载"
            "（失败则本进程静默关闭重排）")

    return {
        "embed_model": _EMBED_MODEL,
        "expected_dim": expected,
        "index_stale_marker": is_stale(),
        "collections": collections,
        "bm25_dependency": bm25_dep,
        "rerank_enabled": Config.RERANK_ENABLED,
        "rerank": rerank,
        "healthy": not problems,
        "problems": problems,
    }
