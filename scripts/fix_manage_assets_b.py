"""
口径B(明细求和)：改写 manage_assets 一族 7 题，从读快照列 manage_assets_total
改为 JOIN clients 按 manager_id 聚合 SUM(clients.total_assets)。

依据：金标准 f06 明确"按明细关系作答，而非读快照列"；id=199 同源已修复。
团队拍板采口径B。改写 SQL 均已在本域库上逐条验证行数。

用法: python fix_manage_assets_b.py
"""
import json
import sys
from pathlib import Path

TARGET = Path(__file__).parent.parent / "output" / "submission" / "finance.json"

# 口径B改写（keep group-by all selected managers cols 以维持 SELECT * 语义）
class AssetsGroup:
    M = ("m.manager_id, m.manager_code, m.manager_name, m.department_id, "
         "m.department_name, m.position_level, m.hire_date, m.manage_assets_total, "
         "m.client_count, m.performance_score, m.superior_id")
    JOINTABLES = ("GROUP BY {0}")

FIXES = {
    9: (
        "SELECT m.* "
        "FROM managers m JOIN clients c ON c.manager_id = m.manager_id "
        "GROUP BY " + AssetsGroup.M + " "
        "ORDER BY SUM(c.total_assets) DESC LIMIT 10\n"
        "-- 口径B: 管理资产=名下客户资产明细求和, 见风险清单第三节"
    ),
    115: (
        "SELECT m.manager_code, m.manager_name "
        "FROM managers m JOIN clients c ON c.manager_id = m.manager_id "
        "GROUP BY m.manager_id, m.manager_code, m.manager_name "
        "ORDER BY SUM(c.total_assets) DESC LIMIT 5\n"
        "-- 口径B: 管理资产=名下客户资产明细求和, 见风险清单第三节"
    ),
    217: (
        "SELECT m.manager_id, m.manager_name "
        "FROM managers m JOIN clients c ON c.manager_id = m.manager_id "
        "GROUP BY m.manager_id, m.manager_name "
        "ORDER BY SUM(c.total_assets) DESC "
        "LIMIT (SELECT CAST(COUNT(DISTINCT manager_id) * 0.1 AS INTEGER) FROM clients)\n"
        "-- 口径B: 管理资产=名下客户资产明细求和, 见风险清单第三节"
    ),
    237: (
        "SELECT m.manager_id, m.manager_name "
        "FROM managers m JOIN clients c ON c.manager_id = m.manager_id "
        "GROUP BY m.manager_id, m.manager_name "
        "ORDER BY SUM(c.total_assets) DESC "
        "LIMIT (SELECT CAST(COUNT(DISTINCT manager_id) * 0.1 AS INTEGER) FROM clients)\n"
        "-- 口径B: 管理资产=名下客户资产明细求和(变体98), 见风险清单第三节"
    ),
    101: (
        "SELECT m.manager_id "
        "FROM managers m JOIN clients c ON c.manager_id = m.manager_id "
        "GROUP BY m.manager_id "
        "HAVING SUM(c.total_assets) > 100000000\n"
        "-- 口径B: 管理资产=名下客户资产明细求和, 见风险清单第三节"
    ),
    172: (
        "SELECT m.* "
        "FROM managers m JOIN clients c ON c.manager_id = m.manager_id "
        "GROUP BY " + AssetsGroup.M + " "
        "HAVING SUM(c.total_assets) > 1000000000\n"
        "-- 口径B: 管理资产=名下客户资产明细求和, 见风险清单第三节"
    ),
    46: (
        "SELECT m.position_level, AVG(ass.assets) AS avg_manage_assets "
        "FROM (SELECT manager_id, SUM(total_assets) AS assets "
        "      FROM clients GROUP BY manager_id) ass "
        "JOIN managers m ON m.manager_id = ass.manager_id "
        "GROUP BY m.position_level\n"
        "-- 口径B: 先每位经理名下客户资产求和, 再按职位级别平均, 见风险清单第三节"
    ),
}


def main():
    with open(TARGET, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert isinstance(data, list), "finance.json 顶层应为 list"
    found = set()
    for item in data:
        if item["id"] in FIXES:
            old = item["sql"]
            item["sql"] = FIXES[item["id"]]
            found.add(item["id"])
            print(f"  id={item['id']} 已改写\n     旧: {old[:70]}...\n     新: {item['sql'].splitlines()[0]}")
    missing = set(FIXES) - found
    if missing:
        print("!! 未找到 id:", missing)
        sys.exit(1)
    with open(TARGET, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"\n完成：改写 {len(found)} 题 → {TARGET}")


if __name__ == "__main__":
    main()