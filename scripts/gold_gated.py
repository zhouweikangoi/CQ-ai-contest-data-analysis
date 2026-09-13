"""补跑金标准确认（方案1 门控后）：不覆盖官方 benchmark_results.json，
独立写到 backend/data/gold_gated_results.json，与 A/B 的 A(完整) 对比看是否回归。"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from ab_benchmark import gen_one, grade, BENCH_FILE  # noqa: E402

OUT = Path(__file__).parent.parent / "backend" / "data" / "gold_gated_results.json"


async def run():
    questions = json.load(open(BENCH_FILE, encoding="utf-8"))
    results = []
    for i, q in enumerate(questions):
        try:
            d = await gen_one(q["question"], q["domain"])
            g = grade(q, d.get("sql", ""), d.get("error"))
        except Exception as e:  # noqa: BLE001
            d, g = {"sql": "", "error": ""}, {"verdict": "fail", "reason": str(e)[:60]}
        results.append({**q, "generated_sql": d.get("sql", ""), "verdict": g["verdict"], "reason": g.get("reason", "")})
        mk = {"exact": "✅", "result": "✅", "rowcount": "🟡"}.get(g["verdict"], "❌")
        print(f"[{i+1}/45] {q['domain']} {mk} {q['question'][:30]}")
        if sum(1 for r in results if r["verdict"] in ("exact", "result")) % 10 == 0:
            pass
    json.dump(results, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    n = len(results)
    ex = sum(1 for r in results if r["verdict"] == "exact")
    rk = sum(1 for r in results if r["verdict"] in ("exact", "result"))
    rc = sum(1 for r in results if r["verdict"] == "rowcount")
    print(f"\n门控后 45 题：exact {ex}({ex/n*100:.1f}%) | 结果一致 {rk}({rk/n*100:.1f}%) | rowcount {rc} | fail {n-rk-rc}")
    old = json.load(open(Path(__file__).parent.parent / "backend/data/ab_benchmark_results.json", encoding="utf-8"))
    a = old["A"]
    aa = {x["id"]: x for x in a}
    print("与 A/B A(完整 71.1%) 对比:")
    for r in results:
        o = aa[r["id"]]
        if (o["verdict"] in ("exact", "result")) != (r["verdict"] in ("exact", "result")):
            print(f"   A[{r['id']}]{'OK' if o['verdict'] in ('exact','result') else o['verdict']} -> 门控{'' if r['verdict'] in ('exact','result') else r['verdict']} : {r['question'][:26]}")


asyncio.run(run())