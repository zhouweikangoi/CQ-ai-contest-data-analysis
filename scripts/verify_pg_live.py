"""真实 PostgreSQL 实例导入验证（端到端，走 psycopg2 真连接）

与 backend/tests/test_db_dialect.py 的区别：
  单测用假驱动，验证「给定驱动返回 X → 落库是否正确」；
  本脚本连真实实例，验证驱动到底返回什么、真实列类型映射是否对得上、
  行数与源表是否一致。

用法：
  python scripts/verify_pg_live.py --port 5433 --user postgres --password "" --database demo

前置：实例已按 scripts/seed_pg_live.sql 建好测试表。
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

# 只在探针阶段探测这些列，用来展示「驱动到底给了什么 Python 类型」
WIDE_COLUMNS = [
    "c_numeric", "c_uuid", "c_json", "c_jsonb", "c_int_arr", "c_bool_arr",
    "c_interval", "c_date", "c_time", "c_timetz", "c_ts", "c_tstz",
    "c_bytea", "c_inet", "c_cidr", "c_macaddr", "c_bool", "c_char",
    "c_varchar", "c_text", "c_real", "c_double", "c_money", "c_point",
    "c_int8", "c_int2",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5433)
    ap.add_argument("--user", default="postgres")
    ap.add_argument("--password", default="")
    ap.add_argument("--database", default="demo")
    ap.add_argument("--keep", action="store_true", help="保留临时 sqlite 文件")
    args = ap.parse_args()

    from config import Config
    from core import importer as imp

    workdir = Path(tempfile.mkdtemp(prefix="live-pg-"))
    db_path = workdir / "demo.db"
    Config.get_db_path = staticmethod(lambda domain: str(db_path))

    print(f"[connect] {args.user}@{args.host}:{args.port}/{args.database}")

    # ── 驱动层探针：先证明 psycopg2 到底返回什么 Python 类型 ──
    probe = None
    src_counts: dict[str, int] = {}
    try:
        import psycopg2

        probe = psycopg2.connect(
            host=args.host, port=args.port, user=args.user,
            password=args.password, dbname=args.database, connect_timeout=5,
        )
        pcur = probe.cursor()
        print(f"[driver] psycopg2 {psycopg2.__version__.split()[0]}, "
              f"server {probe.server_version}")

        pcur.execute("SELECT * FROM pg_orders ORDER BY id LIMIT 1")
        cols = [d[0] for d in pcur.description]
        row = pcur.fetchone()
        print("[driver] pg_orders 列的实际返回类型:")
        for name, val in zip(cols, row):
            print(f"    {name:12s} {type(val).__name__:12s} {val!r}")

        pcur.execute(f"SELECT {', '.join(WIDE_COLUMNS)} FROM pg_wide_types LIMIT 1")
        row = pcur.fetchone()
        print("[driver] pg_wide_types 的类型分布（sqlite3 只认 "
              "None/int/float/str/bytes）:")
        for name, val in zip(WIDE_COLUMNS, row):
            ok = isinstance(val, (type(None), int, float, str, bytes))
            print(f"    {name:11s} {type(val).__name__:12s} "
                  f"{'可直接绑定' if ok else '需转换'}  {str(val)[:40]!r}")

        # 源库行数基准：导入后逐表比对，行数不对就是丢数据
        pcur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
        for (t,) in pcur.fetchall():
            pcur.execute(f'SELECT COUNT(*) FROM "{t}"')
            src_counts[t] = pcur.fetchone()[0]
    except Exception as e:  # noqa: BLE001
        print(f"    [probe failed] {type(e).__name__}: {e}")
    finally:
        if probe is not None:
            probe.close()

    result = imp.import_from_postgresql(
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
    print(f"[tables] {[(t['name'], t['rows']) for t in result['tables']]}")
    for f in result["failed"]:
        ok = False
        print(f"[FAILED] {f['table']}: {f['error']}")

    bad: list[str] = []

    def check(label: str, got, pred) -> None:
        good = bool(pred(got))
        if not good:
            bad.append(label)
        print(f"  [{'OK ' if good else 'BAD'}] {label}: {got!r}")

    if db_path.exists():
        conn = sqlite3.connect(db_path)
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        print(f"[sqlite] {len(names)} tables: {names}")
        for name in names:
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            print(f"  - {name}: rows={cnt}")

        # ── 1. 行数必须与源库一致（丢行是最难被发现的问题） ──
        print("[rows] 与源库行数比对:")
        for src, cnt in sorted(src_counts.items()):
            safe = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in src)
            got = conn.execute(
                f'SELECT COUNT(*) FROM "{safe}"').fetchone()[0] \
                if safe in names else None
            check(f"{src} 行数 {cnt}", got, lambda v, c=cnt: v == c)

        # ── 2. 值类型转换：驱动原生对象是否被正确压平 ──
        print("[values] 驱动类型压平结果:")
        try:
            row = conn.execute(
                "SELECT order_no, amount, paid, meta, tags, dur, created_at, raw, ip "
                "FROM pg_orders WHERE id=1").fetchone()
            check("uuid 落成字符串",
                  row[0], lambda v: v == "11111111-1111-4111-8111-111111111111")
            check("numeric(12,2) 落成数值 99.5",
                  row[1], lambda v: isinstance(v, (int, float)) and abs(v - 99.5) < 1e-9)
            check("boolean 落成 0/1",
                  row[2], lambda v: v in (0, 1))
            check("jsonb 落成 JSON 文本",
                  row[3], lambda v: isinstance(v, str) and '"k"' in v)
            check("text[] 落成 JSON 数组文本",
                  row[4], lambda v: isinstance(v, str) and "red" in v and "[" in v)
            check("interval 落成可读文本",
                  row[5], lambda v: isinstance(v, str) and "day" in v)
            check("timestamptz 落成不早于 2026-03-01 的字符串",
                  row[6], lambda v: isinstance(v, str) and v >= "2026-03-01")
            check("bytea 落成二进制",
                  row[7], lambda v: isinstance(v, (bytes, memoryview)))
            check("inet 落成字符串",
                  row[8], lambda v: isinstance(v, str) and v.startswith("192.168"))
        except Exception as e:  # noqa: BLE001
            print(f"  [check error] {type(e).__name__}: {e}")
            bad.append("pg_orders exception")

        # ── 3. 宽类型表：一列一类型，逐列看有没有被压成 "None" / "" ──
        print("[wide] 26 种类型落库检查:")
        try:
            cols = ", ".join(f'"{c}"' for c in WIDE_COLUMNS)
            got = dict(zip(WIDE_COLUMNS, conn.execute(
                f"SELECT {cols} FROM pg_wide_types WHERE id=1").fetchone()))
            check("numeric(20,4)=12345.6789",
                  got["c_numeric"], lambda v: isinstance(v, (int, float))
                  and abs(v - 12345.6789) < 1e-6)
            check("int8 上限 9223372036854775807 保精度",
                  got["c_int8"], lambda v: v == 9223372036854775807)
            check("int2=32767", got["c_int2"], lambda v: v == 32767)
            check("real/double 是浮点",
                  (got["c_real"], got["c_double"]),
                  lambda v: all(isinstance(x, (int, float)) for x in v))
            check("char(5) 去掉补空格后为 AB",
                  got["c_char"], lambda v: isinstance(v, str) and v.strip() == "AB")
            check("中文文本未乱码",
                  got["c_text"], lambda v: v == "世界")
            check("money 未变成 None", got["c_money"], lambda v: v is not None)
            check("point 未变成 None", got["c_point"], lambda v: v is not None)
            check("macaddr 未变成 None", got["c_macaddr"], lambda v: v is not None)
            check("cidr 未变成 None", got["c_cidr"], lambda v: v is not None)
            check("int[] 落成 JSON 文本",
                  got["c_int_arr"], lambda v: isinstance(v, str) and "1" in v)
            # 全表没有一列是 "None" 字面量（那是 _coerce_value 兜底 str(v) 走歪的信号）
            literal_none = [k for k, v in got.items() if v == "None"]
            check("无列被压成 'None' 字面量", literal_none, lambda v: v == [])
        except Exception as e:  # noqa: BLE001
            print(f"  [check error] {type(e).__name__}: {e}")
            bad.append("pg_wide_types exception")

        # ── 3.5 声明类型 vs 实际存储类型 ──────────────────────────
        # 这一节抓的是「类型声明在说谎」：列声明为 REAL/INTEGER，实际存进去的
        # 却是文本。SQLite 是动态类型，不会拒绝，但此后 SUM()/AVG() 会把这些
        # 值当 0 处理 —— 聚合静默出错，不报任何异常。这比导入失败更难发现。
        print("[typeof] 声明类型 vs 实际存储类型:")
        try:
            decl = {r[1]: (r[2] or "").upper() for r in conn.execute(
                'PRAGMA table_info("pg_wide_types")')}
            lying = []
            for name in WIDE_COLUMNS + ["id"]:
                got = conn.execute(
                    f'SELECT typeof("{name}") FROM "pg_wide_types" WHERE id=1'
                ).fetchone()[0]
                d = decl.get(name, "")
                numeric_decl = d in ("INTEGER", "REAL")
                mismatch = numeric_decl and got == "text"
                if mismatch:
                    lying.append(f"{name}(声明{d}→存{got})")
                flag = "  <-- 声明为数值却存了文本" if mismatch else ""
                print(f"    {name:11s} 声明 {d:8s} 实际 {got:8s}{flag}")
            check("没有数值列退化成文本（否则 SUM 静默为 0）",
                  lying, lambda v: v == [])
        except Exception as e:  # noqa: BLE001
            print(f"  [check error] {type(e).__name__}: {e}")
            bad.append("typeof exception")

        # ── 4. uuid 主键表：不能插自增 id，也不能把 uuid 当整数 ──
        print("[uuid_pk]")
        try:
            pk_cols = [(r[1], r[2]) for r in conn.execute(
                'PRAGMA table_info("pg_uuid_pk")')]
            id_type = dict(pk_cols).get("id")
            # uuid 列若被建成 INTEGER PRIMARY KEY，uuid 文本会落成 0 并互相撞号
            check("uuid 主键列落成 TEXT 而非 INTEGER",
                  id_type, lambda v: v is not None and v.upper() != "INTEGER")
            check("没有多出 autoincrement 列（列名仍为 id/label）",
                  [c for c, _ in pk_cols], lambda v: v == ["id", "label"])
            ids = [r[0] for r in conn.execute(
                'SELECT id FROM "pg_uuid_pk" ORDER BY label')]
            check("uuid 值完整保真", ids, lambda v: v == [
                "55555555-5555-4555-8555-555555555555",
                "66666666-6666-4666-8666-666666666666"])
        except Exception as e:  # noqa: BLE001
            print(f"  [check error] {type(e).__name__}: {e}")
            bad.append("pg_uuid_pk exception")

        # ── 5. 全 NULL 表：NULL 不能被写成 0 / "" / "None" ──
        print("[nulls]")
        try:
            nulls = conn.execute(
                'SELECT n_num, n_uuid, n_jsonb, n_arr, n_ts, n_bool '
                'FROM "pg_all_nulls" WHERE id=1').fetchone()
            check("六列全为 SQL NULL", nulls, lambda v: all(x is None for x in v))
        except Exception as e:  # noqa: BLE001
            print(f"  [check error] {type(e).__name__}: {e}")
            bad.append("pg_all_nulls exception")

        # ── 6. 表名边界 ──
        print("[names]")
        check("含空格表名消毒为 order_detail", names,
              lambda v: "order_detail" in v)
        check("大写表名大小写保留", names, lambda v: "UpperTable" in v)
        check("order_detail 两行都在",
              conn.execute('SELECT COUNT(*) FROM "order_detail"').fetchone()[0],
              lambda v: v == 2)
        check("order_detail.price 数值正确",
              conn.execute(
                  'SELECT price FROM "order_detail" WHERE qty=2').fetchone()[0],
              lambda v: isinstance(v, (int, float)) and abs(v - 19.99) < 1e-9)

        if bad:
            ok = False
            print(f"[bad checks] {len(bad)} 项: {bad}")
        conn.close()
    else:
        ok = False
        print("[FAIL] 本地 sqlite 文件未生成——导入完全失败")

    print(f"[workdir] {workdir}")
    if not args.keep and workdir.exists():
        import shutil
        shutil.rmtree(workdir, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
