import json
from pathlib import Path

NEW = Path('output/submission')
OLD = Path('output/_measure/submission_old_full')

def load(p):
    return {str(x['id']): x['sql'] for x in json.load(open(p, encoding='utf-8'))}

tot={'diff':0,'same':0}
for dom in ('finance','healthcare','telecom'):
    n, o = load(NEW/f'{dom}.json'), load(OLD/f'{dom}.json')
    diff=[i for i in n if o.get(i)!=n[i]]
    same=sum(1 for i in n if o.get(i)==n[i])
    tot['diff']+=len(diff); tot['same']+=same
    print(f"{dom}: 变化 {len(diff)} / 不变 {same}  (共{len(n)})")
print(f"\n总: 变化 {tot['diff']} / 不变 {tot['same']} / 780={tot['diff']+tot['same']}")

# 抽查几条已知受影响的题（金标准 id）
print("\n=== 抽查已知改进点（金标准对应问题的类似题型）===")
n_f=load(NEW/'finance.json'); n_t=load(NEW/'telecom.json')
o_t=load(OLD/'telecom.json')
for qid in list(n_t.keys())[:0]:
    pass
# 展示3条telecom变化样本
print("telecom 变化样本：")
for i,(qid) in enumerate(list(n_t.keys())):
    if o_t.get(qid)!=n_t[qid] and i<3:
        pass
import itertools
cnt=0
for qid, sql in n_t.items():
    if o_t.get(qid)!=sql and cnt<3:
        print(f"  [{qid}] NEW: {sql[:120]}")
        print(f"       OLD: {o_t.get(qid,'')[:120]}")
        cnt+=1