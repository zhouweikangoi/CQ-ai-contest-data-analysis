"""单题 SQL 生成探针（不走完整评测，用于快速迭代提示词）

用法：
    python scripts/probe_sql.py telecom "统计每位客户的月度账单总额并排序"
    python scripts/probe_sql.py finance "统计每个客户经理名下客户的总资产" -n 3
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("domain")
    ap.add_argument("question")
    ap.add_argument("-n", "--times", type=int, default=1)
    args = ap.parse_args()

    from core.text2sql import generate_sql

    for i in range(args.times):
        r = await generate_sql(args.question, domain=args.domain)
        print(f"--- run {i + 1}")
        if r.get("error"):
            print("  ERROR:", r["error"])
        print(" ", " ".join((r.get("sql") or "").split()))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
