"""修复 finance id=65：春节字面量超出数据范围（2025-01-29 vs 数据止于 2024-11-30 → 0 行）

按数据内口径改为最近一个可覆盖的春节 2024-02-10（与 date('now') 系列修复同惯例：
历史快照以数据内时间锚定，不用超出范围的日历日期）
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from core.db import get_connection  # noqa: E402

SUB = Path(__file__).parent.parent / "output" / "submission" / "finance.json"

NEW_SQL = (
    "SELECT * FROM portfolios WHERE inception_date BETWEEN date('2024-02-10', '-1 month') "
    "AND date('2024-02-10', '+1 month')\n"
    "-- 说明: 数据为历史快照（inception_date 止于 2024-11-30），取数据内最近一个春节 "
    "2024-02-10 前后一个月"
)

# 先验证新 SQL 非空
conn = get_connection("finance")
n = conn.execute(
    "SELECT COUNT(*) FROM portfolios WHERE inception_date BETWEEN date('2024-02-10','-1 month') "
    "AND date('2024-02-10','+1 month')").fetchone()[0]
conn.close()
print(f"新口径行数: {n}")
assert n > 0, "新 SQL 仍为 0 行，中止"

d = json.load(open(SUB, encoding="utf-8"))
items = d if isinstance(d, list) else d.get("data", d.get("results", []))
hit = 0
for it in items:
    if str(it.get("id")) == "65":
        it["sql"] = NEW_SQL
        hit += 1
assert hit == 1, f"应命中 1 条，实际 {hit}"

with open(SUB, "w", encoding="utf-8") as f:
    json.dump(d, f, ensure_ascii=False, indent=1)
print(f"已更新 finance.json id=65（{hit} 条）")
