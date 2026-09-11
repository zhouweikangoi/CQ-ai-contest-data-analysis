"""
非结构化数据批量问答生成脚本

用法：
  python batch_table_qa.py                    # 生成全部 787 题答案
  python batch_table_qa.py --task table_query # 只跑某个任务
  python batch_table_qa.py --limit 10         # 每任务只跑 10 题（测试用）

输出：backend/data/table_qa_results.json（带断点续跑，已答题目跳过）
"""
import json
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from core.table_qa import load_task_questions, TASK_FILES

API_URL = "http://127.0.0.1:8000/api/table-qa"
OUTPUT_FILE = Path(__file__).parent.parent / "backend" / "data" / "table_qa_results.json"

TASKS = ["table_query", "multi_step", "domain_ops"]


def load_existing() -> dict:
    """加载已有结果 {task: {qid: answer_info}}"""
    if OUTPUT_FILE.exists():
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_results(results: dict) -> None:
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)


def ask(question_id: str, question: str, task: str) -> dict:
    """调用 API 回答一题"""
    # 单题预算：大表 SQL 路线含超时重试（30s 快跑 + LLM 改写 + 90s 兜底），客户端留足
    resp = httpx.post(API_URL, json={
        "task": task,
        "question_id": question_id,
        "question": question,
    }, timeout=240, trust_env=False)  # 本地服务直连，避免被系统 HTTP_PROXY 劫持
    return resp.json()


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", type=str, default="", help="table_query/multi_step/domain_ops")
    parser.add_argument("--limit", type=int, default=0, help="每任务限制题数")
    args = parser.parse_args()

    results = load_existing()
    tasks = [args.task] if args.task else TASKS

    stats = {}
    for task in tasks:
        questions = load_task_questions(task)
        if args.limit:
            questions = questions[:args.limit]

        done = len(results.get(task, {}))
        print(f"\n{'='*60}")
        print(f"📊 {task}: 共 {len(questions)} 题，已完成 {done}")

        if task not in results:
            results[task] = {}

        ok = 0
        fail = 0
        for i, q in enumerate(questions):
            qid = str(q["id"])
            if qid in results[task]:
                continue  # 断点续跑

            print(f"  [{i+1}/{len(questions)}] {q['question'][:40]}...", end="", flush=True)
            try:
                resp = ask(qid, q["question"], task)
                answer = resp.get("answer", "")
                if resp.get("error") or not answer:
                    fail += 1
                    print(f" ❌ {resp.get('error', '空答案')[:40]}")
                else:
                    ok += 1
                    print(f" ✅ {answer[:40]}")
                results[task][qid] = {
                    "question": q["question"],
                    "answer": answer,
                    "route": resp.get("route", ""),
                    "sql": resp.get("sql", ""),
                    "result_rows": resp.get("result_rows", 0),
                    "error": resp.get("error"),
                }
            except Exception as e:
                fail += 1
                print(f" ❌ 请求失败: {str(e)[:50]}")
                results[task][qid] = {"question": q["question"], "answer": "", "error": str(e)}

            save_results(results)  # 每题保存，防丢失
            time.sleep(0.2)

        stats[task] = {"ok": ok, "fail": fail, "total": len(questions)}

    print(f"\n{'='*60}")
    print("📋 生成总结")
    for task, s in stats.items():
        rate = s["ok"] / s["total"] * 100 if s["total"] else 0
        print(f"  {task}: 成功 {s['ok']}/{s['total']} ({rate:.1f}%)，失败 {s['fail']}")
    print(f"  结果已保存: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
