"""
结构化数据批量生成脚本：为全部 680 道考题生成 SQL，输出提交文件

用法：
  python batch_sql_submit.py                   # 全部 680 题
  python batch_sql_submit.py --domain finance  # 只跑金融
  python batch_sql_submit.py --limit 10        # 每域只跑 10 题

输出：output/submission/ 目录，每域一个 json（id, problem, sql）
"""
import json
import sys
import time
import shutil
from pathlib import Path

import httpx

API_URL = "http://127.0.0.1:8000/api/chat"
DATA_DIR = Path(r"E:\吴组\题一数据\结构化数据")
OUTPUT_DIR = Path(__file__).parent.parent / "output" / "submission"

DOMAINS = {
    "finance": {"dir": "金融", "task": "merged_problems1_task.json", "label": "金融"},
    "healthcare": {"dir": "医疗", "task": "merged_problems2_task.json", "label": "医疗"},
    "telecom": {"dir": "通信", "task": "merged_problems3_task.json", "label": "通信"},
}


def load_problems(domain_dir: str, task_file: str) -> list[dict]:
    path = Path(domain_dir) / task_file
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def ask(question: str, domain: str) -> dict:
    """调用系统生成 SQL"""
    resp = httpx.post(API_URL, json={"question": question, "domain": domain}, timeout=120)
    return resp.json()


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", type=str, default="", help="finance/healthcare/telecom")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    domains = [args.domain] if args.domain else list(DOMAINS.keys())

    summary = {}
    for dkey in domains:
        info = DOMAINS[dkey]
        problems = load_problems(DATA_DIR / info["dir"], info["task"])
        if args.limit:
            problems = problems[:args.limit]

        # 断点续跑：加载已有提交文件
        out_path = OUTPUT_DIR / f"{dkey}.json"
        existing = {}
        if out_path.exists():
            with open(out_path, "r", encoding="utf-8") as f:
                for item in json.load(f):
                    if item.get("sql"):
                        existing[str(item["id"])] = item["sql"]

        print(f"\n{'='*60}")
        print(f"📊 {info['label']} ({dkey}): 共 {len(problems)} 题，已完成 {len(existing)}")

        ok = 0
        fail = 0
        results = []
        for i, p in enumerate(problems):
            qid = str(p["id"])
            problem = p["problem"]
            clean = problem.replace("，请输出对应SQL语句", "").replace("请输出对应SQL语句", "")

            # 断点续跑
            if qid in existing:
                results.append({"id": p["id"], "problem": problem, "sql": existing[qid]})
                ok += 1
                continue

            print(f"  [{i+1}/{len(problems)}] {clean[:45]}...", end="", flush=True)
            try:
                resp = ask(clean, dkey)
                sql = resp.get("sql", "")
                if resp.get("error") or not sql:
                    fail += 1
                    print(f" ❌ {resp.get('error', '空SQL')[:40]}")
                    results.append({"id": p["id"], "problem": problem, "sql": ""})
                else:
                    ok += 1
                    print(f" ✅")
                    results.append({"id": p["id"], "problem": problem, "sql": sql})
            except Exception as e:
                fail += 1
                print(f" ❌ {str(e)[:50]}")
                results.append({"id": p["id"], "problem": problem, "sql": ""})

            # 每 10 题保存一次
            if (i + 1) % 10 == 0:
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(results, f, ensure_ascii=False, indent=1)
            time.sleep(0.2)

        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=1)
        summary[dkey] = {"ok": ok, "fail": fail, "total": len(problems)}

    print(f"\n{'='*60}")
    print("📋 生成总结")
    for dkey, s in summary.items():
        rate = s["ok"] / s["total"] * 100 if s["total"] else 0
        print(f"  {dkey}: 成功 {s['ok']}/{s['total']} ({rate:.1f}%)，失败 {s['fail']}")
    print(f"  输出目录: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
