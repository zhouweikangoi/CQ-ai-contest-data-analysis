import json

before = {r['id']: r for r in json.load(open('backend/data/gold_gated_before_rule23.json', encoding='utf-8'))}
after = {r['id']: r for r in json.load(open('backend/data/gold_gated_results.json', encoding='utf-8'))}
ok = lambda v: v in ('exact', 'result')

def st(rows):
    n = len(rows)
    return (sum(1 for r in rows if ok(r['verdict'])), sum(1 for r in rows if r['verdict'] == 'exact'),
            sum(1 for r in rows if r['verdict'] == 'rowcount'), sum(1 for r in rows if r['verdict'] == 'fail'))

print('改动前(规则23前): result一致/exact/rowcount/fail =', st(before.values()))
print('改动后(规则23后): result一致/exact/rowcount/fail =', st(after.values()))

gain, lose = [], []
for i in after:
    b, a = before[i], after[i]
    if ok(b['verdict']) and not ok(a['verdict']):
        lose.append((i, b['verdict'], a['verdict'], b['question']))
    elif not ok(b['verdict']) and ok(a['verdict']):
        gain.append((i, b['verdict'], a['verdict'], b['question']))
    elif b['verdict'] != a['verdict'] and ok(a['verdict']):
        gain.append((i, b['verdict'], a['verdict'], b['question']))

print(f"\n净回收(rowcount/fail -> 正确): {len(gain)} 题")
for i, b, a, q in sorted(gain):
    print(f"  [+] [{i}] {b} -> {a}  {q[:34]}")
print(f"\n误伤(原本正确 -> 变错): {len(lose)} 题")
for i, b, a, q in sorted(lose):
    print(f"  [!] [{i}] {b} -> {a}  {q[:34]}")
    print(f"      GEN: {after[i]['generated_sql'][:90]}")