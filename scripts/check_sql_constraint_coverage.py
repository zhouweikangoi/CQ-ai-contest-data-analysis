"""题面约束覆盖检查：抽题面里可判定的硬约束，检查生成的 SQL 是否真的实现了它。

动机：重生成不是无损操作。#73「产品名称长度超过10个字」在旧版是
`WHERE LENGTH(product_name) > 10`，重生成后变成 `WHERE is_active = 1`——条件整个丢了，
但 SQL 语法合法、能执行、行数非零，任何"可执行率"口径都发现不了。

本脚本只查能被机械判定的约束，宁可漏检也不制造噪音：
  1. 数值阈值：题面出现「超过/大于/少于/低于/≥/≤ + 数值(支持万/亿)」，SQL 须含该数值
  2. 长度约束：题面「长度超过/少于 N」→ SQL 须含 LENGTH/len
  3. 时间窗口：题面「最近/近 N 天|月|年」→ SQL 须含日期函数或时间列比较
  4. 计数上限：题面「前 N / Top N / 最多 N 个」→ SQL 须含对应 LIMIT

用法：
  python check_sql_constraint_coverage.py                    # 检查 output/submission 当前版
  python check_sql_constraint_coverage.py --dir output/submission_bak_20261111
  python check_sql_constraint_coverage.py --diff             # 新旧逐题对比，列出退步/进步
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
DATA_DIR = Path(r"E:\吴组\题一数据\结构化数据")
DOMAINS = {
    "finance": ("金融", "merged_problems1_task.json"),
    "healthcare": ("医疗", "merged_problems2_task.json"),
    "telecom": ("通信", "merged_problems3_task.json"),
}

UNIT = {"万": 10_000, "亿": 100_000_000, "千": 1_000, "百万": 1_000_000,
        # 时长单位：SQL 里常换算成秒，10 分钟写作 600
        "分钟": 60, "小时": 3_600}
NUM = r"(\d+(?:\.\d+)?)"

# 题面阈值信号 → 期望 SQL 中出现的规范数值
RE_THRESH = re.compile(
    rf"(?:超过|大于|高于|多于|至少|不低于|>=|＞|>|少于|小于|低于|不超过|最多|至多|<=|＜|<)\s*"
    rf"(?:人民币)?\s*{NUM}\s*(亿|万|千|百万|分钟|小时)?\s*(%)?"
)
RE_LENGTH = re.compile(rf"(?:长度|字符数|字数)[^，。]{{0,12}}?(?:超过|大于|少于|小于|不少于|不超过)\s*{NUM}")
RE_WINDOW = re.compile(r"(?:最近|近|过去)\s*(\d+)\s*(天|日|个月|月|年|周)")
RE_TOP = re.compile(r"(?:前|top|Top|TOP)\s*(\d+)|(?:前|top|Top)\s*(\d+)\s*%", re.I)


def norm_num(v: float) -> list[str]:
    """一个数值可能写成 100000000 或 1e8 或 10 ^ 8，列出可接受的字面形式"""
    out = {str(int(v)) if v == int(v) else str(v)}
    if v >= 10_000 and v == int(v):
        out.add(f"{int(v):,}".replace(",", ""))
        # 科学计数法不常见，跳过
    return list(out)


def sql_has_number(sql: str, v: float) -> bool:
    """SQL 是否体现了这个数值（容忍千分位与浮点写法）"""
    flat = re.sub(r"\s+", "", sql)
    flat = flat.replace(",", "")
    for form in norm_num(v):
        if form in flat:
            return True
    # 1e8 / 100000000.0 之类
    if re.search(rf"{re.escape(str(v))}(?:\.0+)?", flat):
        return True
    return False


def check_one(question: str, sql: str) -> list[str]:
    """返回未覆盖的约束描述列表；空表示全部覆盖"""
    problems: list[str] = []
    low = sql.lower()

    for m in RE_THRESH.finditer(question):
        raw, unit = m.group(1), m.group(2) or ""
        pct = m.group(3) or ""
        try:
            base = float(raw)
        except ValueError:
            continue
        # 同一约束在 SQL 里可能有多种字面量：
        #   金额「1000万」→ 10000000；时长「4小时」→ 240(分) 或 14400(秒)；
        #   百分比「10%」→ 10 或 0.1
        if unit in ("万", "亿", "千", "百万"):
            cands = [base * UNIT[unit]]
        elif unit == "分钟":
            cands = [base, base * 60]
        elif unit == "小时":
            cands = [base * 60, base * 3600]
        else:
            cands = [base]
        if pct:
            cands = cands + [c / 100 for c in cands]
        if not any(sql_has_number(sql, c) for c in cands):
            problems.append(f"阈值 {raw}{unit}{pct} 未出现在 SQL 中")

    for m in RE_LENGTH.finditer(question):
        n = float(m.group(1))
        if not re.search(r"length\s*\(|char_length|\blen\s*\(", low):
            problems.append(f"长度约束 {int(n)} 未在 SQL 中用 LENGTH 实现")
        elif not sql_has_number(sql, n):
            problems.append(f"长度阈值 {int(n)} 未出现在 SQL 中")

    if RE_WINDOW.search(question):
        has_time = re.search(
            r"date\s*\(|datetime\s*\(|strftime|julianday|interval|\bnow\b|current_date|"
            r"trade_date|reg(ister)?_date|hire_date|inception_date|order_date|"
            r"encounter_date|admission_date|created_at|updated_at|billing_month|"
            r"transaction_date|signup_date", low)
        # 预计算列名自带窗口（fault_count_30d / revenue_7d），等价于已实现时间约束
        if not has_time and re.search(r"_(\d+)\s*d\b", low):
            has_time = True
        if not has_time:
            problems.append("时间窗口约束未在 SQL 中体现（无日期函数或时间列）")

    for m in RE_TOP.finditer(question):
        n = m.group(1) or m.group(2)
        if not n:
            continue
        if "limit" not in low and "rank" not in low and "row_number" not in low:
            problems.append(f"Top {n} 未在 SQL 中用 LIMIT/RANK 实现")

    return problems


def load_domain(dkey: str) -> list[dict]:
    d, f = DOMAINS[dkey]
    return json.load(open(DATA_DIR / d / f, encoding="utf-8"))


def load_sql(dir_path: Path) -> dict[tuple[str, str], str]:
    """返回 {(域名, id): sql}。三个域 id 各自从 1 编号，必须带域名做键，否则相互覆盖。"""
    out: dict[tuple[str, str], str] = {}
    for dkey in DOMAINS:
        p = dir_path / f"{dkey}.json"
        if not p.exists():
            continue
        for item in json.load(open(p, encoding="utf-8")):
            out[(dkey, str(item["id"]))] = item.get("sql") or ""
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="output/submission")
    ap.add_argument("--diff", action="store_true", help="与旧版对比，列出退步与进步")
    ap.add_argument("--show", type=int, default=25)
    args = ap.parse_args()

    new_sql = load_sql(ROOT / "output" / "submission")
    old_sql = load_sql(ROOT / "output" / "submission_bak_20261111")

    if args.diff:
        target = None
    else:
        target = load_sql(ROOT / args.dir)

    regress, improve = [], []
    checked = 0
    for dkey in DOMAINS:
        for p in load_domain(dkey):
            qid = str(p["id"])
            q = p["problem"]
            if args.diff:
                ns = new_sql.get((dkey, qid), "")
                if not ns:  # 新版尚未生成该题，跳过
                    continue
                a = check_one(q, old_sql.get((dkey, qid), ""))
                b = check_one(q, ns)
                checked += 1
                if b and not a:
                    regress.append((dkey, qid, q, a, b))
                elif a and not b:
                    improve.append((dkey, qid, q, a, b))
            else:
                sql = target.get((dkey, qid), "")
                if not sql:  # 尚未生成的题跳过，避免把空值算成"约束未覆盖"
                    continue
                bad = check_one(q, sql)
                if bad:
                    regress.append((dkey, qid, q, [], bad))
                checked += 1

    if args.diff:
        print(f"重生成对比：退步 {len(regress)} 题（旧版满足约束、新版丢了）"
              f"｜进步 {len(improve)} 题")
        if regress:
            print(f"\n=== 退步明细（前 {args.show}）===")
            for dkey, qid, q, _, b in regress[: args.show]:
                print(f"[{dkey}/{qid}] {q[:52]}")
                for x in b:
                    print(f"    ✗ {x}")
                print(f"    NEW: {new_sql.get((dkey, qid),'')[:120]}")
                print(f"    OLD: {old_sql.get((dkey, qid),'')[:120]}")
        if improve:
            print(f"\n=== 进步明细（前 {args.show}）===")
            for dkey, qid, q, a, _ in improve[: args.show]:
                print(f"[{dkey}/{qid}] {q[:52]}")
                for x in a:
                    print(f"    ✓ 修复：{x}")
    else:
        print(f"检查 {checked} 题，约束未覆盖 {len(regress)} 题"
              f"（{len(regress)/checked*100:.1f}%）" if checked else "无数可查")
        for dkey, qid, q, _, b in regress[: args.show]:
            print(f"[{dkey}/{qid}] {q[:52]}")
            for x in b:
                print(f"    ✗ {x}")
            print(f"    SQL: {target.get((dkey, qid),'')[:110]}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
