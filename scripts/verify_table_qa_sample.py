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
# 「第2行第2列的单元格内容是什么」——真值 = iloc[R-1, C-1]
RE_ROW_COL = re.compile(r"第\s*(\d+)\s*行[^。？?]{0,16}?第\s*(\d+)\s*列")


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
    ap.add_argument("--type", choices=["col", "cell", "both"], default="both",
                    help="col=只核验列名题，cell=只核验单元格题；两类口径不同，分开看才准")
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

    grand = {"checked": 0, "match": 0, "skip_html": 0, "skip_parse": 0,
             "strict": 0, "loose_only": 0}
    errors: list[tuple] = []

    for task in tasks:
        qs = load_task_questions(task)
        res = all_results.get(task, {})
        checked = match = skip_html = skip_parse = 0
        strict_hit = loose_only = 0

        for q in qs:
            qtext = q.get("question", "")
            m_col = RE_COL_NAME.search(qtext) if args.type in ("col", "both") else None
            m_cell = None if m_col else (
                RE_ROW_COL.search(qtext) if args.type in ("cell", "both") else None)
            if not m_col and not m_cell:
                continue
            table = get_table_text(task, q["id"]) or ""
            if "<table" in table.lower() and not html_ok:
                skip_html += 1
                continue
            try:
                df = parse_table(table)
            except Exception:
                skip_parse += 1
                continue
            if df.empty or len(df.columns) == 0:
                skip_parse += 1
                continue

            # 候选真值：首个是严格口径，其后是宽松口径。
            # 口径歧义来自题面本身——「第一行和第一列标志着数据编码的起点」时首列是索引，
            # 「第1列」可能指 columns[1]；同理首行可能是表头也可能是数据。两种都算对，分开统计。
            cands: list[str] = []
            if m_col:
                idx = int(m_col.group(1)) - 1
                if idx < len(df.columns):
                    cands.append(norm(df.columns[idx]))
                if idx + 1 < len(df.columns):
                    cands.append(norm(df.columns[idx + 1]))
            else:
                r = int(m_cell.group(1)) - 1
                c = int(m_cell.group(2)) - 1
                if r < len(df) and c < len(df.columns):
                    cands.append(norm(df.iloc[r, c]))

            if not cands:
                skip_parse += 1
                continue

            got = norm(res.get(q["id"], {}).get("answer", ""))
            checked += 1
            if got == cands[0]:
                match += 1
                strict_hit += 1
            elif got in cands[1:]:
                match += 1
                loose_only += 1
            elif len(errors) < args.show_errors:
                errors.append((task, q["id"], q["question"][:46], cands[0], got))

        if checked:
            print(f"{task}: 可核验 {checked} 题，一致 {match}（{match/checked*100:.1f}%）"
                  f"｜严格口径 {strict_hit}、仅宽松口径命中 {loose_only}"
                  f"｜跳过 HTML {skip_html}、解析失败 {skip_parse}")
        else:
            print(f"{task}: 无可核验题（跳过 HTML {skip_html}、解析失败 {skip_parse}）")
        grand["checked"] += checked
        grand["match"] += match
        grand["strict"] += strict_hit
        grand["loose_only"] += loose_only
        grand["skip_html"] += skip_html
        grand["skip_parse"] += skip_parse

    if grand["checked"]:
        print(f"\n合计：可程序化核验 {grand['checked']} 题，一致 {grand['match']}"
              f"（{grand['match']/grand['checked']*100:.1f}%）"
              f"｜严格口径 {grand['strict']}（{grand['strict']/grand['checked']*100:.1f}%）")

    if errors:
        print("\n不一致明细（前 %d 条）：" % len(errors))
        for task, qid, q, truth, got in errors:
            print(f"  [{task}/{qid}] {q}")
            print(f"     真值={truth!r}  系统={got!r}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
