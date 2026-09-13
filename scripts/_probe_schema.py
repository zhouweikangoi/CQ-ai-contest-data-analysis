"""一次性 schema 探查（已归档为 data_consistency_scan.py 的辅助；保留供排查用）"""
import sys
sys.path.insert(0, "backend")
from core.text2sql import get_table_schemas

KEYS = ("count", "total", "num", "number", "_sum", "amount", "balance",
        "existing", "starter", "joined", "sum", "store", "inventory")

for dom in ["finance", "healthcare", "telecom"]:
    print("=" * 72)
    print("DOMAIN", dom)
    for t in get_table_schemas(dom):
        tname = t["table_name"]
        cols = [c["name"] for c in t["columns"]]
        caps = [c for c in cols if any(k in c.lower() for k in KEYS)]
        print(f"  {tname}  rows={t['row_count']}  ncols={len(cols)}")
        if caps:
            print(f"      snapshot-like: {caps}")