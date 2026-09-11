"""
非结构化 787 题答案 → 提交格式导出

用法: python export_table_qa_submit.py
输出: output/题一_非结构化/{table_query,multi_step,domain_ops}_result.json
      格式与赛题 task 文件同构：[{id, question, answer}]
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

BASE = Path(__file__).parent.parent
RESULTS = BASE / "backend" / "data" / "table_qa_results.json"
DATA_DIR = BASE / "赛题1：智能数据分析系统" / "非结构化数据"
OUT_DIR = BASE / "output" / "题一_非结构化"

TASKS = {
    "table_query": "Table_Query_task.json",
    "multi_step": "Multi-step_Retrieval_task.json",
    "domain_ops": "Table_Domain-specific_Operations_task.json",
}


def main() -> None:
    results = json.loads(RESULTS.read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for task, task_file in TASKS.items():
        questions = json.loads((DATA_DIR / task_file).read_text(encoding="utf-8"))
        answers = results.get(task, {})
        out = []
        missing = 0
        for q in questions:
            item = answers.get(str(q["id"]), {})
            answer = (item.get("answer") or "").strip()
            if not answer:
                missing += 1
            out.append({"id": q["id"], "question": q["question"], "answer": answer})
        path = OUT_DIR / f"{task}_result.json"
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"✅ {path.name}: {len(out)} 题（空答案 {missing}）")

    print(f"\n输出目录: {OUT_DIR}")


if __name__ == "__main__":
    main()
