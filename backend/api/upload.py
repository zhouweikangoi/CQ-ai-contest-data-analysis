"""
数据上传接口 — POST /api/upload + GET /api/domains
"""
import os
import shutil
import sys
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import config
from core.importer import (
    get_domain_prefix,
    import_csv,
    import_excel,
    import_from_mysql,
    import_from_postgresql,
    load_custom_domains,
    register_custom_domain,
    sanitize_prefix,
)
from core.db import get_connection

router = APIRouter()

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


# ─── POST /api/upload ──────────────────────────────────────────


@router.post("/upload", response_model=UploadResponse)
async def upload_file(
    file: UploadFile = File(...),
    domain: str = Form("finance"),
    custom_domain_name: str = Form(""),
):
    """
    上传 Excel/CSV 文件并导入数据库

    - 选择已有域（finance/healthcare/telecom）→ 表名加对应前缀
    - 输入 custom_domain_name → 创建新域，自动注册
    """
    # 1. 校验文件类型
    filename = file.filename or "unknown"
    ext = Path(filename).suffix.lower()
    if ext not in config.ALLOWED_EXTENSIONS:
        return UploadResponse(
            error=f"不支持的文件类型 '{ext}'，仅支持 {config.ALLOWED_EXTENSIONS}"
        )

    # 2. 自定义域处理
    if custom_domain_name.strip():
        domain_key = custom_domain_name.strip().lower().replace(" ", "_")
        prefix = sanitize_prefix(custom_domain_name.strip())
        register_custom_domain(domain_key, custom_domain_name.strip(), prefix)
        domain = domain_key

    # 3. 保存到临时目录
    upload_dir = Path(config.UPLOAD_DIR)
    upload_dir.mkdir(parents=True, exist_ok=True)
    temp_path = upload_dir / filename

    try:
        with open(temp_path, "wb") as f:
            content = await file.read()
            if len(content) > config.MAX_UPLOAD_SIZE:
                return UploadResponse(error=f"文件过大，最大允许 {config.MAX_UPLOAD_SIZE // 1024 // 1024}MB")
            f.write(content)
    except Exception as e:
        return UploadResponse(error=f"文件保存失败: {e}")

    # 4. 导入
    try:
        if ext == ".xlsx":
            result = import_excel(str(temp_path), domain)
        else:
            # CSV: 表名从文件名推断（去掉后缀和常见后缀）
            table_name = Path(filename).stem
            table_name = table_name.replace(" ", "_").replace("-", "_")
            result = import_csv(str(temp_path), domain, table_name)
    finally:
        # 5. 清理临时文件
        if temp_path.exists():
            temp_path.unlink()

    if result["error"]:
        return UploadResponse(error=result["error"])

    tables = [TableInfo(name=t["name"], rows=t["rows"]) for t in result["tables"]]
    return UploadResponse(tables=tables, domain=domain)


# ─── GET /api/domains ──────────────────────────────────────────


@router.get("/domains", response_model=list[DomainInfo])
async def list_domains():
    """返回所有可用域（内置 + 自定义），含各域的表数量"""
    conn = get_connection(readonly=True)
    try:
        all_tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        table_names = [row["name"] for row in all_tables]
    finally:
        conn.close()

    domains = []

    # 内置域
    builtin_labels = {"finance": "金融", "healthcare": "医疗", "telecom": "通信"}
    for key, prefix in config.DOMAIN_PREFIXES.items():
        count = sum(1 for t in table_names if t.startswith(prefix))
        domains.append(DomainInfo(
            key=key,
            label=builtin_labels.get(key, key),
            is_custom=False,
            table_count=count,
        ))

    # 自定义域
    custom = load_custom_domains()
    for key, info in custom.items():
        prefix = info["prefix"]
        count = sum(1 for t in table_names if t.startswith(prefix))
        domains.append(DomainInfo(
            key=key,
            label=info["label"],
            is_custom=True,
            table_count=count,
        ))

    return domains


# ─── POST /api/import-db ──────────────────────────────────────


class DbImportRequest(BaseModel):
    db_type: str  # "mysql" 或 "postgresql"
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = ""
    database: str = ""
    domain: str = "finance"
    custom_domain_name: str = ""
    tables: list[str] | None = None  # None = 导入全部表


@router.post("/import-db", response_model=UploadResponse)
async def import_from_database(req: DbImportRequest):
    """
    从 MySQL/PostgreSQL 数据库导入数据

    - 连接到远程数据库
    - 读取所有表（或指定表）
    - 导入到本地 SQLite（带域前缀）
    """
    # 自定义域处理
    domain = req.domain
    if req.custom_domain_name.strip():
        domain_key = req.custom_domain_name.strip().lower().replace(" ", "_")
        prefix = sanitize_prefix(req.custom_domain_name.strip())
        register_custom_domain(domain_key, req.custom_domain_name.strip(), prefix)
        domain = domain_key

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
        # PostgreSQL 默认端口
        if req.port == 3306:
            conn_params["port"] = 5432
        result = import_from_postgresql(conn_params, domain, req.tables)
    else:
        return UploadResponse(error=f"不支持的数据库类型: {req.db_type}")

    if result["error"]:
        return UploadResponse(error=result["error"])

    tables = [TableInfo(name=t["name"], rows=t["rows"]) for t in result["tables"]]
    return UploadResponse(tables=tables, domain=domain)
