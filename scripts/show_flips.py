import json
rows = json.load(open('backend/data/gold_gated_results.json', encoding='utf-8'))
for r in rows:
    if r['id'] in ('f07', 'f10'):
        print(f"[{r['id']}] ({r['verdict']}) {r['question']}")
        print(f"  GEN: {r['generated_sql']}")
        print(f"  EXP: {r['expected_sql']}\n")