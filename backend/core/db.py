"""
数据库管理：SQLite 连接 + 查询执行（按域隔离）
每个域一个独立的 SQLite 数据库文件，表名无前缀。
"""
import sqlite3
from pathlib import Path

# 确保 backend 目录在 path 中

from config import Config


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


def get_table_schemas(domain: str = "") -> list[dict]:
    """获取指定域的数据表结构（表名无前缀）"""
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
