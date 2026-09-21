"""
重跑 multi_step 失败题（直接调用核心函数，无需启动服务）

用法:
  python rerun_multi_step.py [默认重跑全部 5 道失败题]
  python rerun_multi_step.py --qid <id>   # 只重跑指定题

输出：就地更新 backend/data/table_qa_results.json 的 multi_step 字段
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from core.table_qa import answer_question, load_task_questions  # noqa: E402

OUTPUT_FILE = Path(__file__).parent.parent / "backend" / "data" / "table_qa_results.json"


def load_existing() -> dict:
    if OUTPUT_FILE.exists():
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_results(results: dict) -> None:
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)


async def run_one(task: str, q: dict) -> dict:
    return await answer_question(task, str(q["id"]), q["question"])


async def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--qid", type=str, default="")
    args = parser.parse_args()

    results = load_existing()
    multi = results.setdefault("multi_step", {})

    # 找失败题（有 error 或空答案）
    failing = [k for k, v in multi.items() if v.get("error") or not v.get("answer")]
    if args.qid:
        failing = [args.qid]

    # 用 task json 里的题目文本填充（仅当结果里缺 question 字段时）
    task_qs = {str(q["id"]): q for q in load_task_questions("multi_step")}

    print(f"待重跑 {len(failing)} 题: {failing}")
    ok = 0
    for qid in failing:
        q = task_qs.get(qid)
        if q is None:
            print(f"  [{qid}] 题目不存在，跳过")
            continue
        print(f"\n--- [{qid}] {q['question'][:60]} ...", flush=True)
        try:
            res = await run_one("multi_step", q)
            multi[qid] = {
                "question": q["question"],
                "answer": res.get("answer", ""),
                "route": res.get("route", ""),
                "sql": res.get("sql", ""),
                "code": res.get("code", ""),
                "result_rows": res.get("result_rows", 0),
                "error": res.get("error"),
            }
            if res.get("error") or not res.get("answer"):
                print(f"  ❌ error={res.get('error')} | answer={res.get('answer','')}")
            else:
                ok += 1
                print(f"  ✅ route={res.get('route')} | answer={res.get('answer')[:120]}")
                print(f"     sql={res.get('sql','')[:200]}")
        except Exception as e:  # noqa: BLE001
            multi[qid] = {"question": q["question"], "answer": "", "error": str(e)}
            print(f"  ❌ 异常: {str(e)[:120]}")
        save_results(results)

    print(f"\n本轮成功 {ok}/{len(failing)}。已保存: {OUTPUT_FILE}")


if __name__ == "__main__":
    asyncio.run(main())