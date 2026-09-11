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

# Embedding 模型名（中文优化、轻量：bge-small-zh ~95MB）
# 国内网络下载：HF_ENDPOINT=https://hf-mirror.com 后运行 scripts/build_rag_index.py
_EMBED_MODEL = "BAAI/bge-small-zh-v1.5"

# Collection 名称
COLL_TABLE_QA = "table_qa_questions"
COLL_SQL_FEWSHOT = "sql_few_shot"

# 全局单例（+ 加载锁：防并发重复加载/初始化）
_model = None
_client = None
_model_lock = threading.Lock()
_client_lock = threading.Lock()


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
            logger.info("RAG warmup done: model + chroma ready")
        except Exception as e:
            logger.warning("RAG warmup failed: %s", e)
    threading.Thread(target=_load, daemon=True, name="rag-warmup").start()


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

    query_emb = (await _embed([question]))[0]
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
                "score": round(1 - dist, 4),  # cosine distance -> similarity
            })
    return matches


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

    query_emb = (await _embed([question]))[0]

    # 如果有 domain 过滤，使用 where 条件
    where_filter = None
    if domain:
        where_filter = {"domain": domain}

    results = coll.query(
        query_embeddings=[query_emb],
        n_results=top_k,
        include=["metadatas", "distances"],
        where=where_filter,
    )

    matches = []
    if results and results["metadatas"]:
        for meta, dist in zip(results["metadatas"][0], results["distances"][0]):
            matches.append({
                "question": meta["question"],
                "sql": meta["sql"],
                "score": round(1 - dist, 4),
            })
    return matches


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
    return _model is not None and _client is not None
