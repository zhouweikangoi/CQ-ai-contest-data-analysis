"""重验 t08/f14（few-shot 入库后）。"""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "backend")); sys.path.insert(0, str(Path(__file__).parent))
from ab_benchmark import gen_one, grade, BENCH_FILE

TARGET = {"t08", "f14"}

async def main():
    bench = json.load(open(BENCH_FILE, encoding="utf-8"))
    for q in [x for x in bench if x["id"] in TARGET]:
        try:
            d = await gen_one(q["question"], q["domain"])
            g = grade(q, d.get("sql",""), d.get("error"))
        except Exception as e:
            d, g = {"sql":"","error":""}, {"verdict":"fail","reason":str(e)[:60]}
        print(f"\n[{q['id']}] [{g['verdict']}] {q['question'][:30]}")
        print(f"  GEN: {d.get('sql') or 'ERR:'+str(d.get('error',''))[:60]}")
        print(f"  EXP: {q['expected_sql'][:140]}")

asyncio.run(main())