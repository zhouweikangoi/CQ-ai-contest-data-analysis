import json

def load(p): return {r['id']: r for r in json.load(open(p, encoding='utf-8'))}
before = load('backend/data/gold_gated_before_24_25.json')
after = load('backend/data/gold_gated_results.json')
ok = lambda v: v in ('exact', 'result')

def st(d):
    r = list(d.values())
    return (sum(1 for x in r if ok(x['verdict'])), sum(1 for x in r if x['verdict']=='exact'),
            sum(1 for x in r if x['verdict']=='rowcount'), sum(1 for x in r if x['verdict']=='fail'))

print('规则24/25+few-shot前:', 'result一致/exact/rowcount/fail =', st(before))
print('规则24/25+few-shot后:', 'result一致/exact/rowcount/fail =', st(after))

gain = [i for i in after if not ok(before[i]['verdict']) and ok(after[i]['verdict'])]
lose = [i for i in after if ok(before[i]['verdict']) and not ok(after[i]['verdict'])]
also_exact = [i for i in after if ok(before[i]['verdict']) and ok(after[i]['verdict'])
              and before[i]['verdict']=='result' and after[i]['verdict']=='exact']
print(f"\n净回收 {len(gain)}:", [f"{i}:{before[i]['verdict']}->{after[i]['verdict']}" for i in sorted(gain)])
print(f"误伤 {len(lose)}:", [f"{i}:{before[i]['verdict']}->{after[i]['verdict']}" for i in sorted(lose)])
print(f"锦上添花 result->exact {len(also_exact)}:", sorted(also_exact))
if lose:
    for i in sorted(lose):
        print(f"  [!] {after[i]['question'][:34]}")
        print(f"      GEN: {after[i]['generated_sql'][:100]}")
print("\n剩余非精确(结果层未达)题:", sorted([i for i in after if not ok(after[i]['verdict'])]))