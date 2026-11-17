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
from core import runtime_state

# ── 表结构缓存 ──
# get_table_schemas 被 11 处调用（Text2SQL / 安全校验 / 列值域 / 元问题），
# 且每次都要逐表 COUNT(*)；缓存后一次问答只读一次表结构。
SCHEMA_CACHE_TTL_SECONDS = 60.0
_SCHEMA_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_SCHEMA_LOCK = threading.Lock()
# 每个域一把构建锁：并发 miss 时只允许一个请求真正读库（防缓存击穿）
_SCHEMA_BUILD_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_BUILD_LOCK_GUARD = threading.Lock()

# ── 跨 worker 失效 ──
# 上传/删表只发生在某一个 worker 上，它 clear 的只是自己的内存缓存。
# 其它 worker 靠比对共享库里的版本号得知「表结构变了」，否则会一直用旧结构
# 生成 SQL（引用已删除的列）。比对按 CACHE_EPOCH_CHECK_SECONDS 节流，
# 默认 1 秒——比 TTL 便宜得多，也不会让每次问答都多打一次库。
_EPOCH_SEEN: dict[tuple[str, str], tuple[float, tuple[int, int], str]] = {}
_EPOCH_GUARD = threading.Lock()
_EPOCH_KEY_ALL = "schema:*"


def _epoch_key(domain: str) -> str:
    return f"schema:{domain}"


def _current_epoch(domain: str) -> tuple[int, int]:
    return (runtime_state.get_epoch(_EPOCH_KEY_ALL),
            runtime_state.get_epoch(_epoch_key(domain)))


def _epoch_changed(domain: str, consumer: str = "db") -> bool:
    """本域表结构在别的进程里被改过吗（带节流）

    ``consumer`` 用来隔离各缓存自己的"上次看到的版本"——否则 schema 缓存读到
    变化后把基线一更新，text2sql 的值域缓存就永远看不到这次变化了。
    首次调用只记录基线并返回 False（不能因为"没见过"就无谓丢弃缓存）。
    """
    interval = float(getattr(Config, "CACHE_EPOCH_CHECK_SECONDS", 1.0) or 0)
    if interval <= 0:
        return False
    slot = (consumer, domain)
    path = getattr(Config, "RUNTIME_DB_PATH", "")
    now = time.time()
    with _EPOCH_GUARD:
        seen = _EPOCH_SEEN.get(slot)
        if seen and seen[2] != path:
            seen = None          # 换了共享库（测试/切库）：基线作废，重新记录
        if seen and now - seen[0] < interval:
            return False
    cur = _current_epoch(domain)
    with _EPOCH_GUARD:
        prev = _EPOCH_SEEN.get(slot)
        _EPOCH_SEEN[slot] = (now, cur, path)
    return prev is not None and prev[2] == path and prev[1] != cur


def epoch_changed(domain: str, consumer: str) -> bool:
    """给其它模块用的公开入口（text2sql 的值域/区间/基准日缓存）"""
    return _epoch_changed((domain or Config.DEFAULT_DOMAIN).strip().lower(), consumer)


def get_connection(domain: str = "", readonly: bool = True) -> sqlite3.Connection:
    """获取指定域的 SQLite 连接

    直连域（custom_domains.json 里配了 backend）返回一个 DB-API 兼容的只读代理，
    其余域走的路径没有任何变化——内置三域恒为 SQLite，680 题提交集与 45 题基准
    不受影响。
    """
    from core.remote import remote_config, acquire
    _remote_cfg = remote_config(domain)
    if _remote_cfg is not None:
        conn = acquire(domain, _remote_cfg)
        conn.set_timeout(Config.SQL_TIMEOUT_SECONDS)
        return conn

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

    # 直连代理没有 progress handler 可挂，改为服务端 statement_timeout
    if hasattr(conn, "set_timeout"):
        conn.set_timeout(budget)
        return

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
        # 直连域：入口先拦非 SELECT（服务端只读事务是最后防线，不是第一道）
        if hasattr(conn, "kind"):
            from core.remote import check_sql
            _err = check_sql(sql)
            if _err:
                raise ValueError(_err)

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
    # 缓存键必须带上库文件路径：同一个域名的库文件可能被换掉（重传、切换数据源、
    # 测试里 monkeypatch 到临时库）。只按域名做键会把"另一个库的表结构"当成命中，
    # 表现是生成 SQL 引用根本不存在的表——这类错很难从现象倒推回缓存。
    cache_key = (key, str(Config.get_db_path(key)))
    ttl = SCHEMA_CACHE_TTL_SECONDS if max_age is None else float(max_age)
    now = time.time()

    # 别的 worker 上传/删表后，本进程的缓存虽未过期但已经不对了
    if _epoch_changed(key):
        with _SCHEMA_LOCK:
            _SCHEMA_CACHE.pop(cache_key, None)

    if ttl > 0:
        with _SCHEMA_LOCK:
            hit = _SCHEMA_CACHE.get(cache_key)
        if hit and now - hit[0] <= ttl:
            return hit[1]

    # 缓存击穿防护（single-flight）：并发请求同时 miss 时只让一个真正读库，
    # 其余等它填好缓存直接取。否则 20 个并发会同时打开 20 条连接逐表 COUNT(*)，
    # 互相争抢磁盘 IO——实测单次 42ms 的读取在 20 并发下退化成 10 秒级。
    if ttl > 0:
        with _BUILD_LOCK_GUARD:
            build_lock = _SCHEMA_BUILD_LOCKS.setdefault(cache_key, threading.Lock())
        with build_lock:
            now = time.time()
            with _SCHEMA_LOCK:
                hit = _SCHEMA_CACHE.get(cache_key)
            if hit and now - hit[0] <= ttl:
                return hit[1]
            schemas = _read_table_schemas(key)
            with _SCHEMA_LOCK:
                _SCHEMA_CACHE[cache_key] = (now, schemas)
            return schemas

    schemas = _read_table_schemas(key)
    with _SCHEMA_LOCK:
        _SCHEMA_CACHE[cache_key] = (now, schemas)
    return schemas


def clear_schema_cache(domain: str | None = None) -> None:
    """失效表结构缓存（导入/上传/删表后必须调用，否则会读到旧表结构）

    除了清本进程内存，还要 bump 共享库里的版本号——否则多 worker 时
    只有处理这次请求的那个进程知道表结构变了。
    """
    with _SCHEMA_LOCK:
        if domain is None:
            _SCHEMA_CACHE.clear()
        else:
            k = (domain or Config.DEFAULT_DOMAIN).strip().lower()
            # 键是 (域名, 库路径)，要把该域名下所有库的条目都清掉
            for ck in [c for c in _SCHEMA_CACHE if c[0] == k]:
                _SCHEMA_CACHE.pop(ck, None)

    try:
        if domain is None:
            runtime_state.bump_epoch(_EPOCH_KEY_ALL)
        else:
            runtime_state.bump_epoch(_epoch_key((domain or Config.DEFAULT_DOMAIN).strip().lower()))
    except Exception:
        pass  # 共享库不可用时退化为单进程可见性，不影响本次请求


def _read_table_schemas(domain: str = "") -> list[dict]:
    """实际读取表结构（不含缓存）：表名、字段、样例行、行数"""
    from core.remote import remote_config, read_table_schemas
    if remote_config(domain) is not None:
        return read_table_schemas(domain)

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
