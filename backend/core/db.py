"""
数据库管理：SQLite 连接 + 查询执行
"""
import sqlite3
from pathlib import Path
import sys

# 确保 backend 目录在 path 中
sys.path.insert(0, str(Path(__file__).parent.parent))

from config import config


def get_connection(readonly: bool = True) -> sqlite3.Connection:
    """获取 SQLite 连接"""
    db_path = Path(config.DB_PATH)
    if not db_path.exists():
        raise FileNotFoundError(f"数据库文件不存在: {db_path}")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro" if readonly else str(db_path),
                           uri=readonly)
    conn.row_factory = sqlite3.Row
    # 设置查询超时
    conn.execute(f"PRAGMA query_timeout = {config.SQL_TIMEOUT_SECONDS * 1000}")
    return conn


def execute_query(sql: str) -> dict:
    """
    执行只读 SQL 查询，返回 {columns, rows}

    注意：调用方必须先通过安全校验！
    """
    conn = get_connection(readonly=True)
    try:
        # 自动追加 LIMIT 防大数据量返回
        sql_upper = sql.strip().upper()
        if "LIMIT" not in sql_upper:
            sql = f"{sql.strip()} LIMIT {config.MAX_RESULT_ROWS}"

        cursor = conn.execute(sql)
        columns = [desc[0] for desc in cursor.description] if cursor.description else []
        rows = [tuple(row) for row in cursor.fetchall()]
        return {"columns": columns, "rows": rows}
    finally:
        conn.close()


def get_table_schemas(domain: str = "finance") -> list[dict]:
    """获取指定行业的数据表结构"""
    from core.importer import get_domain_prefix
    prefix = get_domain_prefix(domain)

    conn = get_connection(readonly=True)
    try:
        # 获取所有表名，按前缀过滤
        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()

        schemas = []
        for table in tables:
            table_name = table["name"]
            # 过滤：只返回指定行业的表
            if prefix and not table_name.startswith(prefix):
                continue

            # 获取列信息
            columns = conn.execute(f"PRAGMA table_info('{table_name}')").fetchall()
            # 获取示例数据（前 3 行）
            samples = conn.execute(f"SELECT * FROM '{table_name}' LIMIT 3").fetchall()

            # 去掉前缀显示
            display_name = table_name[len(prefix):] if prefix else table_name

            schemas.append({
                "table_name": table_name,
                "display_name": display_name,
                "columns": [
                    {"name": col["name"], "type": col["type"]}
                    for col in columns
                ],
                "sample_rows": [
                    dict(row) for row in samples
                ],
                "row_count": conn.execute(
                    f"SELECT COUNT(*) FROM '{table_name}'"
                ).fetchone()[0],
            })
        return schemas
    finally:
        conn.close()
