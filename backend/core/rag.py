"""
RAG 向量检索模块 — 基于 ChromaDB + sentence-transformers

两个 collection：
1. table_qa_questions  — 787 道非结构化题目（语义匹配替代 bigram）
2. sql_few_shot         — 高质量 question-SQL 对（动态 few-shot 注入）

设计原则：
- 懒加载：首次使用时才初始化 embedding 模型和 collection
- 降级：模型加载失败时回退到 bigram 字符串匹配
- 持久化：索引存储在 backend/data/rag_index/ 目录，重启无需重建
"""
import json
import logging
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

# 全局单例
_model = None
_client = None


def _get_model():
    """懒加载 embedding 模型"""
    global _model
    if _model is not None:
        return _model
    try:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(_EMBED_MODEL)
        logger.info("RAG embedding model loaded: %s", _EMBED_MODEL)
    except Exception as e:
        logger.warning("Failed to load embedding model: %s", e)
        _model = None
    return _model


def _get_client():
    """懒加载 ChromaDB 客户端（持久化到磁盘）"""
    global _client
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


def _embed(texts: list[str]) -> list[list[float]]:
    """文本 -> 向量"""
    model = _get_model()
    if model is None:
        raise RuntimeError("Embedding model not available")
    embeddings = model.encode(texts, show_progress_bar=False, normalize_embeddings=True)
    return embeddings.tolist()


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
        embeddings = _embed(batch_texts)
        coll.add(
            ids=batch_ids,
            embeddings=embeddings,
            metadatas=batch_metas,
            documents=batch_texts,
        )

    count = coll.count()
    logger.info("Table QA index built: %d questions", count)
    return count


def search_similar_question(question: str, top_k: int = 3) -> list[dict]:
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

    query_emb = _embed([question])[0]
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
        embeddings = _embed(batch_texts)
        coll.add(
            ids=batch_ids,
            embeddings=embeddings,
            metadatas=batch_metas,
            documents=batch_texts,
        )

    count = coll.count()
    logger.info("SQL few-shot index built: %d examples", count)
    return count


def search_similar_sql(question: str, domain: str = "", top_k: int = 3) -> list[dict]:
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

    query_emb = _embed([question])[0]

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
    """检查 RAG 模块是否可用（模型+数据库都就绪）"""
    return _get_model() is not None and _get_client() is not None
