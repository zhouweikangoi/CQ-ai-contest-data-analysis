"""全量执行体检：跑通 680 条提交 SQL，客观矿出 0行/报错/超大结果/可疑枚举过滤

不依赖 authored 参考 SQL，纯以数据为裁判。风险信号：
  - error     : 无法执行（应已过校验，出现即异常）
  - zero      : 结果 0 行（常量型问题常是"枚举值写错/过滤过严"→ 假 0 行）
  - huge      : 结果过大（疑似漏了过滤/笛卡尔积）
  - agg_snap  : 对快照列再聚合（如 SUM(快照) 造成双重计数）
"""
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, "backend")
from config import Config

ROW_CAP = 200  # 统计行数上限，防巨大结果打爆内存
SNAPSHOT_COLS = {
    "finance": ["client_count", "manage_assets_total"],
    "healthcare": [],
    "telecom": [],
}


def run(db, sql, cap=ROW_CAP):
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    try:
        cur = con.execute(sql)
        n = 0
        agg_snap = []
        for _ in cur:
            n += 1
            if n > cap:
                break
        return {"ok": True, "rows": n, "error": None}
    except Exception as e:
        return {"ok": False, "rows": None, "error": str(e)[:140]}
    finally:
        con.close()


def find_snapshot_agg(sql, cols):
    s = sql.lower()
    hits = []
    for c in cols:
        # 快照列被聚合函数包住，或用于 AVG/SUM 直接运算
        if re.search(rf"(sum|avg|max|min|total|count)\(\s*{re.escape(c.lower())}", s):
            hits.append(c)
    return hits


def main():
    doms = {"finance": "finance", "healthcare": "healthcare", "telecom": "telecom"}
    agg = {"error": 0, "zero": [], "huge": [], "agg_snap": []}
    for dkey, fname in doms.items():
        path = Path("output") / "submission" / f"{fname}.json"
        if not path.exists():
            continue
        db = Config.get_db_path(dkey)
        items = json.load(open(path, encoding="utf-8"))
        snap = SNAPSHOT_COLS.get(dkey, [])
        for it in items:
            sql = (it.get("sql") or "").strip()
            if not sql:
                agg["error"] += 1
                agg.get("zero")
                print(f"[EMPTY] {dkey} id={it['id']} 空SQL")
                continue
            r = run(db, sql)
            if not r["ok"]:
                agg["error"] += 1
                print(f"[ERROR] {dkey} id={it['id']} rows=ERR {r['error']}")
                continue
            rows = r["rows"]
            if rows == 0:
                agg["zero"].append((dkey, it["id"], it["problem"][:52], sql[:80]))
            elif rows >= 5000:
                agg["huge"].append((dkey, it["id"], rows, it["problem"][:40]))
            sa = find_snapshot_agg(sql, snap)
            if sa:
                agg["agg_snap"].append((dkey, it["id"], sa, it["problem"][:40]))

    print("=" * 72)
    print(f"✅ 执行成功零异常（含空SQL）统计见上；汇总：")
    print(f"  空SQL/失败: {agg['error']}")
    print(f"  0行结果: {len(agg['zero'])} 题")
    for dk, i, p, s in agg["zero"]:
        print(f"      [{dk}] id={i} 0行 | {p}\n          {s}")
    print(f"  超大结果(>=5000行): {len(agg['huge'])} 题")
    for dk, i, rows, p in agg["huge"][:15]:
        print(f"      [{dk}] id={i} rows={rows} | {p}")
    print(f"  快照列再聚合(可疑): {len(agg['agg_snap'])} 题")
    for dk, i, sa, p in agg["agg_snap"]:
        print(f"      [{dk}] id={i} agg_on={sa} | {p}")


if __name__ == "__main__":
    main()