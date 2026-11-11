"""新旧两版 SQL 的结果集比对：判断重生成是否改变了答案。

只看 SQL 文本差异说明不了什么（别名、JOIN 写法都能变而结果不变）。
真正要回答的是"答案变没变"，所以两边都执行、比结果集。

判定（与 45 题金标准同口径）：
  same   结果集完全一致（忽略列名/别名，按行排序后比较）
  cols   行集一致但列集不同（一方多返或少返列）
  diff   实质不同（行数或取值不同）
  error  一方执行失败（记录哪边失败）
  skip   两版 SQL 文本完全相同，无需执行

用法：
  python compare_regen_results.py                 # 全量
  python compare_regen_results.py --domain finance
  python compare_regen_results.py --show 20
"""
import argparse
import json
import re
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).parent.parent
DB = {"finance": "backend/data/finance.db",
      "healthcare": "backend/data/healthcare.db",
      "telecom": "backend/data/telecom.db"}
DATA_DIR = Path(r"E:\吴组\题一数据\结构化数据")
DOMAINS = {"finance": ("金融", "merged_problems1_task.json"),
           "healthcare": ("医疗", "merged_problems2_task.json"),
           "telecom": ("通信", "merged_problems3_task.json")}

ROW_CAP = 5000      # 单次执行最多取这么多行，防宽表炸内存
QUERY_TIMEOUT_S = 25


def run_sql(conn: sqlite3.Connection, sql: str):
    """执行并返回 (rows, cols, err)。rows 已排序为可比较的形式。"""
    if not sql or not sql.strip():
        return None, None, "空 SQL"
    deadline = time.time() + QUERY_TIMEOUT_S

    def handler():
        return 1 if time.time() > deadline else 0
    conn.set_progress_handler(handler, 10_000)
    try:
        cur = conn.execute(sql)
        cols = tuple(d[0].lower() for d in (cur.description or []))
        rows = cur.fetchmany(ROW_CAP)
        conn.set_progress_handler(None, 0)
        if not rows:
            return [], cols, None
        # 统一成字符串元组后排序，消除浮点误差与列名差异
        normed = []
        for r in rows:
            normed.append(tuple("" if v is None else str(v).strip() for v in r))
        normed.sort()
        return normed, cols, None
    except Exception as e:
        conn.set_progress_handler(None, 0)
        return None, None, f"{type(e).__name__}: {str(e)[:90]}"


def rows_only(rows):
    """把行转成集合比较（忽略列顺序），用于判断行集是否一致"""
    if rows is None:
        return None
    out = []
    for r in rows:
        out.append(tuple(sorted(r)))
    out.sort()
    return out


def judge(old, new) -> str:
    (o_rows, o_cols, o_err) = old
    (n_rows, n_cols, n_err) = new
    if o_err and n_err:
        return "error"
    if o_err or n_err:
        return "error"
    if o_rows == n_rows and o_cols == n_cols:
        return "same"
    if rows_only(o_rows) == rows_only(n_rows):
        return "cols"
    return "diff"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--domain", default="")
    ap.add_argument("--show", type=int, default=12)
    ap.add_argument("--out", default="backend/data/_bench_history/regen_compare.json")
    args = ap.parse_args()

    new_sql, old_sql = {}, {}
    for dkey in DOMAINS:
        for base, dst in ((ROOT / "output" / "submission", new_sql),
                          (ROOT / "output" / "submission_bak_20261111", old_sql)):
            p = base / f"{dkey}.json"
            if not p.exists():
                continue
            for item in json.load(open(p, encoding="utf-8")):
                dst[(dkey, str(item["id"]))] = item.get("sql") or ""

    domains = [args.domain] if args.domain else list(DOMAINS)
    records = []
    for dkey in domains:
        conn = sqlite3.connect(DB[dkey])
        d, f = DOMAINS[dkey]
        problems = json.load(open(DATA_DIR / d / f, encoding="utf-8"))
        cnt = Counter()
        for p in problems:
            qid = str(p["id"])
            ns = new_sql.get((dkey, qid), "")
            os_ = old_sql.get((dkey, qid), "")
            if not ns:
                cnt["missing"] += 1
                continue
            if re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", ns)).strip() == \
               re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", os_)).strip():
                cnt["skip"] += 1
                continue
            v = judge(run_sql(conn, os_), run_sql(conn, ns))
            cnt[v] += 1
            records.append({"domain": dkey, "id": qid, "question": p["problem"],
                            "verdict": v, "old_sql": os_, "new_sql": ns})
        conn.close()
        total = sum(cnt.values())
        print(f"{dkey}: {total} 题｜same {cnt['same']}  cols {cnt['cols']}  "
              f"diff {cnt['diff']}  error {cnt['error']}｜文本相同 {cnt['skip']} 未生成 {cnt['missing']}")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    json.dump(records, open(args.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\n明细已写 {args.out}（共 {len(records)} 条有文本差异的题）")

    diff = [r for r in records if r["verdict"] == "diff"]
    if diff:
        print(f"\n=== 结果实质不同（前 {args.show}）===")
        for r in diff[: args.show]:
            print(f"[{r['domain']}/{r['id']}] {r['question'][:46]}")
            print(f"    OLD: {r['old_sql'][:110]}")
            print(f"    NEW: {r['new_sql'][:110]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
