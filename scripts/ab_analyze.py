import json
from collections import defaultdict

d = json.load(open('backend/data/ab_benchmark_results.json', encoding='utf-8'))
A, B = d['A'], d['B']


def stats(r):
    n = len(r)
    exact = sum(1 for x in r if x['verdict'] == 'exact')
    rk = sum(1 for x in r if x['verdict'] in ('exact', 'result'))
    rc = sum(1 for x in r if x['verdict'] == 'rowcount')
    return n, exact, rk, rc


print('总体命中率')
print('=' * 70)
for v, name in (('A', '完整 Prompt'), ('B', '剥离 16/17/23')):
    n, exact, rk, rc = stats(d[v])
    print(f"{v}（{name}）  n={n}")
    print(f"  SQL完全匹配 {exact} ({exact/n*100:.1f}%) | 结果一致 {rk} ({rk/n*100:.1f}%) | 行数一致 {rc} | 失败 {n-rk-rc}")

print()
print('按难度（结果一致率 exact+result）')
for df in ['simple', 'medium', 'hard']:
    sa = [x for x in A if x['difficulty'] == df]
    sb = [x for x in B if x['difficulty'] == df]
    def rl(s):
        return sum(1 for x in s if x['verdict'] in ('exact', 'result'))
    print(f"  {df}: A {rl(sa)}/{len(sa)} ({rl(sa)/len(sa)*100:.1f}%)  vs  B {rl(sb)}/{len(sb)} ({rl(sb)/len(sb)*100:.1f}%)")

print()
print('逐题差异')
print('=' * 70)
bmap = {x['id']: x for x in B}
amap = {x['id']: x for x in A}
ok = lambda x: x['verdict'] in ('exact', 'result')
for aid, a in amap.items():
    b = bmap[aid]
    if a['verdict'] == b['verdict']:
        continue
    da = 'OK' if ok(a) else 'X'
    db = 'OK' if ok(b) else 'X'
    flag = '*** 靠规则拉回(A对B错)' if da == 'OK' and db == 'X' else \
           '*** 规则反而害了(A错B对)' if da == 'X' and db == 'OK' else \
           f'(A {a["verdict"]}/B {b["verdict"]})'
    print(f"[{aid}] ({a['difficulty']}) A={da} B={db} {flag}")
    print(f"    Q: {a['question'][:46]}")
    if a['generated_sql'] != b['generated_sql']:
        print(f"    A_SQL: {a['generated_sql'][:70]}")
        print(f"    B_SQL: {b['generated_sql'][:70]}")
    else:
        print(f"    (两变体 SQL 相同: {a['generated_sql'][:70]})")