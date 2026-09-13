import json, sys
sys.path.insert(0, 'backend')
from core.db import get_table_schemas

print("=== risk_metrics (finance) 列 ===")
try:
    for s in get_table_schemas('finance'):
        if s['table_name'] == 'risk_metrics':
            print(' ', [c['name'] for c in s['columns']], 'rows=', s['row_count'])
except Exception as e:
    print('err', e)
print("=== portfolios / clients 列 ===")
try:
    for s in get_table_schemas('finance'):
        if s['table_name'] in ('portfolios', 'clients'):
            print(' ', s['table_name'], [c['name'] for c in s['columns']])
except Exception as e:
    print('err', e)
print("=== monthly_bills / customers (telecom) 列 ===")
try:
    for s in get_table_schemas('telecom'):
        if s['table_name'] in ('monthly_bills', 'customers'):
            print(' ', s['table_name'], [c['name'] for c in s['columns']], 'rows=', s['row_count'])
except Exception as e:
    print('err', e)

print("\n=== 金标准里所有'前N/最高/最多'排序题 的参考答案 ===")
rows = json.load(open('backend/data/gold_gated_results.json', encoding='utf-8'))
for r in rows:
    if any(k in r['question'] for k in ('前', '最高', '最多', '最大', '最小', '最长')):
        print(f"[{r['id']}] ({r['domain']}) {r['question'][:30]}  [{r['verdict']}]")
        print(f"   EXP: {r['expected_sql'][:130]}")