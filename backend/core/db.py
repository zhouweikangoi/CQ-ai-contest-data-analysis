"""
数据库管理：SQLite 连接 + 查询执行（按域隔离）
每个域一个独立的 SQLite 数据库文件，表名无前缀。
"""
import sqlite3
import threading
import time
from pathlib import Path

# 确保 backend 目录在 path 中

from config import Config

# ── 表结构缓存 ──
# get_table_schemas 被 11 处调用（Text2SQL / 安全校验 / 列值域 / 元问题），
# 且每次都要逐表 COUNT(*)；缓存后一次问答只读一次表结构。
SCHEMA_CACHE_TTL_SECONDS = 60.0
_SCHEMA_CACHE: dict[str, tuple[float, list[dict]]] = {}
_SCHEMA_LOCK = threading.Lock()
# 每个域一把构建锁：并发 miss 时只允许一个请求真正读库（防缓存击穿）
_SCHEMA_BUILD_LOCKS: dict[str, threading.Lock] = {}
_BUILD_LOCK_GUARD = threading.Lock()


def get_connection(domain: str = "", readonly: bool = True) -> sqlite3.Connection:
    """获取指定域的 SQLite 连接"""
    db_path = Config.get_db_path(domain)
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"数据库文件不存在: {db_path} (域: {domain or Config.DEFAULT_DOMAIN})")

    conn = sqlite3.connect(
        f"file:{db_path}?mode=ro" if readonly else db_path,
        uri=readonly,
    )
    conn.row_factory = sqlite3.Row
    # 注意：SQLite 没有 query_timeout pragma（写了也不生效），真正的执行超时
    # 由 _install_timeout 用 set_progress_handler 实现（见 execute_query）
    return conn


class QueryTimeoutError(sqlite3.OperationalError):
    """SQL 执行超时（progress handler 中断）。

    单独成类便于调用方区分"超时"与"语法/列名错误"：超时走语义等价改写
    重试，普通错误走常规 fix_sql。
    """


def _install_timeout(conn: sqlite3.Connection, timeout: float | None = None) -> None:
    """
    给连接安装真正的执行超时（SQLite 无 query_timeout pragma，必须用
    progress handler 中断；实测慢查询此前能跑满 87~99 秒不被阻断）。

    timeout 缺省用 Config.SQL_TIMEOUT_SECONDS（快速预算，用于尽快暴露慢查询）；
    最终执行传 Config.SQL_TIMEOUT_EXECUTE_SECONDS（宽松预算）。
    """
    import time as _time

    budget = float(timeout if timeout is not None else Config.SQL_TIMEOUT_SECONDS)
    deadline = _time.monotonic() + budget
    conn.set_progress_handler(
        lambda: 1 if _time.monotonic() > deadline else 0, 200000)


def execute_query(sql: str, domain: str = "", timeout: float | None = None) -> dict:
    """
    执行只读 SQL 查询，返回 {columns, rows}

    timeout: 执行预算（秒），缺省 Config.SQL_TIMEOUT_SECONDS；
             最终执行（结果要交付）应传 Config.SQL_TIMEOUT_EXECUTE_SECONDS。

    注意：调用方必须先通过安全校验！
    """
    conn = get_connection(domain, readonly=True)
    try:
        # 自动追加 LIMIT 防大数据量返回
        sql_upper = sql.strip().upper()
        if "LIMIT" not in sql_upper:
            sql = f"{sql.strip()} LIMIT {Config.MAX_RESULT_ROWS}"

        budget = float(timeout if timeout is not None else Config.SQL_TIMEOUT_SECONDS)
        _install_timeout(conn, budget)
        try:
            cursor = conn.execute(sql)
            columns = [desc[0] for desc in cursor.description] if cursor.description else []
            rows = [tuple(row) for row in cursor.fetchall()]
            return {"columns": columns, "rows": rows}
        except sqlite3.OperationalError as e:
            if "interrupt" in str(e).lower():
                # 抛 QueryTimeoutError：调用方据此走"语义等价改写"重试
                raise QueryTimeoutError(
                    f"SQL 执行超过 {budget:g} 秒被中断（疑似相关子查询或全表扫描）"
                ) from e
            raise
    finally:
        conn.close()


def get_table_schemas(domain: str = "", max_age: float | None = None) -> list[dict]:
    """获取指定域的数据表结构（带进程内 TTL 缓存）

    为什么必须缓存：这个函数被 Text2SQL、安全校验、列值域、元问题等 11 处调用，
    **每生成一次 SQL 至少读一次**；而实现里对每张表都要跑一次 `COUNT(*)`。
    finance 域单次实测 42ms（8 张表 / 34 万行），量级随表数线性增长。

    缓存让「同一域的表结构」在一次问答里只读一次，直接省掉整条链路上的重复
    COUNT(*)；上传导入后由调用方 `clear_schema_cache()` 主动失效。

    Args:
        max_age: 缓存有效期（秒），None 用默认 60 秒；传 0 可强制重读
    """
    key = (domain or Config.DEFAULT_DOMAIN).strip().lower()
    ttl = SCHEMA_CACHE_TTL_SECONDS if max_age is None else float(max_age)
    now = time.time()

    if ttl > 0:
        with _SCHEMA_LOCK:
            hit = _SCHEMA_CACHE.get(key)
        if hit and now - hit[0] <= ttl:
            return hit[1]

    # 缓存击穿防护（single-flight）：并发请求同时 miss 时只让一个真正读库，
    # 其余等它填好缓存直接取。否则 20 个并发会同时打开 20 条连接逐表 COUNT(*)，
    # 互相争抢磁盘 IO——实测单次 42ms 的读取在 20 并发下退化成 10 秒级。
    if ttl > 0:
        with _BUILD_LOCK_GUARD:
            build_lock = _SCHEMA_BUILD_LOCKS.setdefault(key, threading.Lock())
        with build_lock:
            now = time.time()
            with _SCHEMA_LOCK:
                hit = _SCHEMA_CACHE.get(key)
            if hit and now - hit[0] <= ttl:
                return hit[1]
            schemas = _read_table_schemas(key)
            with _SCHEMA_LOCK:
                _SCHEMA_CACHE[key] = (now, schemas)
            return schemas

    schemas = _read_table_schemas(key)
    with _SCHEMA_LOCK:
        _SCHEMA_CACHE[key] = (now, schemas)
    return schemas


def clear_schema_cache(domain: str | None = None) -> None:
    """失效表结构缓存（导入/上传/删表后必须调用，否则会读到旧表结构）"""
    with _SCHEMA_LOCK:
        if domain is None:
            _SCHEMA_CACHE.clear()
        else:
            _SCHEMA_CACHE.pop((domain or Config.DEFAULT_DOMAIN).strip().lower(), None)


def _read_table_schemas(domain: str = "") -> list[dict]:
    """实际读取表结构（不含缓存）：表名、字段、样例行、行数"""
    conn = get_connection(domain, readonly=True)
    try:
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()

        schemas = []
        for table in tables:
            table_name = table["name"]
            columns = conn.execute(f"PRAGMA table_info('{table_name}')").fetchall()
            samples = conn.execute(f"SELECT * FROM '{table_name}' LIMIT 3").fetchall()

            schemas.append({
                "table_name": table_name,
                "display_name": table_name,  # 无前缀，直接用原表名
                "columns": [
                    {"name": col["name"], "type": col["type"]}
                    for col in columns
                ],
                "sample_rows": [dict(row) for row in samples],
                "row_count": conn.execute(
                    f"SELECT COUNT(*) FROM '{table_name}'"
                ).fetchone()[0],
            })
        return schemas
    finally:
        conn.close()
