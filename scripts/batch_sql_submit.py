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
from pathlib import Path

# 确保 backend 在 import 路径中（直接调用核心函数需要）
sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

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
    """调用系统生成 SQL（直接调用核心函数，不依赖 HTTP 服务）"""
    import asyncio
    from core.text2sql import generate_sql, fix_sql
    from core.safety import validate_sql

    async def _ask():
        result = await generate_sql(question, domain=domain)
        if result["error"] or not result["sql"]:
            return result
        sql = result["sql"]
        ok, err_msg = validate_sql(sql, domain=domain)
        fix_history: list[dict] = []
        fix_attempts = 0
        while not ok and fix_attempts < 2:
            fix_attempts += 1
            fix_result = await fix_sql(question, sql, err_msg, domain=domain,
                                       history=fix_history if fix_history else None)
            if fix_result["error"] or not fix_result["sql"]:
                break
            fix_history.append({"sql": sql, "error": err_msg})
            sql = fix_result["sql"]
            ok, err_msg = validate_sql(sql, domain=domain)
        if not ok:
            return {"sql": sql, "error": f"SQL 安全校验未通过: {err_msg}"}
        return {"sql": sql, "error": None}

    return asyncio.run(_ask())


def save_merged(out_path: Path, results: list[dict]) -> None:
    """把 results 合并进已有文件再落盘。

    分片跑时 results 只覆盖本次遍历到的题（可能前 N 题全是断点续跑命中），
    直接覆盖写会把文件里剩余条目抹掉，因此必须先读旧文件再合并。
    """
    merged: dict[str, dict] = {}
    if out_path.exists():
        try:
            with open(out_path, "r", encoding="utf-8") as f:
                for item in json.load(f):
                    merged[str(item["id"])] = item
        except Exception:
            pass
    for item in results:
        merged[str(item["id"])] = item
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(list(merged.values()), f, ensure_ascii=False, indent=1)


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", type=str, default="", help="finance/healthcare/telecom")
    parser.add_argument("--limit", type=int, default=0)
    # 分片跑：单进程长跑会因模型/tensor 累积耗尽内存（实测 ~200 题后 OOM 被杀）。
    # 外层循环反复调用本脚本，--max-new 控制单进程最多新生成多少题，达到即退出。
    parser.add_argument("--max-new", type=int, default=0, help="本次最多新生成多少题（0=不限）")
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
        new_done = 0
        partial = False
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

            new_done += 1
            if args.max_new and new_done >= args.max_new:
                save_merged(out_path, results)
                print(f"\n  ⏸ 本段新生成 {new_done} 题（--max-new），落盘后退出")
                partial = True
                break

            # 每 10 题保存一次
            if (i + 1) % 10 == 0:
                save_merged(out_path, results)
            time.sleep(0.2)

        save_merged(out_path, results)
        summary[dkey] = {"ok": ok, "fail": fail, "total": len(problems), "partial": partial}

    print(f"\n{'='*60}")
    print("📋 生成总结")
    for dkey, s in summary.items():
        rate = s["ok"] / s["total"] * 100 if s["total"] else 0
        print(f"  {dkey}: 成功 {s['ok']}/{s['total']} ({rate:.1f}%)，失败 {s['fail']}")
    print(f"  输出目录: {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
