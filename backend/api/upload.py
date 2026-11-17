"""
数据上传接口 — POST /api/upload + GET /api/domains + POST /api/import-db
SSE 进度推送 — GET /api/upload/progress/{upload_id}
"""
import asyncio
import json
import threading
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from config import Config
from core.importer import (
    import_csv,
    import_excel,
    import_from_mysql,
    import_from_postgresql,
    load_custom_domains,
    register_custom_domain,
    save_custom_domains,
)
from core.db import get_connection
from core.progress import create_tracker, get_tracker

router = APIRouter()

# ─── 表→原始文件名映射（展示层用：上传的表显示上传时的文件名） ───
# 表名会被清洗为安全名（中文→下划线），原始文件名存此 manifest 供 UI 展示
_TABLE_FILES_PATH = Path(Config.CUSTOM_DOMAINS_FILE).parent / "table_files.json"


def _load_table_files() -> dict:
    """{domain: {表名: 原始文件名}}"""
    if _TABLE_FILES_PATH.exists():
        try:
            return json.loads(_TABLE_FILES_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_table_files(data: dict) -> None:
    try:
        _TABLE_FILES_PATH.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def record_table_files(domain: str, table_names: list[str], file_name: str) -> None:
    """记录一次上传产生的 表名 → 原始文件名（Excel 多 sheet 共用同一文件名）"""
    if not table_names or not file_name:
        return
    data = _load_table_files()
    domain_map = data.setdefault(domain, {})
    for t in table_names:
        domain_map[t] = file_name
    _save_table_files(data)


# ─── 响应模型 ─────────────────────────────────────────────────


class TableInfo(BaseModel):
    name: str
    rows: int


class UploadResponse(BaseModel):
    tables: list[TableInfo] = []
    domain: str = ""
    error: str | None = None


class DomainInfo(BaseModel):
    key: str
    label: str
    is_custom: bool
    table_count: int
    total_rows: int = 0  # 域内总行数


# ─── POST /api/upload ──────────────────────────────────────────

_BUILTIN_LABELS = {"finance": "金融", "healthcare": "医疗", "telecom": "通信"}


def _builtin_guard(domain: str, allow_builtin: bool) -> str | None:
    """内置域写入护栏：返回错误文案，或 None 表示放行。

    内置域是演示/评测用的基准数据（金标准 45 题、1467 题交付结果都基于它），
    一旦被上传数据混入，表结构、行数、口径全变，且没有任何回滚路径——
    演示前误传一个文件，决赛现场的所有数字就都对不上了。
    所以要显式 allow_builtin 才允许写入，把"手滑"挡在一步确认上。
    """
    if allow_builtin or domain not in Config.DOMAIN_PREFIXES:
        return None
    label = _BUILTIN_LABELS.get(domain, domain)
    return (
        f"「{label}」是内置演示域，直接导入会改变基准数据（表结构/行数/口径），"
        f"且无法回滚。如确需写入请勾选「允许写入内置域」；"
        f"推荐改用「新建自定义域」导入，两者互不干扰。"
    )


@router.post("/upload", response_model=UploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    domain: str = Form("finance"),
    custom_domain_name: str = Form(""),
    upload_id: str = Form(""),
    allow_builtin: bool = Form(False),
):
    """
    上传 Excel/CSV 文件并导入数据库
    如果提供了 upload_id，将通过 SSE 推送导入进度
    """
    # 进度追踪
    tracker = None
    if upload_id:
        tracker = get_tracker(upload_id)
        if not tracker:
            tracker = create_tracker(upload_id)
        tracker.set_uploading()

    filename = file.filename or "unknown"
    # 文件名消毒：仅取 basename（防路径穿越，恶意文件名如 ../../evil.xlsx）
    filename = Path(filename).name
    ext = Path(filename).suffix.lower()
    if ext not in Config.ALLOWED_EXTENSIONS:
        err = f"不支持的文件类型 '{ext}'，仅支持 {Config.ALLOWED_EXTENSIONS}"
        if tracker:
            tracker.set_error(err)
        return UploadResponse(error=err)

    # 自定义域处理
    if custom_domain_name.strip():
        domain_key = custom_domain_name.strip().lower().replace(" ", "_")
        register_custom_domain(domain_key, custom_domain_name.strip())
        domain = domain_key

    # 内置域护栏：必须早于文件落盘/导入，避免"报错了但数据已经写进去"
    guard_err = _builtin_guard(domain, allow_builtin)
    if guard_err:
        if tracker:
            tracker.set_error(guard_err)
        return UploadResponse(error=guard_err)

    # 保存到临时目录
    upload_dir = Path(Config.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)
    temp_path = upload_dir / filename

    try:
        with open(temp_path, "wb") as f:
            total_size = 0
            chunk_size = 1024 * 1024  # 1MB chunks
            while True:
                chunk = await file.read(chunk_size)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > Config.MAX_UPLOAD_SIZE:
                    f.close()
                    if temp_path.exists():
                        temp_path.unlink()
                    err = f"文件过大，最大允许 {Config.MAX_UPLOAD_SIZE // 1024 // 1024}MB"
                    if tracker:
                        tracker.set_error(err)
                    return UploadResponse(error=err)
                f.write(chunk)
    except Exception as e:
        err = f"文件保存失败: {e}"
        if tracker:
            tracker.set_error(err)
        return UploadResponse(error=err)

    # 文件已保存完毕
    if tracker:
        tracker.set_saving()

    # 执行导入（同步，带进度追踪）
    try:
        if ext == ".xlsx":
            result = import_excel(str(temp_path), domain, progress_tracker=tracker)
        else:
            table_name = Path(filename).stem.replace(" ", "_").replace("-", "_")
            result = import_csv(str(temp_path), domain, table_name, progress_tracker=tracker)
    finally:
        if temp_path.exists():
            temp_path.unlink()

    if result["error"]:
        if tracker:
            tracker.set_error(result["error"])
        return UploadResponse(error=result["error"])

    tables = [TableInfo(name=t["name"], rows=t["rows"]) for t in result["tables"]]
    resp = UploadResponse(tables=tables, domain=domain)

    # 记录 表名 → 原始文件名（UI 展示"上传的文件名"用）
    record_table_files(domain, [t.name for t in tables], filename)
    # 新数据入库 → 清值域缓存（SQL 生成 prompt 用）
    from core.text2sql import clear_column_values_cache
    from core.sql_columns import clear_column_schema_cache
    from core.db import clear_schema_cache
    clear_column_values_cache(domain)
    clear_column_schema_cache(domain)
    clear_schema_cache(domain)  # 表结构（表数/行数/字段）已变，必须失效

    if tracker:
        tracker.set_done({"tables": [t.model_dump() for t in tables], "domain": domain})

    return resp


# ─── GET /api/upload/progress/{upload_id} (SSE) ──────────────


@router.get("/upload/progress/{upload_id}")
async def upload_progress_sse(upload_id: str):
    """SSE 推送上传/导入进度

    轮询共享快照而不是等本地 asyncio.Event：多 worker 下 ``POST /api/upload``
    与本次 GET 可能落在不同进程，靠本进程的 Event 永远等不到更新。
    轮询间隔 250ms、状态未变则不发（每 5 秒一次心跳），对进度条足够。
    """
    from core.progress import snapshot

    async def event_stream():
        last_sent = ""
        last_beat = 0.0
        deadline = time.time() + 600.0  # 兜底：10 分钟强制收尾，避免连接永久挂起
        while True:
            state = snapshot(upload_id)
            if state is None:
                state = {"phase": "waiting", "progress": 0.0,
                         "message": "等待上传...", "current_table": "",
                         "tables_done": 0, "total_tables": 0,
                         "rows_imported": 0, "error": None}

            body = json.dumps(state, ensure_ascii=False)
            now = time.time()
            if body != last_sent or now - last_beat >= 5.0:
                yield f"data: {body}\n\n"
                last_sent = body
                last_beat = now

            if state.get("phase") in ("done", "error"):
                break
            if now > deadline:
                break
            await asyncio.sleep(0.25)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ─── GET /api/domains ──────────────────────────────────────────


def _count_tables(domain: str) -> int:
    """统计域的表数量（SQLite 与直连域统一走 get_table_schemas）"""
    try:
        from core.db import get_table_schemas
        return len(get_table_schemas(domain))
    except Exception:
        return 0


def _count_rows(domain: str) -> int:
    """统计域的总行数"""
    try:
        from core.db import get_table_schemas
        return sum(int(s.get("row_count") or 0) for s in get_table_schemas(domain))
    except Exception:
        return 0


@router.get("/domains", response_model=list[DomainInfo])
async def list_domains():
    """返回所有可用域（内置 + 自定义），含各域的表数量和总行数"""
    domains = []

    builtin_labels = {"finance": "金融", "healthcare": "医疗", "telecom": "通信"}
    for key in Config.DOMAIN_PREFIXES:
        domains.append(DomainInfo(
            key=key,
            label=builtin_labels.get(key, key),
            is_custom=False,
            table_count=_count_tables(key),
            total_rows=_count_rows(key),
        ))

    custom = load_custom_domains()
    for key, info in custom.items():
        domains.append(DomainInfo(
            key=key,
            label=info["label"],
            is_custom=True,
            table_count=_count_tables(key),
            total_rows=_count_rows(key),
        ))

    return domains


# ─── DELETE /api/domains/{key} — 删除自定义域 ─────────────────
@router.delete("/domains/{domain_key}")
async def delete_domain(domain_key: str):
    """删除自定义域（数据库文件 + 注册信息）；内置域禁止删除"""
    if domain_key in Config.DOMAIN_PREFIXES:
        return {"error": "内置域不允许删除"}
    custom = load_custom_domains()
    if domain_key not in custom:
        return {"error": f"域不存在: {domain_key}"}

    # 删除数据库文件（含 -wal/-shm 附属文件）
    db_path = Path(Config.get_db_path(domain_key))
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass

    # 删除注册信息 + 表文件 manifest
    del custom[domain_key]
    save_custom_domains(custom)
    files = _load_table_files()
    if domain_key in files:
        del files[domain_key]
        _save_table_files(files)
    from core.text2sql import clear_column_values_cache
    from core.sql_columns import clear_column_schema_cache
    from core.db import clear_schema_cache
    clear_column_values_cache(domain_key)
    clear_column_schema_cache(domain_key)
    clear_schema_cache(domain_key)
    return {"ok": True, "domain": domain_key}


# ─── GET /api/domains/{domain}/schema ─────────────────────────
@router.get("/domains/{domain}/schema")
async def get_domain_schema(domain: str):
    """返回域的表结构（表名 + 字段英文名/中文名/注释），供前端输入补全使用"""
    from core.db import get_table_schemas
    from core.text2sql import _load_schema_cn

    try:
        schemas = get_table_schemas(domain)
    except Exception as e:
        return {"domain": domain, "tables": [], "error": str(e)}
    cn_meta = _load_schema_cn().get(domain, {})
    # 表 → 原始上传文件名（UI 显示用；内置域/数据库导入无记录）
    file_map = _load_table_files().get(domain, {})

    tables = []
    for s in schemas:
        meta = cn_meta.get(s["table_name"], {})
        sample_rows = s.get("sample_rows") or []
        tables.append({
            "name": s["table_name"],
            "file_name": file_map.get(s["table_name"], ""),
            "cn": meta.get("table_cn", ""),
            "row_count": s.get("row_count", 0),
            "columns": [
                {
                    "name": c["name"],
                    "cn": meta.get("columns", {}).get(c["name"], {}).get("cn", ""),
                    "comment": meta.get("columns", {}).get(c["name"], {}).get("comment", ""),
                    # 示例值：sample_rows 中该列的第一个非空值（帮助理解字段含义）
                    "sample": next(
                        (str(row[c["name"]]) for row in sample_rows
                         if row.get(c["name"]) not in (None, "")),
                        "",
                    ),
                }
                for c in s["columns"]
            ],
        })
    return {"domain": domain, "tables": tables}


# ─── POST /api/import-db ──────────────────────────────────────


class DbImportRequest(BaseModel):
    db_type: str
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = ""
    database: str = ""
    domain: str = "finance"
    custom_domain_name: str = ""
    tables: list[str] | None = None
    allow_builtin: bool = False  # 显式确认后才允许写入内置演示域


@router.post("/import-db", response_model=UploadResponse)
async def import_from_database(req: DbImportRequest):
    """从 MySQL/PostgreSQL 数据库导入数据"""
    domain = req.domain
    if req.custom_domain_name.strip():
        domain_key = req.custom_domain_name.strip().lower().replace(" ", "_")
        register_custom_domain(domain_key, req.custom_domain_name.strip())
        domain = domain_key

    guard_err = _builtin_guard(domain, req.allow_builtin)
    if guard_err:
        return UploadResponse(error=guard_err)

    conn_params = {
        "host": req.host,
        "port": req.port,
        "user": req.user,
        "password": req.password,
        "database": req.database,
    }

    if req.db_type == "mysql":
        result = import_from_mysql(conn_params, domain, req.tables)
    elif req.db_type == "postgresql":
        if req.port == 3306:
            conn_params["port"] = 5432
        result = import_from_postgresql(conn_params, domain, req.tables)
    else:
        return UploadResponse(error=f"不支持的数据库类型: {req.db_type}")

    if result["error"]:
        return UploadResponse(error=result["error"])

    tables = [TableInfo(name=t["name"], rows=t["rows"]) for t in result["tables"]]
    return UploadResponse(tables=tables, domain=domain)


# ─── POST /api/connect-db — 只读直连（不落地数据） ────────────


class DbConnectRequest(BaseModel):
    db_type: str = "postgresql"
    host: str = "127.0.0.1"
    port: int = 5432
    user: str = "postgres"
    password: str = ""
    database: str = ""
    domain_name: str = ""   # 必填：切换数据源用的域名
    label: str = ""


@router.post("/connect-db")
async def connect_database(req: DbConnectRequest):
    """把远程库登记为只读直连域：只探测连通性与只读性，不复制数据

    与 `/import-db` 的区别：`import-db` 把数据整表搬进 SQLite（可离线、可复现、
    但会过期）；`connect-db` 不搬数据，每次查询直连源库（永远最新，但依赖网络
    与源库可用性）。两者共用同一张域登记表，靠 `backend` 字段区分。
    """
    from core import remote

    name = (req.domain_name or "").strip()
    if not name:
        return {"ok": False, "error": "请填写域名（英文/数字，用于切换数据源）"}
    key = name.lower().replace(" ", "_")
    if key in Config.DOMAIN_PREFIXES:
        return {"ok": False, "error": "内置域不允许改为直连（基准数据必须保持本地快照）"}
    if req.db_type not in ("mysql", "postgresql"):
        return {"ok": False, "error": f"不支持的数据库类型: {req.db_type}"}
    if not req.database.strip():
        return {"ok": False, "error": "请填写数据库名"}

    cfg = {
        "type": req.db_type,
        "host": req.host,
        "port": req.port,
        "user": req.user,
        "password": req.password,
        "database": req.database,
    }

    res = remote.probe(cfg, domain=key)
    if not res["ok"]:
        return {"ok": False, "domain": key, "error": res["error"]}
    if res.get("readonly") is not True:
        # 能 CREATE TEMP TABLE 说明账号可写——直连的前提是只读账号，
        # 应用层只读事务可以被绕过（比如 DDL 在部分方言里不受事务约束）
        return {
            "ok": False,
            "domain": key,
            "error": "该账号具备写权限（建表探测成功）。直连必须使用只读账号，"
                     "请让 DBA 授予 SELECT-only 权限后重试",
        }

    remote.register_remote_domain(key, req.label or name, cfg)
    return {
        "ok": True,
        "domain": key,
        "kind": res.get("kind"),
        "table_count": res.get("table_count", 0),
        "tables": res.get("tables", []),
        "readonly": True,
        # 三项自证信息：界面直接展示，让「没搬数据」可核对而非靠信任
        "readonly_probe": res.get("readonly_probe", ""),
        "server": res.get("server", {}),
        "local_artifact": res.get("local_artifact", {}),
    }
