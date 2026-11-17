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
from api.cap_meta import router as cap_meta_router
from api.auth import router as auth_router
from api.conversations import router as conversations_router
from api.admin import router as admin_router
from core.metrics import enqueue_request, flush_pending, get_metrics

import atexit

atexit.register(flush_pending)  # 进程退出前把监控队列刷干净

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

    # 演示回放状态（DEMO_MODE=off 时不打扰；开启后必须一眼看到命中条数）
    try:
        from core import demo_replay

        st = demo_replay.status()
        if st["enabled"]:
            logger.warning(
                "演示回放已启用: mode=%s 录制=%d 条 文件=%s → %s",
                st["mode"], st["recorded"], st["path"],
                "未命中将阻止联网" if st["mode"] == "replay" else "未命中走真实链路",
            )
            if st["recorded"] == 0:
                logger.error("演示回放已启用但没有录制条目：请运行 scripts/record_demo.py")
    except Exception as e:
        logger.warning("演示回放状态检查失败: %s", e)


class MetricsMiddleware(BaseHTTPMiddleware):
    """请求耗时统计（慢查询 >5s 打日志，供 /api/metrics 查询）

    落库曾经是**同步 SQLite IO**：直接在 async dispatch 里调用会阻塞事件循环，
    实测 50 并发下 /api/health 的 P50 从 19ms 涨到 836ms（QPS 59）——先改成
    ``to_thread`` 放线程池。

    但线程池只解决了"不阻塞事件循环"，没解决"所有请求抢同一个库的写锁"：
    metrics.db 在 WAL 下仍只允许一个写者，于是它成了跨进程单点，实测加第二个
    worker 只快 1.08 倍。现在改为 ``enqueue_request``：请求路径只进内存队列，
    后台线程每 250ms/200 条批量落库。**请求路径上不再有任何监控 IO**。
    """

    async def dispatch(self, request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - start
        try:
            enqueue_request(request.method, request.url.path,
                            duration, response.status_code)
        except Exception as e:  # 监控失败绝不能影响业务响应
            logger.debug("metrics 入队失败: %s", e)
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
app.include_router(cap_meta_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(conversations_router, prefix="/api")
app.include_router(admin_router, prefix="/api")


@app.get("/api/model-info")
async def model_info():
    """当前推理模型标识（供界面展示「跑在哪个模型上」）

    只返回模型身份与目标主机名，不返回完整 URL 与任何密钥。
    多返回一个 `endpoint_host`：请求实际发往哪台主机。换供应商时主机名必然
    不同（api.deepseek.com ↔ 平台域名），这是「真的换了」最省事的旁证——
    界面上的模型名字可以写死，主机名写死就没请求了。
    """
    from urllib.parse import urlparse

    from config import Config

    def _host(url: str) -> str:
        try:
            return urlparse((url or "").strip()).hostname or ""
        except Exception:
            return ""

    provider = (Config.LLM_PROVIDER or "deepseek").strip().lower()
    if provider == "platform":
        style = (Config.PLATFORM_API_STYLE or "openai").strip().lower()
        return {
            "provider": "platform",
            "model": Config.PLATFORM_MODEL,
            "style": style,
            "label": "九天平台" if style == "mindie" else "平台推理服务",
            "endpoint_host": _host(Config.PLATFORM_BASE_URL),
            "fallback": (Config.LLM_FALLBACK_PROVIDER or "").strip().lower() or None,
        }
    return {
        "provider": provider,
        "model": Config.DEEPSEEK_MODEL,
        "style": "openai",
        "label": "DeepSeek",
        "endpoint_host": _host(Config.DEEPSEEK_BASE_URL),
        "fallback": (Config.LLM_FALLBACK_PROVIDER or "").strip().lower() or None,
    }


@app.get("/api/health")
async def health_check():
    """健康检查（含演示回放状态，供录制脚本判断后端是否处于回放模式）"""
    data = {"status": "ok", "service": "智能数据分析系统"}
    try:
        from core import demo_replay

        st = demo_replay.status()
        data["demo"] = {"mode": st["mode"], "enabled": st["enabled"],
                        "recorded": st["recorded"]}
    except Exception:
        data["demo"] = {"mode": "off", "enabled": False, "recorded": 0}
    return data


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

    # 默认只监听本机回环：网页版与桌面悬浮球都在本机访问，无需对局域网暴露。
    # 需要被同网段其它设备访问时，显式设置 HOST=0.0.0.0。
    # reload 仅开发调试用（RELOAD=1）；生产默认关闭——
    # reloader 的子进程机制与 RAG 预热线程（torch）组合会阻塞事件循环
    #
    # WORKERS>1 = 多进程横向扩展。前提是进程内状态已经外置（见 core/runtime_state.py）：
    # 进度快照与缓存版本号走 SQLite，所以上传与 SSE 落到不同 worker 也能对上。
    # 代价：每个 worker 各加载一份 embedding/rerank 模型，内存随 worker 数线性增长；
    # 本机 8GB 显存/16GB 内存的演示形态建议 ≤2。
    _workers = int(os.getenv("WORKERS", "1") or "1")
    _reload = os.getenv("RELOAD", "") == "1"
    if _workers > 1 and _reload:
        logger.warning("RELOAD=1 与多 worker 互斥，已按单 worker 启动")
        _workers = 1
    if _workers > 1:
        logger.warning("多 worker 模式：workers=%d（进程内缓存在各 worker 独立，"
                       "失效靠 SQLite 版本号同步）", _workers)

    uvicorn.run(
        "main:app",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8000")),
        reload=_reload,
        workers=_workers if not _reload else None,
    )
