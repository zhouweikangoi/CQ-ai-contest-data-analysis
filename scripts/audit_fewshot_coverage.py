"""few-shot 覆盖度审计

回答两个问题：
  1. 提示词里的 N 条规则，哪些在示例库中有写法示范、哪些完全无示范？
  2. 示例库里的示例，有多少是基准题原题（即评测集泄漏进提示词）？

用法：
    python scripts/audit_fewshot_coverage.py            # 打印矩阵
    python scripts/audit_fewshot_coverage.py --json      # 输出 JSON
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

DB = ROOT / "backend" / "data" / "few_shot.db"
BENCH = ROOT / "scripts" / "benchmark.json"

# 每条规则 → (能否由示例示范, 检测信号)
# 信号是对「示例 SQL 文本」的判定函数；同一规则多条子句时按子句分别记。
# fmt: rule_no -> (子句标签, 判定函数, 说明)
RULES: dict[int, list[tuple[str, callable, str]]] = {}


def rule(no: int, clause: str, desc: str, *, fmt_only: bool = False):
    """注册一个可检测子句。fmt_only=True 表示属于格式约束，示例无示范意义。"""

    def deco(fn):
        RULES.setdefault(no, []).append((clause, fn, desc, fmt_only))
        return fn

    return deco


def _has(sql: str, pat: str) -> bool:
    return re.search(pat, sql, re.I | re.S) is not None


# ── 1/2/4 纯格式或弱约束：不要求示例 ───────────────────────────
@rule(1, "只输出SQL", "输出格式由后处理保证，示例无示范意义", fmt_only=True)
def r1(sql):
    return True


@rule(2, "只出SELECT", "输出格式由后处理保证，示例无示范意义", fmt_only=True)
def r2(sql):
    return True


# ── 3 标识符硬约束 + 维度缺失时改写并加 -- 说明 ────────────────
@rule(3, "禁编造标识符", "任何合法 SQL 都不编造字段，无法从正面示例区分")
def r3a(sql):
    return bool(sql.strip())


@rule(3, "维度缺失改口径+-- 说明注释", "需要一条带 `-- 说明:` 注释的示例")
def r3b(sql):
    return _has(sql, r"--\s*说明")


# ── 4 不加多余时间范围 ────────────────────────────────────────
@rule(4, "不加多余时间过滤", "需一条无时间条件的时间序列或明细题示例")
def r4(sql):
    return not _has(sql, r"\b(date|between|substr)\b") and _has(sql, r"from\s+\w+")


# ── 5 聚合+非聚合必 GROUP BY ──────────────────────────────────
@rule(5, "聚合配GROUP BY", "示例中出现 GROUP BY 即可")
def r5(sql):
    return _has(sql, r"group\s+by")


# ── 6 输出列取舍（4 子句）────────────────────────────────────
@rule(6, "①点名属性→取该字段", "示例 SELECT 具体列名且问题点名")
def r6a(sql):
    return _has(sql, r"select\s+[a-z_]+\.?[a-z_]+,\s*[a-z_]+\.?[a-z_]+") and not _has(
        sql, r"select\s+\*"
    )


@rule(6, "②纯过滤→SELECT *", "示例含 SELECT * 且无聚合")
def r6b(sql):
    return _has(sql, r"select\s+\*") and not _has(sql, r"group\s+by")


@rule(6, "③统计/排名只返必要列", "示例含聚合列 + 分组列，无额外属性列")
def r6c(sql):
    return _has(sql, r"(count|sum|avg|max|min)\s*\(")


@rule(6, "④计数默认COUNT(*)", "示例含 COUNT(*)")
def r6d(sql):
    return _has(sql, r"count\s*\(\s*\*\s*\)")


@rule(6, "④仅去重才COUNT(DISTINCT)", "示例含 COUNT(DISTINCT ...)")
def r6e(sql):
    return _has(sql, r"count\s*\(\s*distinct")


# ── 7 WHERE 精准 ─────────────────────────────────────────────
@rule(7, "WHERE精准", "示例含 WHERE 且条件数量克制（≤2）")
def r7(sql):
    if not _has(sql, r"\bwhere\b"):
        return False
    return len(re.findall(r"\band\b|\bor\b", sql, re.I)) <= 1


# ── 8 JOIN 用法 ──────────────────────────────────────────────
@rule(8, "需要才JOIN/默认INNER", "示例含 INNER JOIN 或裸 JOIN")
def r8a(sql):
    return _has(sql, r"\bjoin\b") and not _has(sql, r"left\s+join")


@rule(8, "单表能答不JOIN", "示例为单表查询且有聚合或过滤")
def r8b(sql):
    return not _has(sql, r"\bjoin\b") and _has(sql, r"(where|group\s+by)")


@rule(8, "JOIN只写主外键/不加is_current", "需一条不附带 is_current 等冗余过滤的 JOIN 示例，且能对照")
def r8c(sql):
    return _has(sql, r"\bjoin\b") and not _has(sql, r"is_current|version_no|is_active")


# ── 9 时间锚定（4 子句）──────────────────────────────────────
@rule(9, "①回看窗口锚定快照", "示例用 date('基准日', ...) 做区间")
def r9a(sql):
    return _has(sql, r"date\s*\(\s*'20\d\d-\d\d-\d\d'")


@rule(9, "②年龄阈值 date(基准日,'-N years')", "示例含 '-N years' 或 '-N months' 的年龄推算")
def r9b(sql):
    return _has(sql, r"'\s*-\s*\d+\s+(year|month)s?'")


@rule(9, "③未来计划区间", "示例含向未来延伸的区间 (+N months)")
def r9c(sql):
    return _has(sql, r"'\s*\+\s*\d+\s+(month|day|year)s?'")


@rule(9, "④无范围标注→降级披露", "需一条无锚点可依时降级并注释的示例")
def r9d(sql):
    return _has(sql, r"--\s*说明") and _has(sql, r"order\s+by")


# ── 10 分组粒度（2 子句）─────────────────────────────────────
@rule(10, "实体 vs 类型分组", "示例 GROUP BY 实体 id 或类型列")
def r10a(sql):
    return _has(sql, r"group\s+by\s+[\w.]*(id|type|level|status|name)")


@rule(10, "时间粒度必须截断", "示例含 substr(日期列,1,7) 或 strftime('%Y-%m')")
def r10b(sql):
    return _has(sql, r"substr\s*\([^)]*,\s*1,\s*[47]\s*\)") or _has(sql, r"strftime\s*\(")


# ── 11 排序/前N（4 子句）─────────────────────────────────────
@rule(11, "①前N笔记录直接按行排序", "示例 ORDER BY 明细列 + LIMIT，且无 GROUP BY")
def r11a(sql):
    return (
        _has(sql, r"order\s+by")
        and _has(sql, r"limit\s+\d+")
        and not _has(sql, r"group\s+by")
    )


@rule(11, "②前N个实体→明细累计", "示例 GROUP BY 实体 + SUM + ORDER BY + LIMIT")
def r11b(sql):
    return (
        _has(sql, r"group\s+by")
        and _has(sql, r"sum\s*\(")
        and _has(sql, r"order\s+by")
        and _has(sql, r"limit\s+\d+")
    )


@rule(11, "③次数最多实体→COUNT排序", "示例 GROUP BY 实体 + COUNT + ORDER BY + LIMIT")
def r11c(sql):
    return _has(sql, r"group\s+by") and _has(sql, r"count\s*\(") and _has(sql, r"order\s+by")


@rule(11, "④前N必加LIMIT", "见②③")
def r11d(sql):
    return _has(sql, r"limit\s+\d+")


# ── 12 金额单位换算 ──────────────────────────────────────────
@rule(12, "'万'→×10000", "示例 WHERE 中出现纯数值阈值（≥5 位数字）")
def r12(sql):
    return _has(sql, r"[><=]\s*\d{5,}")


# ── 13 趋势题不出聚合 ────────────────────────────────────────
@rule(13, "趋势题回明细", "示例为无聚合的时间序列取数")
def r13(sql):
    return not _has(sql, r"(group\s+by|count\s*\(|sum\s*\()") and _has(sql, r"select")


# ── 14 避免相关子查询（2 子句）──────────────────────────────
@rule(14, "①每个X最新一条→先聚合再关联", "示例含 IN (SELECT ... MAX(...) ... GROUP BY) 或 JOIN 聚合子查询")
def r14a(sql):
    return _has(sql, r"in\s*\(\s*select[^)]*max\s*\(") or _has(
        sql, r"join\s*\(\s*select[^)]*max\s*\("
    )


@rule(14, "②双独立条件→INTERSECT", "示例含 INTERSECT 或两次分组 JOIN")
def r14b(sql):
    return _has(sql, r"\bintersect\b")


# ── 15 状态列精确过滤 ───────────────────────────────────────
@rule(15, "is_/_status/level 精确过滤", "示例 WHERE 含 is_*/_status/*level 等值条件")
def r15(sql):
    return _has(sql, r"where[^;]*\b(is_\w+|[\w]*_status|\w*_?level|flag)\s*=\s*\S")


# ── 16 存量计数列不可信 ─────────────────────────────────────
@rule(16, "禁用*_count存量列，须动态COUNT", "需一条按外键 COUNT 而非取 *_count 的示例")
def r16(sql):
    return _has(sql, r"count\s*\(") and not _has(sql, r"\b\w+_count\b")


# ── 17 特殊字段加双引号 ─────────────────────────────────────
@rule(17, "含特殊字符字段加双引号", "示例含 \"...\" 双引号标识符")
def r17(sql):
    return _has(sql, r'"[^"]+"')


def load_rules() -> list[dict]:
    from core import text2sql as T

    out = []
    for line in T.SYSTEM_PROMPT.splitlines():
        m = re.match(r"^(\d+)\. (.*)$", line)
        if m:
            out.append({"no": int(m.group(1)), "text": m.group(2)})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    ex = [
        {"id": r[0], "domain": r[1], "question": r[2], "sql": r[3], "note": r[4] or ""}
        for r in conn.execute(
            "SELECT id, domain, question, sql, note FROM few_shot WHERE enabled=1 ORDER BY domain, id"
        )
    ]
    conn.close()

    rules = load_rules()

    # ── 矩阵：子句 → 命中示例 ──
    matrix = []
    for r in rules:
        clauses = RULES.get(r["no"], [])
        if not clauses:
            matrix.append(
                {"rule": r["no"], "clause": "(未登记检测信号)", "hits": [], "fmt_only": False}
            )
            continue
        for clause, fn, desc, fmt_only in clauses:
            hits = [e["id"] for e in ex if fn(e["sql"])]
            matrix.append(
                {"rule": r["no"], "clause": clause, "desc": desc,
                 "hits": hits, "fmt_only": fmt_only}
            )

    # ── 泄漏：示例问题是否与基准题原题一致 ──
    bench = json.loads(BENCH.read_text(encoding="utf-8"))
    bq = {re.sub(r"[\s，。？?、]", "", b["question"]): b["id"] for b in bench}

    def norm(s):
        return re.sub(r"[\s，。？?、]", "", s)

    leak = {}
    for e in ex:
        k = norm(e["question"])
        if k in bq:
            leak[e["id"]] = {"bench_id": bq[k], "question": e["question"]}

    gaps = [m for m in matrix if not m["fmt_only"] and not m["hits"]]
    covered = [m for m in matrix if not m["fmt_only"] and m["hits"]]

    if args.json:
        print(
            json.dumps(
                {
                    "n_rules": len(rules),
                    "n_examples": len(ex),
                    "clauses_total": len([m for m in matrix if not m["fmt_only"]]),
                    "clauses_covered": len(covered),
                    "gaps": gaps,
                    "leak": leak,
                    "matrix": matrix,
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        return 0

    print(f"规则 {len(rules)} 条 / 启用示例 {len(ex)} 条")
    print(f"可检测子句 {len(covered) + len(gaps)} 个：有示范 {len(covered)}，无示范 {len(gaps)}")
    print()
    print(f"{'规则':>4s} {'子句':38s} {'命中示例'}")
    print("-" * 78)
    for m in matrix:
        if m["fmt_only"]:
            continue
        hits = ",".join(str(h) for h in m["hits"]) if m["hits"] else "— 缺"
        print(f"{m['rule']:>4d} {m['clause'][:36]:38s} {hits}")
    print()
    print("== 完全无示例示范的规则 ==")
    seen = set()
    for m in gaps:
        if m["rule"] in seen:
            continue
        seen.add(m["rule"])
        print(f"  规则 {m['rule']}：{m['clause']}  ← 需要：{m['desc']}")
    print()
    print(f"== 示例库泄漏基准题原题：{len(leak)}/{len(ex)} 条 ==")
    for eid, info in leak.items():
        print(f"  示例{eid} = 基准题 {info['bench_id']}：{info['question']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
