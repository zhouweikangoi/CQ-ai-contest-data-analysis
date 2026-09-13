import sqlite3
import json
import sys
from pathlib import Path

sys.path.insert(0, "backend")
from config import Config


def q(db, sql, params=()):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


def diff(parent_rows, child_map, key_idx, snapshot_idx):
    """parent_rows: [(key, snapshot_val)], child_map: {key: recomputed}. return mismatch list"""
    bad = []
    for key, snap in parent_rows:
        rec = child_map.get(key)
        if rec is None:
            continue
        if rec != snap:
            bad.append((key, snap, rec))
    return bad


def report(name, db, parent_sql, group_key, snapshot_idx, child_sql, key_idx, child_val_idx):
    p = q(db, parent_sql)
    c = {}
    for row in q(db, child_sql):
        c[row[key_idx]] = row[child_val_idx]
    bad = diff(p, c, group_key, snapshot_idx)
    n_p = len(p)
    print(f"[{name}] parent_rows={n_p} mismatches={len(bad)} ({len(bad)/max(n_p,1)*100:.1f}%)")
    for bk, snap, rec in bad[:5]:
        print(f"    key={bk} snapshot={snap} recomputed={rec}")
    return len(bad)


def main():
    fin = Config.get_db_path("finance")
    tel = Config.get_db_path("telecom")

    print("=" * 72)
    print("确定性数据自洽性扫描（以数据为裁判）")
    m1 = report(
        "C1 finance.managers.client_count",
        fin,
        "SELECT manager_id, client_count FROM managers",
        0, 1,
        "SELECT manager_id, COUNT(*) FROM clients GROUP BY manager_id",
        0, 1,
    )
    m2 = report(
        "C2 finance.managers.manage_assets_total",
        fin,
        "SELECT manager_id, manage_assets_total FROM managers",
        0, 1,
        "SELECT manager_id, SUM(total_assets) FROM clients GROUP BY manager_id",
        0, 1,
    )
    m3 = report(
        "C3 telecom.customers.total_spend",
        tel,
        "SELECT customer_id, total_spend FROM customers",
        0, 1,
        "SELECT customer_id, SUM(total_amount) FROM monthly_bills GROUP BY customer_id",
        0, 1,
    )
    print("=" * 72)
    print("C3 为信息性（total_spend 可能是全生命周期值，sum(bills) 仅窗口期，diff 不一定=错误）")
    print("C1/C2 为 FK 明确的真数据坑：快照列与明细关系不自洽")

    # ---- 扫描 680 提交里引用这些不一致列的题 ----
    print("=" * 72)
    print("680 提交文件中引用快照列的题型（mining）")
    doms = {"finance": "finance", "healthcare": "healthcare", "telecom": "telecom"}
    snapshot_cols = {
        "finance": ["client_count", "manage_assets_total"],
        "telecom": ["total_spend", "participants_count", "conversion_count"],
        "healthcare": [],
    }
    for dkey, fname in doms.items():
        path = Path("output") / "submission" / f"{fname}.json"
        if not path.exists():
            continue
        items = json.load(open(path, encoding="utf-8"))
        cols = snapshot_cols.get(dkey, [])
        hits = []
        for it in items:
            sql = it.get("sql") or ""
            s = sql.lower()
            used = [c for c in cols if c.lower() in s]
            if used:
                hits.append((it["id"], it["problem"][:60], used, sql[:90]))
        print(f"\n-- {dkey}: {len(hits)} 题引用快照列")
        for hid, prob, used, sql in hits:
            print(f"    id={hid} used={used} | {prob}\n        {sql}")


if __name__ == "__main__":
    main()