"""一次性：两口径（快照列 vs 明细求和）逐题结果（保留供排查用）"""
import sqlite3
import sys
sys.path.insert(0, "backend")
from config import Config


def q(db, sql):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


fin = Config.get_db_path("finance")

print("=" * 72)
print("【id=199】找出所有客户经理管理的客户总数超过50人的经理姓名")
snap = {r[0] for r in q(fin, "SELECT manager_name FROM managers WHERE client_count > 50")}
detail = {r[0] for r in q(fin,
    "SELECT m.manager_name FROM managers m JOIN clients c ON c.manager_id=m.manager_id "
    "GROUP BY m.manager_id, m.manager_name HAVING COUNT(*) > 50")}
print(f"  快照列口径命中 {len(snap)} 人；按 clients 明细 COUNT 命中 {len(detail)} 人")
print(f"  多报(快照有、明细无): {sorted(snap-detail)[:8]}")
print(f"  漏报(明细有、快照无): {sorted(detail-snap)[:8]}")

print()
print("=" * 72)
print("【id=9】管理资产最多的前 10 位客户经理（快照列 vs 按客户明细求和）")
snap10 = q(fin, "SELECT manager_id, manager_name, manage_assets_total FROM managers "
                "ORDER BY manage_assets_total DESC LIMIT 10")
det10 = q(fin,
    "SELECT m.manager_id, m.manager_name, SUM(c.total_assets) AS s "
    "FROM managers m LEFT JOIN clients c ON c.manager_id=m.manager_id "
    "GROUP BY m.manager_id, m.manager_name ORDER BY s DESC LIMIT 10")
snap_ids = [r[0] for r in snap10]
det_ids = [r[0] for r in det10]
print(f"  快照列 top10 经理ID: {snap_ids}")
print(f"  明细求和 top10 经理ID: {det_ids}")
print(f"  两口径 top10 交集 {len(set(snap_ids)&set(det_ids))} 个，不一致 {len(set(snap_ids)^set(det_ids))} 个")

print()
print("=" * 72)
print("【id=46】各职位级别平均管理资产（AVG(快照列) vs AVG(按客户明细求和)）")
print("  快照列:  position_level | avg(manage_assets_total)")
for r in q(fin, "SELECT position_level, ROUND(AVG(manage_assets_total)) FROM managers GROUP BY position_level"):
    print(f"      {r[0]!r:20} {r[1]:,}")
print("  明细求和: position_level | avg(sum clients.total_assets per manager)")
for r in q(fin,
    "SELECT m.position_level, ROUND(AVG(s)) FROM "
    "(SELECT m2.manager_id, m2.position_level, SUM(c.total_assets) s "
    " FROM managers m2 LEFT JOIN clients c ON c.manager_id=m2.manager_id "
    " GROUP BY m2.manager_id) z JOIN managers m ON m.manager_id=z.manager_id "
    "GROUP BY m.position_level"):
    print(f"      {r[0]!r:20} {r[1]:,}")