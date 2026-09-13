"""针对性验证规则 24/25：只跑受影响的排序/状态题（目标 t08/f14 + 防回归对照 f12/h08/t06/t13/h11）。"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.path.insert(0, str(Path(__file__).parent))
from ab_benchmark import gen_one, grade, BENCH_FILE  # noqa: E402

TARGET = {"t08", "f14", "f12", "h08", "t06", "t13", "h11"}


async def main():
    bench = json.load(open(BENCH_FILE, encoding="utf-8"))
    sel = [q for q in bench if q["id"] in TARGET]
    print(f"验证 {len(sel)} 题:", sorted(TARGET))
    for q in sel:
        try:
            d = await gen_one(q["question"], q["domain"])
            g = grade(q, d.get("sql", ""), d.get("error"))
        except Exception as e:  # noqa: BLE001
            d, g = {"sql": "", "error": ""}, {"verdict": "fail", "reason": str(e)[:60]}
        exp = q["expected_sql"]
        match = "[匹配参考]" if g["verdict"] in ("exact", "result") else f"[{g['verdict']}]"
        genok = d.get("sql") or f"(err:{d.get('error','')[:40]})"
        print(f"\n[{q['id']}] {match} {q['question'][:34]}")
        print(f"  GEN: {genok[:130]}")
        print(f"  EXP: {exp[:130]}")
        # 对目标两题专门核对语义
        if q["id"] in ("t08", "f14") and g["verdict"] in ("exact", "result"):
            print("  ✔ 目标题语义已命中参考答案")


asyncio.run(main())