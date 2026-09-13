import json

g = {r['id']: r for r in json.load(open('backend/data/gold_gated_results.json', encoding='utf-8'))}
a = {r['id']: r for r in json.load(open('backend/data/ab_benchmark_results.json', encoding='utf-8'))['A']}

ok = lambda r: r['verdict'] in ('exact', 'result')
diff = [i for i in a if ok(a[i]) != ok(g[i])]
exact_same = sum(1 for i in a if (a[i]['verdict'] == 'exact') == (g[i]['verdict'] == 'exact'))

print(f"gold_gated(门控): result一致 {sum(1 for r in g.values() if ok(r))}/45, exact {sum(1 for r in g.values() if r['verdict']=='exact')}/45")
print(f"A/B A(完整):       result一致 {sum(1 for r in a.values() if ok(r))}/45, exact {sum(1 for r in a.values() if r['verdict']=='exact')}/45")
print(f"结果级逐题不一致数: {len(diff)}")
print(f"exact 逐题一致数:   {exact_same}/45")
if diff:
    for i in diff:
        print(f"  [{i}] A={a[i]['verdict']} 门控={g[i]['verdict']}  {g[i]['question'][:30]}")
else:
    print("结论: 方案1(门控惯例层) 与 完整 prompt 在 45 题金标准上的结果级正确性逐题一致 —— 无回归。")