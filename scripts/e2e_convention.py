"""端到端确认：domain 门控惯例层在真实 generate_sql 链路中生效。
跑 telecom(欠费/5G/地址)、healthcare(不受影响) 各一题，打印生成 SQL 与判定。"""
import asyncio
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from config import Config  # noqa: E402


def normalize(s):
    return re.sub(r"\s+", " ", (s or "").strip().rstrip(";")).lower()


def exec_rows(db, sql):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = c.execute(sql).fetchall()
    c.close()
    return rows


async def one(q):
    from core.text2sql import generate_sql, fix_sql
    from core.safety import validate_sql

    res = await generate_sql(q["question"], domain=q["domain"])
    sql, err = res.get("sql", ""), res.get("error")
    ok, msg = validate_sql(sql, domain=q["domain"])
    n = 0
    while not ok and err is None and n < 2:
        n += 1
        fx = await fix_sql(q["question"], sql, msg, domain=q["domain"])
        if fx.get("error") or not fx.get("sql"):
            break
        sql, ok, msg = fx["sql"], *validate_sql(fx["sql"], domain=q["domain"])
    verdict = "❌"
    db = Config.get_db_path(q["domain"])
    try:
        gen = exec_rows(db, sql)
        exp = exec_rows(db, q["expected_sql"])
        if normalize(sql) == normalize(q["expected_sql"]):
            verdict = "EXACT"
        elif gen == exp:
            verdict = "RESULT"
        elif len(gen) == len(exp):
            verdict = "rowcount"
        else:
            verdict = f"fail({len(gen)}vs{len(exp)}行)"
    except Exception as e:
        verdict = f"exec_err:{str(e)[:30]}"
    print(f"[{q['id']}] {q['domain']} {verdict}  {q['question'][:34]}")
    print(f"    SQL: {sql[:120]}")
    print(f"    EXP: {q['expected_sql'][:120]}")


async def main():
    bench = json.load(open("scripts/benchmark.json", encoding="utf-8"))
    ids = {"t01", "t02", "t04", "t08", "h12"}  # telecom 3题 + 地址 + healthcare 对照
    for q in bench:
        if q["id"] in ids:
            await one(q)


asyncio.run(main())