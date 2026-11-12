"""真实 MySQL 实例导入验证（端到端，走 pymysql 真连接）

与 backend/tests/test_importer_remote.py 的区别：
  单测用假驱动，只验证"给定驱动返回 X，落库是否正确"；
  本脚本连真实实例，验证驱动到底返回什么、类型映射是否与实际列类型对得上。

用法：
  python scripts/verify_mysql_live.py --port 3307 --user root --password "" --database demo

前置：实例已按 scripts/seed_mysql_live.sql 建好测试表。
退出码：0 全部通过；1 有失败项。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3307)
    ap.add_argument("--user", default="root")
    ap.add_argument("--password", default="")
    ap.add_argument("--database", default="demo")
    ap.add_argument("--keep", action="store_true", help="保留临时 sqlite 文件")
    args = ap.parse_args()

    from config import Config
    from core import importer as imp

    workdir = Path(tempfile.mkdtemp(prefix="live-mysql-"))
    db_path = workdir / "demo.db"
    # 重定向到临时库，绝不碰项目真实数据
    Config.get_db_path = staticmethod(lambda domain: str(db_path))

    print(f"[connect] {args.user}@{args.host}:{args.port}/{args.database}")

    # ── 驱动层探针：先证明 pymysql 到底返回什么 Python 类型 ──
    # 这些类型（Decimal / bytes / datetime）就是 sqlite3 绑定层要处理的东西；
    # Decimal 不在 sqlite3 的支持列表里，未转换时 executemany 会整批失败。
    print("[driver] pymysql native types:")
    try:
        import pymysql

        probe = pymysql.connect(
            host=args.host, port=args.port, user=args.user,
            password=args.password, database=args.database,
            charset="utf8mb4", connect_timeout=5,
        )
        cur = probe.cursor()
        cur.execute(
            "SELECT order_id, amount, paid, meta, created_at, snapshot "
            "FROM orders ORDER BY order_id LIMIT 1"
        )
        row = cur.fetchone()
        for name, val in zip(
            ["order_id", "amount", "paid", "meta", "created_at", "snapshot"], row
        ):
            print(f"    {name:10s} {type(val).__name__:10s} {val!r}")
        cur.execute("SELECT MAX(id) FROM huge_ids")
        big = cur.fetchone()[0]
        print(f"    {'max(id)':10s} {type(big).__name__:10s} {big} "
              f"(sqlite int max = {2**63 - 1})")
        probe.close()
    except Exception as e:  # noqa: BLE001
        print(f"    [probe failed] {type(e).__name__}: {e}")

    result = imp.import_from_mysql(
        {
            "host": args.host,
            "port": args.port,
            "user": args.user,
            "password": args.password,
            "database": args.database,
        },
        "demo",
    )

    ok = True
    print(f"[error] {result['error']}")
    print(f"[tables] {result['tables']}")
    for f in result["failed"]:
        ok = False
        print(f"[FAILED] {f['table']}: {f['error']}")

    if db_path.exists():
        conn = sqlite3.connect(db_path)
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        print(f"[sqlite] {len(names)} tables: {names}")
        for name in names:
            cols = [(r[1], r[2]) for r in conn.execute(f'PRAGMA table_info("{name}")')]
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            print(f"  - {name}: rows={cnt} cols={cols}")

        # 行数对不代表值对：逐个核对关键列的实际落库值
        print("[values]")
        bad: list[str] = []

        def check(label: str, got, pred) -> None:
            good = bool(pred(got))
            if not good:
                bad.append(label)
            print(f"  [{'OK ' if good else 'BAD'}] {label}: {got!r}")

        try:
            check("orders.amount 是数值且等于 99.5",
                  conn.execute("SELECT amount FROM orders WHERE order_id=1").fetchone()[0],
                  lambda v: isinstance(v, (int, float)) and abs(v - 99.5) < 1e-6)
            check("orders.paid 布尔落成 0/1",
                  conn.execute("SELECT paid FROM orders WHERE order_id=1").fetchone()[0],
                  lambda v: v in (0, 1))
            check("orders.meta JSON 存成文本",
                  conn.execute("SELECT meta FROM orders WHERE order_id=1").fetchone()[0],
                  lambda v: isinstance(v, str) and '"k"' in v)
            check("huge_ids 最大无符号整数保精度（未被转 float）",
                  conn.execute("SELECT id FROM huge_ids WHERE label='max'").fetchone()[0],
                  lambda v: str(v) == "18446744073709551615")
            check("geo.pt 几何数据落成二进制",
                  conn.execute("SELECT pt FROM geo WHERE id=1").fetchone()[0],
                  lambda v: isinstance(v, (bytes, memoryview)))
            check("表名含空格被消毒为 order_detail",
                  names, lambda v: "order_detail" in v)
        except Exception as e:  # noqa: BLE001
            print(f"  [check error] {type(e).__name__}: {e}")
            bad.append("exception")

        if bad:
            ok = False
            print(f"[bad checks] {bad}")
        conn.close()

    print(f"[workdir] {workdir}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
