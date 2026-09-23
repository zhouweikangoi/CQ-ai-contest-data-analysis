"""
FastAPI 应用入口
"""
import logging
import time

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from api.chat import router as chat_router
from api.upload import router as upload_router
from api.table_qa import router as table_qa_router
from api.report import router as report_router
from api.modeling import router as modeling_router
from api.ask import router as ask_router
from api.auth import router as auth_router
from api.conversations import router as conversations_router
from api.admin import router as admin_router
from core.metrics import record_request, get_metrics

logger = logging.getLogger(__name__)

app = FastAPI(
    title="智能数据分析系统",
    description="赛题一：自然语言 → SQL → 查询 → 可视化",
    version="0.1.0",
)


@app.on_event("startup")
async def _startup():
    """启动自检 + 预热。

    自检（RAG 组件）：索引维度 vs 当前 embedding 模型、BM25 索引与依赖、重排模型
    缓存——这些问题都会**静默降级**（异常被吞成空串），不主动暴露就查不出来。
    预热：后台线程加载 embedding 模型（RAG_PRELOAD_ON_START=1 时启用；默认 0，
    避免大模型拖慢启动，改由首个请求承担加载）。
    """
    try:
        from config import Config
        from core import rag

        snap = rag.health_snapshot()
        for p in snap["problems"]:
            logger.error("RAG 自检不通过: %s", p)
        # 用 warning 级输出摘要：uvicorn 默认不显示应用 logger 的 INFO，
        # 而这条自检结果必须一眼可见（否则又变成"静默失效"）
        logger.warning(
            "RAG 自检: embed=%s(期望%s维) 索引=%s BM25=%s rerank=%s → %s",
            snap["embed_model"], snap["expected_dim"],
            {k: v["index_dim"] for k, v in snap["collections"].items()},
            {k: v["bm25_ready"] for k, v in snap["collections"].items()},
            snap["rerank"]["status"],
            "OK" if snap["healthy"] else "有问题（见上）",
        )

        if Config.RAG_PRELOAD_ON_START:
            rag.warmup()
        else:
            logger.info("RAG 预热已跳过（RAG_PRELOAD_ON_START=0，首个请求会承担模型加载）")
    except Exception as e:
        logger.warning("RAG 自检异常: %s", e)
    try:
        from core import fewshot
        fewshot.seed_from_builtin()  # 表空时入库内置示例（幂等）
    except Exception:
        pass


class MetricsMiddleware(BaseHTTPMiddleware):
    """请求耗时统计（慢查询 >5s 打日志，供 /api/metrics 查询）"""

    async def dispatch(self, request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - start
        record_request(request.method, request.url.path, duration, response.status_code)
        return response


# CORS — 允许前端跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(MetricsMiddleware)

# 注册路由
app.include_router(chat_router, prefix="/api")
app.include_router(upload_router, prefix="/api")
app.include_router(table_qa_router, prefix="/api")
app.include_router(report_router, prefix="/api")
app.include_router(modeling_router, prefix="/api")
app.include_router(ask_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(conversations_router, prefix="/api")
app.include_router(admin_router, prefix="/api")


@app.get("/api/health")
async def health_check():
    """健康检查"""
    return {"status": "ok", "service": "智能数据分析系统"}


@app.get("/api/metrics")
async def api_metrics():
    """性能监控：请求总数、p50/p95 耗时、慢请求列表、各端点统计 + RAG 组件自检"""
    data = get_metrics()
    try:
        from core import rag
        data["rag_health"] = rag.health_snapshot()
    except Exception as e:
        data["rag_health"] = {"error": str(e)[:120]}
    return data


# ── 网页版静态托管：http://127.0.0.1:8000 直接打开完整网页版 ──
# exe 运行期间后端即 8000 端口，浏览器访问即可用（托盘菜单"在浏览器打开网页版"）
# 前端 API 为相对路径 /api/* → 同源直连，无需代理
from pathlib import Path as _Path
from fastapi.responses import FileResponse as _FileResponse

_DIST_DIR = _Path(__file__).resolve().parent.parent / "frontend" / "dist"


@app.get("/", include_in_schema=False)
@app.get("/{path:path}", include_in_schema=False)
async def spa_fallback(path: str = ""):
    """SPA 兜底：/assets/* 等静态文件直出；其余路径回 index.html"""
    if not _DIST_DIR.is_dir():
        return {"detail": "后端 API 运行中（网页版前端未构建：请先 cd frontend && npm run build）"}
    if path == "api" or path.startswith("api/"):
        return {"detail": "Not Found"}
    f = _DIST_DIR / path
    if path and f.is_file():
        return _FileResponse(f)
    index = _DIST_DIR / "index.html"
    if index.is_file():
        return _FileResponse(index)
    return {"detail": "前端产物缺失"}


if __name__ == "__main__":
    import os
    import uvicorn

    # reload 仅开发调试用（RELOAD=1）；生产默认关闭——
    # reloader 的子进程机制与 RAG 预热线程（torch）组合会阻塞事件循环
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=os.getenv("RELOAD", "") == "1",
    )
