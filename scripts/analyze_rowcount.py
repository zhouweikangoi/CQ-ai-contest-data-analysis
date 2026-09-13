import json

rows = json.load(open('backend/data/gold_gated_results.json', encoding='utf-8'))
rc = [r for r in rows if r['verdict'] == 'rowcount']
fl = [r for r in rows if r['verdict'] == 'fail']
print(f"=== rowcount {len(rc)} 题 ===")
for i, r in enumerate(rc, 1):
    print(f"\n[{i}] {r['id']} ({r['domain']}) {r['question'][:40]}")
    print(f"  GEN: {r['generated_sql'][:160]}")
    print(f"  EXP: {r['expected_sql'][:160]}")
print(f"\n=== fail {len(fl)} 题 (顺带看根因) ===")
for r in fl:
    print(f"\n[{r['id']}] ({r['domain']}) {r['question'][:40]}")
    print(f"  GEN: {r['generated_sql'][:160]}")
    print(f"  EXP: {r['expected_sql'][:160]}")
    print(f"  reason: {r['reason'][:80]}")