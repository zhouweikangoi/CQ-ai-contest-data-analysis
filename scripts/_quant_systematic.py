import json
import sqlite3
import sys
sys.path.insert(0, "backend")
from config import Config

DOMS = ["finance", "healthcare", "telecom"]

print("=== 统计: 680 提交中 date('now') 相对日期用法 ===")
tot_with_now = 0
for d in DOMS:
    items = json.load(open(f"output/submission/{d}.json", encoding="utf-8"))
    n = sum(1 for it in items if "date('now'" in (it["sql"] or "").lower())
    tot_with_now += n
    print(f"  {d}: {n} 题使用 date('now')")
print(f"  合计 {tot_with_now} 题使用 wall-clock 相对日期")

print()
print("=== 其它可疑字面量扫描（枚举/单位） ===")
pats = ["payment_status = '坏账'", "target_return > 8", "target_return > 10",
        "channel_code = '营业厅'", "channel_code = '门店'", "='未支付'", "='未付'"]
for d in DOMS:
    items = json.load(open(f"output/submission/{d}.json", encoding="utf-8"))
    for it in items:
        s = (it["sql"] or "")
        for p in pats:
            if p.lower() in s.lower():
                print(f"  [{d}] id={it['id']} 含：{p} | {s[:70]}")

print()
print("=== id=258 核实: 2025 Q3 有交易但无持仓的产品 ===")
fin = Config.get_db_path("finance")
con = sqlite3.connect(fin)
n = con.execute(
    "SELECT COUNT(DISTINCT t.product_id) FROM transactions t "
    "WHERE t.trade_date>='2025-07-01' AND t.trade_date<='2025-09-30' "
    "AND t.product_id NOT IN (SELECT DISTINCT product_id FROM holdings WHERE holding_quantity>0)"
).fetchone()[0]
print(f"  明细口径 NOT IN 持仓→ {n} 个产品（>0 则提交应为非0行，现返回0=假0）")
con.close()