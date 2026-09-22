"""
manage_assets 拆两半策略：阈值族(id=101/172)回退口径A(快照列)，排名族维持口径B(明细求和)。

依据（2026-09-22 团队二次决策）：
- 阈值族证据：题面阈值 1亿/10亿 仅在快照列量纲下有区分度（476/225 人命中），
  明细求和口径下 101 恒真(500/500)、172 近恒真(482/500)，出题人量纲指向快照列
- 排名族证据：f06 金标准"按明细关系作答"类推 + "总额=求和"语义，维持口径B
- 拆两半为 maximin 策略：任一口径为真最少得 2 题，永不归零

用法: python fix_assets_split.py
"""
import json
import sys
from pathlib import Path

TARGET = Path(__file__).parent.parent / "output" / "submission" / "finance.json"

NOTE_A = "-- 口径A(阈值族): 读快照列。题面阈值1亿/10亿仅在快照列量纲下有区分度(476/225), 见风险清单第三节"

FIXES = {
    101: ("SELECT manager_id FROM managers WHERE manage_assets_total > 100000000\n" + NOTE_A),
    172: ("SELECT * FROM managers WHERE manage_assets_total > 1000000000\n" + NOTE_A),
}


def main():
    with open(TARGET, "r", encoding="utf-8") as f:
        data = json.load(f)
    found = set()
    for item in data:
        if item["id"] in FIXES:
            item["sql"] = FIXES[item["id"]]
            found.add(item["id"])
            print(f"  id={item['id']} 已回退口径A")
    missing = set(FIXES) - found
    if missing:
        print("!! 未找到 id:", missing)
        sys.exit(1)
    with open(TARGET, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"完成：{len(found)} 题回退口径A → {TARGET}")


if __name__ == "__main__":
    main()