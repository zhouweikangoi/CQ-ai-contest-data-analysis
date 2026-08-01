"""
数据库管理：SQLite 连接 + 查询执行（按域隔离）
每个域一个独立的 SQLite 数据库文件，表名无前缀。
"""
import sqlite3
from pathlib import Path
import sys

# 确保 backend 目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))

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
    conn.execute(f"PRAGMA query_timeout = {Config.SQL_TIMEOUT_SECONDS * 1000}")
    return conn


def execute_query(sql: str, domain: str = "") -> dict:
    """
    执行只读 SQL 查询，返回 {columns, rows}

    注意：调用方必须先通过安全校验！
    """
    conn = get_connection(domain, readonly=True)
    try:
        # 自动追加 LIMIT 防大数据量返回
        sql_upper = sql.strip().upper()
        if "LIMIT" not in sql_upper:
            sql = f"{sql.strip()} LIMIT {Config.MAX_RESULT_ROWS}"

        cursor = conn.execute(sql)
        columns = [desc[0] for desc in cursor.description] if cursor.description else []
        rows = [tuple(row) for row in cursor.fetchall()]
        return {"columns": columns, "rows": rows}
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
