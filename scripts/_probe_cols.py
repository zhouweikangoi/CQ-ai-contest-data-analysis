"""一次性关键表列探查（保留供排查用）"""
import sys
sys.path.insert(0, "backend")
from core.text2sql import get_table_schemas

WANT = {
    "finance": ["managers", "clients"],
    "telecom": ["marketing_campaigns", "subscriptions", "customers", "monthly_bills"],
    "healthcare": ["departments_wards", "medical_encounters", "medical_staff"],
}
for dom, tabs in WANT.items():
    print("=" * 72)
    print("DOMAIN", dom)
    for t in get_table_schemas(dom):
        if t["table_name"] in tabs:
            print(f"  -- {t['table_name']} rows={t['row_count']}")
            for c in t["columns"]:
                print("      %-28s %s" % (c["name"], c["type"]))