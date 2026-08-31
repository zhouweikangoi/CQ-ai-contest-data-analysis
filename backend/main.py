"""
FastAPI 应用入口
"""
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

app = FastAPI(
    title="智能数据分析系统",
    description="赛题一：自然语言 → SQL → 查询 → 可视化",
    version="0.1.0",
)


@app.on_event("startup")
async def _startup():
    """启动预热：后台线程加载 RAG embedding 模型（~75s 首次加载），
    避免首次分析请求卡在模型加载上阻塞事件循环"""
    try:
        from core import rag
        rag.warmup()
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
    """性能监控：请求总数、p50/p95 耗时、慢请求列表、各端点统计"""
    return get_metrics()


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
