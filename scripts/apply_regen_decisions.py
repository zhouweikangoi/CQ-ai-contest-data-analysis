"""重生成裁决：把"重生成后确认变差"的题回退成旧版 SQL。

背景：680 题用当前引擎全量重跑后，632 题文本完全不变（92.9%），48 题有差异。
逐条比对执行结果 + 题面约束覆盖 + 数据事实核查后，发现新版既有修复也有退步。
退步的 3 题在这里显式回退，理由逐条记录，可重放、可审计。

判定依据（不是主观感觉）：
  finance/73   题面「名称长度超过10个字」，新版生成 WHERE is_active = 1，LENGTH 约束整个丢失
  telecom/19   题面「所有网络营销活动」，新版无任何筛选条件，返回全表
  telecom/166  题面「每月坏账金额」，新版 WHERE payment_status = '坏账'，
               而该列实际取值只有 已支付/部分支付/逾期/待支付，查询必然返回空集

用法：
  python apply_regen_decisions.py --dry-run
  python apply_regen_decisions.py --apply
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
NEW_DIR = ROOT / "output" / "submission"
OLD_DIR = ROOT / "output" / "submission_bak_20261111"

# (域名, id, 动作, 自定义 SQL 或 None, 理由)
# 动作：
#   revert —— 整题回退旧版（旧版条件与写法都对，新版改坏了）
#   merge  —— 只回退"条件"，保留新版的写法（旧版条件对但写法有旧缺陷）
REVERT = [
    ("finance", "73", "revert", None,
     "题面为「产品名称长度超过10个字」，新版 WHERE is_active = 1 把 LENGTH 约束整个丢失"),
    ("telecom", "19", "revert", None,
     "题面为「所有网络营销活动」，新版无任何筛选条件，退化为 SELECT * 全表"),
    ("telecom", "166", "merge",
     "SELECT substr(billing_month, 1, 7) AS billing_month, SUM(unpaid_amount) AS bad_debt_amount "
     "FROM monthly_bills WHERE payment_status IN ('待支付', '逾期', '部分支付') "
     "GROUP BY substr(billing_month, 1, 7) ORDER BY billing_month",
     "题面为「每月坏账金额」。新版 WHERE payment_status = '坏账' 必然空集（该列只有"
     "已支付/部分支付/逾期/待支付）；旧版条件对但 GROUP BY billing_month 不截断，"
     "th09 已实测该列 73.6% 落在月末/次月初、201 个日期值只对应 37 个月。"
     "故取旧版条件 + 新版月份截断"),
]


def strip_comment(sql: str) -> str:
    """提交文件不放注释：注释是当时那次生成的推理痕迹，不是 SQL 的一部分"""
    lines = [ln for ln in (sql or "").splitlines() if not ln.strip().startswith("--")]
    return re.sub(r"\s*--[^\n]*", "", "\n".join(lines)).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    by_domain: dict[str, list] = {}
    for dkey, qid, action, custom, reason in REVERT:
        by_domain.setdefault(dkey, []).append((qid, action, custom, reason))

    changed = 0
    for dkey, items in by_domain.items():
        new_path = NEW_DIR / f"{dkey}.json"
        old_path = OLD_DIR / f"{dkey}.json"
        new_items = json.load(open(new_path, encoding="utf-8"))
        old_sql = {str(x["id"]): x.get("sql") or "" for x in json.load(open(old_path, encoding="utf-8"))}
        idx = {str(x["id"]): x for x in new_items}
        for qid, action, custom, reason in items:
            target = idx.get(qid)
            if not target:
                print(f"  ! {dkey}/{qid} 不在新文件里，跳过")
                continue
            if action == "merge" and custom:
                reverted = strip_comment(custom)
            else:
                reverted = strip_comment(old_sql.get(qid, ""))
            if not reverted:
                print(f"  ! {dkey}/{qid} 旧版为空，跳过")
                continue
            same = target.get("sql", "").strip() == reverted
            print(f"  {'=' if same else '*'} {dkey}/{qid}  回退{'（已一致）' if same else ''}")
            print(f"      去：{' '.join(target.get('sql','').split())[:90]}")
            print(f"      留：{' '.join(reverted.split())[:90]}")
            print(f"      因：{reason}")
            if not same:
                target["sql"] = reverted
                changed += 1
        if args.apply and changed:
            with open(new_path, "w", encoding="utf-8") as f:
                json.dump(new_items, f, ensure_ascii=False, indent=1)

    print(f"\n{'已回退' if args.apply else '待回退'} {changed} 题")
    if not args.apply:
        print("（当前为 dry-run，加 --apply 落盘）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
