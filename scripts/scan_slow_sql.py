"""
慢 SQL 扫描：把已生成的提交 SQL 逐条实测，找出"正确但慢/超时"的题。

背景：SQLite 没有执行超时保护时，相关子查询（外层每一行都重跑一次子查询）
会让单题从亚秒级变成 1~2 分钟——金融"预警组合最新一期"题实测 87~99s，
而同样数据的聚合写法只要 0.08s。慢的根因是写法，不是数据量。
主办方评测和我们的批量验证都会因此超时，所以提交前必须逐条实测。

用法：
  python scan_slow_sql.py                 # 扫描 output/题一_结构化/*_result.json
  python scan_slow_sql.py --threshold 1   # 只报告耗时超过 1s 的题（默认 1s）
  python scan_slow_sql.py --budget 20     # 单题实测预算（秒，默认 20）

输出：output/slow_sql_report.json（供逐题改写跟进）
"""
import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from config import Config  # noqa: E402

SUBMIT_DIR = Path(__file__).parent.parent / "output" / "题一_结构化"
REPORT_FILE = Path(__file__).parent.parent / "output" / "slow_sql_report.json"

WORKLOAD = [("金融", "finance"), ("医疗", "healthcare"), ("通信", "telecom")]


def _subqueries(sql: str) -> list[str]:
    """按括号配对提取所有 (SELECT ...) 子查询文本"""
    out, i = [], 0
    up = sql.upper()
    while True:
        m = re.search(r"\(\s*SELECT", up[i:])
        if not m:
            break
        start = i + m.start()
        depth, j = 0, start
        while j < len(sql):
            if sql[j] == "(":
                depth += 1
            elif sql[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        out.append(sql[start:j + 1])
        i = start + 1
    return out


# 相关子查询特征：子查询里引用了外层查询定义的表别名（如 rm.portfolio_id）
_ALIAS_RE = re.compile(
    r"\b(?:FROM|JOIN)\s+[\"`\[]?(\w+)[\"`\]]?\s+(?:AS\s+)?([A-Za-z_]\w*)", re.I)
_KEYWORDS = {"on", "where", "group", "order", "left", "right", "inner", "outer",
             "cross", "join", "limit", "using", "as", "and", "or", "set", "select",
             "union", "having", "values"}


def looks_correlated(sql: str) -> bool:
    """粗判是否含相关子查询（SQLite 会对每行重复执行 → O(N²) 慢查询主因）。

    注意是启发式：只看"子查询引用了外层别名"，可能有个别误报，
    真正判定以实测耗时为准。"""
    aliases = {m.group(2).lower() for m in _ALIAS_RE.finditer(sql)
               if m.group(2).lower() not in _KEYWORDS}
    if not aliases:
        return False
    for sub in _subqueries(sql):
        for a in aliases:
            if not re.search(r"\b%s\." % re.escape(a), sub):
                continue
            # 子查询自己定义了同名别名 → 不算相关
            if re.search(r"\b(?:FROM|JOIN)\s+[\"`\[]?\w+[\"`\]]?\s+(?:AS\s+)?%s\b"
                         % re.escape(a), sub, re.I):
                continue
            return True
    return False


def measure(conn: sqlite3.Connection, sql: str, budget: float) -> tuple[str, float, str]:
    """实测一条 SQL，返回 (状态, 耗时, 说明)"""
    deadline = time.monotonic() + budget
    conn.set_progress_handler(
        lambda: 1 if time.monotonic() > deadline else 0, 100000)
    t0 = time.monotonic()
    try:
        cur = conn.execute(sql)
        rows = cur.fetchall()
        return "ok", time.monotonic() - t0, f"{len(rows)} 行"
    except Exception as e:
        msg = str(e)
        if "interrupt" in msg.lower():
            return "timeout", time.monotonic() - t0, f">{budget:g}s 未跑完"
        return "error", time.monotonic() - t0, msg[:80]
    finally:
        conn.set_progress_handler(None, 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=float, default=1.0, help="报告阈值（秒）")
    ap.add_argument("--budget", type=float, default=20.0, help="单题实测预算（秒）")
    args = ap.parse_args()

    report, total = [], 0
    worst = []
    for domain_cn, domain in WORKLOAD:
        path = SUBMIT_DIR / f"{domain_cn}_result.json"
        if not path.exists():
            print(f"  跳过（文件不存在）: {path.name}")
            continue
        items = json.loads(path.read_text(encoding="utf-8"))
        conn = sqlite3.connect(
            f"file:{Config.get_db_path(domain)}?mode=ro", uri=True)
        slow = timeout = error = 0
        print(f"\n{'='*66}\n📊 {domain_cn}（{len(items)} 题）")

        for it in items:
            total += 1
            qid, problem, sql = it.get("id"), it.get("problem", ""), it.get("sql", "")
            if not sql.strip():
                error += 1
                print(f"  [{qid}] ❌ 空 SQL：{problem[:40]}")
                continue
            status, cost, note = measure(conn, sql, args.budget)
            if status == "ok" and cost < args.threshold:
                continue
            if status == "timeout":
                timeout += 1
            elif status == "error":
                error += 1
            else:
                slow += 1
            flag = "⚠️相关子查询" if looks_correlated(sql) else "  "
            print(f"  [{qid}] {status:7s} {cost:5.2f}s {flag} {note} | {problem[:36]}")
            entry = {"domain": domain, "id": qid, "problem": problem, "sql": sql,
                     "status": status, "seconds": round(cost, 2), "note": note,
                     "correlated": looks_correlated(sql)}
            report.append(entry)
            worst.append((cost, domain_cn, qid, problem))

        conn.close()
        print(f"  → 慢 {slow} / 超时 {timeout} / 报错 {error}（阈值 {args.threshold:g}s，"
              f"预算 {args.budget:g}s）")

    print(f"\n{'='*66}")
    print(f"总扫描 {total} 题，问题 {len(report)} 题")
    if worst:
        print("最慢 5 题：")
        for cost, dn, qid, prob in sorted(worst, reverse=True)[:5]:
            print(f"  {cost:6.2f}s [{dn}#{qid}] {prob[:44]}")
    REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
    REPORT_FILE.write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"报告已保存: {REPORT_FILE}")


if __name__ == "__main__":
    main()
