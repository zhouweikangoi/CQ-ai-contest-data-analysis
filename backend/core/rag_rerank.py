"""
Cross-encoder 重排序（BAAI/bge-reranker-base）

设计：
- 懒加载：首次调用时下载/加载模型；缺失本地缓存则联网下载
- 推理在线程池执行（与 rag._embed 一致），不阻塞 async 事件循环
- 失败 graceful degrade：模型不可用时返回原 candidates 切片
- Config.RERANK_ENABLED 默认 ON；可通过环境变量关闭

依赖：sentence-transformers CrossEncoder
"""
import asyncio
import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)

DEFAULT_MODEL = "BAAI/bge-reranker-base"

_reranker = None
_lock = threading.Lock()
_load_failed = False  # 单次失败后不再重试，避免每次查询都重试


def _get_reranker():
    """
    懒加载单例。加载失败 → 置 _load_failed=True，后续 get_reranker() 直接返回 None。
    """
    global _reranker, _load_failed
    if _load_failed:
        return None
    if _reranker is not None:
        return _reranker
    with _lock:
        if _reranker is not None:
            return _reranker
        if _load_failed:
            return None
        try:
            from sentence_transformers import CrossEncoder
            import time as _t
            _t0 = _t.time()
            try:
                _reranker = CrossEncoder(DEFAULT_MODEL, local_files_only=True)
                logger.info("Reranker loaded (local cache): %s in %.1fs",
                            DEFAULT_MODEL, _t.time() - _t0)
            except Exception as e:
                logger.warning("Reranker 本地无缓存，回退联网下载（首次较慢）: %s", str(e)[:80])
                _reranker = CrossEncoder(DEFAULT_MODEL)
                logger.info("Reranker loaded (downloaded): %s in %.1fs",
                            DEFAULT_MODEL, _t.time() - _t0)
        except Exception as e:
            logger.warning("Reranker 加载失败（将永久降级）: %s", e)
            _load_failed = True
            _reranker = None
    return _reranker


def is_rerank_enabled() -> bool:
    """由 Config.RERANK_ENABLED 控制；默认 ON"""
    try:
        from config import Config
        return bool(Config.RERANK_ENABLED)
    except Exception:
        return True


def _rerank_sync(query: str, candidates: list[dict], top_k: int = 5) -> list[dict]:
    """同步实现；运行在线程池"""
    model = _get_reranker()
    if model is None or not candidates:
        return candidates[:top_k]
    # CrossEncoder.predict 接受 [(query, doc), ...]
    pairs = [(query, str(c.get("text") or c.get("question") or c.get("sql") or "")) for c in candidates]
    try:
        scores = model.predict(pairs, show_progress_bar=False)
    except Exception as e:
        logger.warning("Reranker 推理失败: %s", e)
        return candidates[:top_k]
    # 排序：按 scores 降序
    indexed = list(zip(candidates, scores))
    indexed.sort(key=lambda x: x[1], reverse=True)
    out = []
    for c, s in indexed[:top_k]:
        # 保留原始字段，把 reranker_score 加上；score 字段用于排序展示
        out.append({**c, "reranker_score": float(s), "score": float(s)})
    return out


async def rerank(query: str, candidates: list[dict], top_k: int = 5) -> list[dict]:
    """
    异步入口：在线程池跑同步推理。
    Config.RERANK_ENABLED=False 或模型不可用 → 直接 slice 前 top_k
    """
    if not is_rerank_enabled():
        return candidates[:top_k]
    if not candidates:
        return []
    return await asyncio.to_thread(_rerank_sync, query, candidates, top_k)


def warmup_reranker() -> None:
    """后台线程预加载（与 rag.warmup 模式一致）"""
    def _load():
        _get_reranker()
    threading.Thread(target=_load, daemon=True, name="reranker-warmup").start()


def is_ready() -> bool:
    """Reranker 是否可用（已加载 + 启用）"""
    if not is_rerank_enabled():
        return False
    return _reranker is not None and not _load_failed