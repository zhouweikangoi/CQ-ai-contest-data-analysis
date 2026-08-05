"""
FastAPI 应用入口
"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from api.chat import router as chat_router
from api.upload import router as upload_router
from api.table_qa import router as table_qa_router
from api.report import router as report_router
from api.modeling import router as modeling_router
from api.ask import router as ask_router
from api.auth import router as auth_router
from api.conversations import router as conversations_router

app = FastAPI(
    title="智能数据分析系统",
    description="赛题一：自然语言 → SQL → 查询 → 可视化",
    version="0.1.0",
)

# CORS — 允许前端跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 注册路由
app.include_router(chat_router, prefix="/api")
app.include_router(upload_router, prefix="/api")
app.include_router(table_qa_router, prefix="/api")
app.include_router(report_router, prefix="/api")
app.include_router(modeling_router, prefix="/api")
app.include_router(ask_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(conversations_router, prefix="/api")


@app.get("/api/health")
async def health_check():
    """健康检查"""
    return {"status": "ok", "service": "智能数据分析系统"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
