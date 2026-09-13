"""稳定性抽查：f07/f10 各连跑3次，看是否单次噪声。"""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent / "backend")); sys.path.insert(0, str(Path(__file__).parent))
from ab_benchmark import gen_one, grade, BENCH_FILE

TARGET = {"f07", "f10"}

async def main():
    bench = json.load(open(BENCH_FILE, encoding="utf-8"))
    for q in [x for x in bench if x["id"] in TARGET]:
        print(f"[{q['id']}] {q['question'][:30]}")
        for k in range(1, 4):
            d = await gen_one(q["question"], q["domain"])
            g = grade(q, d.get("sql",""), d.get("error"))
            print(f"   run{k}: {g['verdict']:8} {d.get('sql') or ''}".rstrip()[:110])
asyncio.run(main())