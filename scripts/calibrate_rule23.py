import json, re

rows = json.load(open('backend/data/gold_gated_results.json', encoding='utf-8'))

PURE = re.compile(r'(找出|列出|显示|查看|查出)', re.IGNORECASE)
RANK = re.compile(r'(前\s*\d+|最多|最少|最高|最低|最大|最小)|统计|数量|人数|总额|次数|总时长|平均')
# 欲加入基底的通用规则：纯"找出记录"(无统计/排名) -> SELECT *；排名/统计 -> 最小列+COUNT(*)
print("=== 现状已正确(✅)但可能被新通用规则影响的风险题 ===")
risky = 0
for r in rows:
    if r['verdict'] not in ('exact', 'result'):
        continue
    q = r['question']; g = r['generated_sql']; e = r['expected_sql']
    is_pure = bool(PURE.search(q)) and not RANK.search(q)
    gen_star = 'SELECT *' in g or 'SELECT *' in e
    if is_pure and not gen_star:
        risky += 1
        print(f"[{r['id']}] PURE且参考/生成都非*（新规则会改它）: {q[:34]}")
        print(f"    GEN: {g[:90]}"); print(f"    EXP: {e[:90]}")
print(f"\n纯找出且当前非*的题数量 = {risky}（这些若被新规则改成 SELECT * 就会回归）")