"""重建 few-shot 示例库：消除与评测集的重叠，并补齐无示范的规则。

背景：审计发现 12 条启用示例中有 11 条是基准题（benchmark.json）原题，
其中 6 条 SQL 与金标准逐字相同——等于把考卷答案写进提示词。
本脚本把这些示例置为 enabled=0（保留可审计），并用一套不与基准集/held-out
重叠的新示例替换，同时补上审计发现的"无示例示范"规则。

用法：
    python scripts/rebuild_fewshot_clean.py --dry-run   # 只看计划
    python scripts/rebuild_fewshot_clean.py --apply     # 落库
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

DB = ROOT / "backend" / "data" / "few_shot.db"
BENCH = ROOT / "scripts" / "benchmark.json"
HELDOUT = ROOT / "scripts" / "benchmark_heldout.json"

# (domain, question, sql, note, 覆盖的规则编号列表)
NEW = [
    # ── finance ────────────────────────────────────────────────
    (
        "finance",
        "统计各部门的客户数量，取数量最多的5个部门",
        "SELECT m.department_name, COUNT(*) AS cnt FROM clients c "
        "JOIN managers m ON c.manager_id = m.manager_id "
        "GROUP BY m.department_name ORDER BY cnt DESC LIMIT 5",
        "客户数须按 clients 明细 COUNT(*)，不要用 managers.client_count 存量列（未同步会虚高）；前N个实体加 LIMIT",
        [5, 8, 11, 16],
    ),
    (
        "finance",
        "找出成立超过10年的交易对手",
        "SELECT counterparty_name, establish_date FROM counterparties "
        "WHERE establish_date <= date('2025-11-30', '-10 years')",
        "相对时间锚定数据快照基准日 2025-11-30，禁用 date('now')；年龄阈值用 '-N years'",
        [9],
    ),
    (
        "finance",
        "按地区统计客户数量",
        "SELECT client_type, COUNT(*) AS cnt FROM clients GROUP BY client_type "
        "-- 说明: 数据无「地区」维度，已改用「客户类型」统计",
        "维度在数据中不存在时改用最相关维度，并保留 -- 说明 注释供界面展示",
        [3],
    ),
    (
        "finance",
        "找出每个投资组合最新一期的风险指标",
        "SELECT r.portfolio_id, r.calc_date, r.var_95 FROM risk_metrics r "
        "JOIN (SELECT portfolio_id, MAX(calc_date) AS last_date FROM risk_metrics "
        "GROUP BY portfolio_id) g ON r.portfolio_id = g.portfolio_id "
        "AND r.calc_date = g.last_date",
        "每个实体取最新一条：先聚合再关联，禁止相关子查询（外层每行重跑会慢到超时）",
        [8, 14],
    ),
    # ── healthcare ──────────────────────────────────────────────
    (
        "healthcare",
        "找出30天内需要维护的医疗设备使用记录",
        "SELECT equipment_id, next_maintenance_date FROM medical_equipment_usage "
        "WHERE next_maintenance_date BETWEEN date('2025-11-30') "
        "AND date('2025-11-30', '+30 days')",
        "未来窗口以快照基准日为起点，禁用 date('now')",
        [9],
    ),
    (
        "healthcare",
        "找出未付金额合计最高的5个科室",
        "SELECT d.name, SUM(b.outstanding_amount) AS total_unpaid "
        "FROM billing_transactions b "
        "JOIN departments_wards d ON b.department_id = d.dept_ward_id "
        "GROUP BY d.dept_ward_id, d.name ORDER BY total_unpaid DESC LIMIT 5",
        "JOIN 只写主外键；按 id+name 分组防同名科室被合并",
        [5, 8, 11],
    ),
    (
        "healthcare",
        "统计各月的就诊人次，按月份升序排列",
        "SELECT substr(encounter_date, 1, 7) AS ym, COUNT(*) AS cnt "
        "FROM medical_encounters GROUP BY ym ORDER BY ym",
        "日期列存到秒，按月聚合必须先 substr(列,1,7) 截断，禁止直接 GROUP BY 日期列",
        [10],
    ),
    (
        "healthcare",
        "列出所有危重级别的就诊记录",
        "SELECT * FROM medical_encounters WHERE severity_level = '危重'",
        "纯过滤类返回整行；等级/状态词用对应枚举列精确过滤",
        [6, 15],
    ),
    # ── telecom ────────────────────────────────────────────────
    (
        "telecom",
        "找出话费金额最高的10条通话记录",
        "SELECT * FROM cdr_detail ORDER BY total_fee DESC LIMIT 10",
        "量词是「条/笔」记录时直接按行排序，不要 GROUP BY",
        [6, 11],
    ),
    (
        "telecom",
        "找出累计消费额排名前十的客户",
        "SELECT customer_name, total_spend FROM customers "
        "ORDER BY total_spend DESC LIMIT 10",
        "度量字段已存在实体表内（total_spend）时直接排序，不要 SUM",
        [11],
    ),
    (
        "telecom",
        "找出既办理过基础套餐又办理过流量包的用户",
        "SELECT customer_id FROM subscriptions s JOIN products p "
        "ON s.product_id = p.product_id WHERE p.product_type = '基础套餐' "
        "INTERSECT SELECT customer_id FROM subscriptions s JOIN products p "
        "ON s.product_id = p.product_id WHERE p.product_type = '流量包'",
        "两个独立条件取交集用 INTERSECT，不要嵌套 EXISTS 相关子查询",
        [8, 14],
    ),
    (
        "telecom",
        "统计每种通话类型涉及的去重用户数",
        "SELECT call_type, COUNT(DISTINCT msisdn) AS user_cnt FROM cdr_detail "
        "GROUP BY call_type",
        "仅问题明确要「不同/去重」时才用 COUNT(DISTINCT)，否则 COUNT(*)",
        [6],
    ),
]


def norm(s: str) -> str:
    return re.sub(r"[\s，。？?、（）()]", "", s).lower()


def load_questions() -> tuple[dict[str, str], dict[str, str]]:
    b = {norm(q["question"]): q["id"] for q in json.loads(BENCH.read_text(encoding="utf-8"))}
    h = {norm(q["question"]): q["id"] for q in json.loads(HELDOUT.read_text(encoding="utf-8"))}
    return b, h


def overlap(question: str, bq: dict, hq: dict) -> str:
    """返回重叠描述；空串表示安全。判定：完全同题，或问题文本相似度 ≥0.80。

    阈值定在 0.80 是实测出来的：0.72 会把「各月就诊人次」(encounter_date) 与
    held-out 的「各月账单总额」(billing_month) 判成重叠——两题表、列、陷阱都
    不同，只是句式相同。0.80 能挡住真正的换问法，又不误伤同句式不同表。
    """
    k = norm(question)
    if k in bq:
        return f"与基准题 {bq[k]} 同题"
    if k in hq:
        return f"与 held-out 题 {hq[k]} 同题"
    for qk, qid in list(bq.items()) + list(hq.items()):
        r = difflib.SequenceMatcher(None, k, qk).ratio()
        if r >= 0.80:
            return f"与题 {qid} 高度相似（{r:.2f}）"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if not (args.apply or args.dry_run):
        ap.error("需要 --dry-run 或 --apply")

    bq, hq = load_questions()
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    existing = {r["question"]: r for r in conn.execute("SELECT * FROM few_shot")}

    # ── 1. 找出并停用与评测集重叠的示例 ──
    to_disable = []
    for q, r in existing.items():
        why = overlap(q, bq, hq)
        if why and r["enabled"]:
            to_disable.append((r["id"], q, why))

    print(f"== 停用与评测集重叠的示例 {len(to_disable)} 条 ==")
    for eid, q, why in to_disable:
        print(f"  [{eid:2d}] {why}  ← {q}")

    # ── 2. 校验新示例 ──
    print(f"\n== 待新增 {len(NEW)} 条 ==")
    ok = []
    bad = []
    for domain, q, sql, note, rules in NEW:
        why = overlap(q, bq, hq)
        if why:
            bad.append((q, why))
            print(f"  跳过（重叠）{why}: {q}")
            continue
        if norm(q) in {norm(x) for x in existing}:
            bad.append((q, "示例库已存在同题"))
            print(f"  跳过（已存在）: {q}")
            continue
        try:
            # 必须连到该域的业务库校验，否则所有表都「不存在」
            dom_conn = sqlite3.connect(f"file:{ROOT / 'backend' / 'data' / (domain + '.db')}?mode=ro",
                                       uri=True)
            try:
                dom_conn.execute(sql).fetchall()
            finally:
                dom_conn.close()
        except Exception as e:
            bad.append((q, f"SQL 不可执行: {e}"))
            print(f"  失败（SQL 不可执行）{q}: {e}")
            continue
        from core.fewshot import validate_example

        probs = validate_example(domain, q, sql)
        if probs:
            bad.append((q, "; ".join(probs)))
            print(f"  失败（语义校验）{q}: {probs}")
            continue
        ok.append((domain, q, sql, note, rules))
        print(f"  OK [{domain:10s}] 规则{sorted(set(rules))}  {q}")

    if not args.apply:
        n_en = sum(1 for r in existing.values() if r["enabled"])
        print(f"\n[dry-run] 将停用 {len(to_disable)} 条、新增 {len(ok)} 条（合计启用 "
              f"{n_en - len(to_disable) + len(ok)} 条）")
        return 1 if bad else 0

    # ── 3. 落库 ──
    shutil.copy2(DB, DB.with_suffix(".db.bak"))
    for eid, _, why in to_disable:
        conn.execute(
            "UPDATE few_shot SET enabled = 0, note = ? WHERE id = ?",
            (f"已停用：{why}（评测集泄漏，见 scripts/audit_fewshot_coverage.py）", eid),
        )
    for domain, q, sql, note, rules in ok:
        conn.execute(
            "INSERT INTO few_shot (domain, question, sql, enabled, note) VALUES (?,?,?,1,?)",
            (domain, q, sql, f"{note}｜覆盖规则 {','.join(str(r) for r in sorted(set(rules)))}"),
        )
    conn.commit()
    n_en = conn.execute("SELECT COUNT(*) FROM few_shot WHERE enabled=1").fetchone()[0]
    n_all = conn.execute("SELECT COUNT(*) FROM few_shot").fetchone()[0]
    conn.close()
    print(f"\n完成：停用 {len(to_disable)} 条，新增 {len(ok)} 条；"
          f"当前启用 {n_en}/{n_all}（备份 few_shot.db.bak）")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
