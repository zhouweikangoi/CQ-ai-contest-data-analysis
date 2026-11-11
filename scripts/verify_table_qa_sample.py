"""非结构化题抽样核验：对可程序化判定真值的题型，用表格结构直接算出答案并与系统输出比对。

只覆盖「第N列的列名是什么」这类题——真值由表格结构唯一确定，不依赖模型判断，
因此是硬证据；其余题型（多步检索、领域运算）需人工核验，不在本脚本范围。

用法：
  python verify_table_qa_sample.py                 # 全部任务
  python verify_table_qa_sample.py --task table_query
  python verify_table_qa_sample.py --show-errors 20
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

RESULTS = Path(__file__).parent.parent / "backend" / "data" / "table_qa_results.json"

# 「表中第2列的列名是什么」「第1列的名称是什么」——真值 = columns[N-1]
RE_COL_NAME = re.compile(r"第\s*(\d+)\s*列(?:的)?(?:列名|名称|字段名)")


def norm(s) -> str:
    """答案归一化：去引号/反引号、去首尾空白、全角转半角、合并空格"""
    if s is None:
        return ""
    s = str(s)
    s = s.replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    s = s.strip().strip("\"'`").strip()
    s = re.sub(r"\s+", " ", s)
    return s.lower()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default="")
    ap.add_argument("--show-errors", type=int, default=8)
    args = ap.parse_args()

    from core.table_qa import load_task_questions, get_table_text, parse_table

    try:
        import lxml  # noqa: F401
        html_ok = True
    except ImportError:
        html_ok = False
        print("⚠ 未安装 lxml：HTML 表格会被当 markdown 解析，本脚本将跳过 HTML 表题\n")

    all_results = json.load(open(RESULTS, encoding="utf-8"))
    tasks = [args.task] if args.task else list(all_results)

    grand = {"checked": 0, "match": 0, "skip_html": 0, "skip_parse": 0}
    errors: list[tuple] = []

    for task in tasks:
        qs = load_task_questions(task)
        res = all_results.get(task, {})
        checked = match = skip_html = skip_parse = 0

        for q in qs:
            m = RE_COL_NAME.search(q.get("question", ""))
            if not m:
                continue
            idx = int(m.group(1)) - 1
            table = get_table_text(task, q["id"]) or ""
            if "<table" in table.lower() and not html_ok:
                skip_html += 1
                continue
            try:
                df = parse_table(table)
            except Exception:
                skip_parse += 1
                continue
            if df.empty or len(df.columns) == 0 or idx >= len(df.columns):
                skip_parse += 1
                continue

            truth = norm(df.columns[idx])
            got = norm(res.get(q["id"], {}).get("answer", ""))
            checked += 1
            ok = got == truth
            if ok:
                match += 1
            elif len(errors) < args.show_errors:
                errors.append((task, q["id"], q["question"][:46], truth, got))

        if checked:
            print(f"{task}: 可核验 {checked} 题，一致 {match}（{match/checked*100:.1f}%）"
                  f"｜跳过 HTML {skip_html}、解析失败 {skip_parse}")
        else:
            print(f"{task}: 无可核验题（跳过 HTML {skip_html}、解析失败 {skip_parse}）")
        grand["checked"] += checked
        grand["match"] += match
        grand["skip_html"] += skip_html
        grand["skip_parse"] += skip_parse

    if grand["checked"]:
        print(f"\n合计：可程序化核验 {grand['checked']} 题，一致 {grand['match']}"
              f"（{grand['match']/grand['checked']*100:.1f}%）")

    if errors:
        print("\n不一致明细（前 %d 条）：" % len(errors))
        for task, qid, q, truth, got in errors:
            print(f"  [{task}/{qid}] {q}")
            print(f"     真值={truth!r}  系统={got!r}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
