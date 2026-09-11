"""扫描 1467 题：是否含"元问题"（问数据本身是什么/说明什么，而非查数据）"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(r"E:\吴组\题一数据")

STRUCT = {
    "结构化-金融": ROOT / "结构化数据/金融/merged_problems1_task.json",
    "结构化-医疗": ROOT / "结构化数据/医疗/merged_problems2_task.json",
    "结构化-通信": ROOT / "结构化数据/通信/merged_problems3_task.json",
}
UNSTRUCT = {
    "非结构化-table_query": ROOT / "非结构化数据/Table_Query_task.json",
    "非结构化-domain_ops": ROOT / "非结构化数据/Table_Domain-specific_Operations_task.json",
    "非结构化-multi_step": ROOT / "非结构化数据/Multi-step_Retrieval_task.json",
}

# 分类规则（按优先级从上到下匹配）
CATS = [
    ("真·元问题（问数据是什么/含义/来源/可靠性）",
     re.compile(r"这是什么|是什么数据|数据的?含义|什么意思|说明(了)?什么|数据来源|数据可靠|能否判断|是否可信|解释这|这(份|张|组)数(据|表)")),
    ("结构/表头类（读表头或定位单元格即可）",
     re.compile(r"列名|哪一列|第\s*\d+\s*列|第\s*\d+\s*行|表头|单元格|列的名称|行名称|数据的?起点|编码的?起点")),
    ("解读/判断类（需要归纳，不是单纯取值）",
     re.compile(r"是否|能否|有没有?影响|趋势|为什么|原因|判断|比较.*(高|低|好|差)|属于|更(高|低|多|少)|是否(高于|低于|超过)")),
    ("计算/统计类（聚合、比率、变化）",
     re.compile(r"多少|占比|百分比|变化|增长|下降|平均|总(计|和|量)|最(大|小|高|低|多|少)|排名|率|差额|合计")),
    ("清单/筛选类（列出满足条件的项）",
     re.compile(r"列出|哪些|哪几|找出|列举|返回")),
]


def classify(q: str) -> str:
    for name, pat in CATS:
        if pat.search(q):
            return name
    return "其他"


def scan(label: str, path: Path) -> tuple:
    data = json.loads(path.read_text(encoding="utf-8"))
    key = "problem" if "problem" in (data[0] if data else {}) else "question"
    qs = [(str(d.get(key) or ""), d) for d in data]
    counter = Counter(classify(q) for q, _ in qs)
    return label, qs, counter


print("=" * 68)
print("结构化 680 题：是否全部要求输出 SQL")
print("=" * 68)
total = 0
with_sql_kw = 0
for label, path in STRUCT.items():
    data = json.loads(path.read_text(encoding="utf-8"))
    total += len(data)
    n = sum(1 for d in data if "SQL" in (d.get("problem") or ""))
    with_sql_kw += n
    print(f"  {label}: {len(data)} 题，含「请输出对应SQL语句」{n} 题")
print(f"  合计 {total} 题，要求输出 SQL 的 {with_sql_kw} 题 ({100*with_sql_kw/total:.1f}%)")

print()
print("=" * 68)
print("非结构化 787 题：问题类型分布")
print("=" * 68)
grand = Counter()
samples = {}
all_unstructured = []
for label, path in UNSTRUCT.items():
    lab, qs, counter = scan(label, path)
    all_unstructured.append((lab, qs))
    grand.update(counter)
    print(f"\n【{lab}】共 {len(qs)} 题")
    for cat, n in counter.most_common():
        print(f"    {cat:<40} {n:>4}  ({100*n/len(qs):.0f}%)")
        samples.setdefault((lab, cat), [q for q, _ in qs if classify(q) == cat][:3])

print("\n" + "=" * 68)
print("非结构化总计分类")
print("=" * 68)
for cat, n in grand.most_common():
    print(f"  {cat:<40} {n:>4}")

print()
print("=" * 68)
print("「真·元问题」命中明细（重点）")
print("=" * 68)
hit = 0
for lab, qs in all_unstructured:
    for q, d in qs:
        if classify(q).startswith("真·元问题"):
            hit += 1
            print(f"  [{lab}] #{str(d.get('id'))[:10]} {q[:80]}")
for lab, path in STRUCT.items():
    data = json.loads(path.read_text(encoding="utf-8"))
    for d in data:
        if classify(d.get("problem") or "").startswith("真·元问题"):
            hit += 1
            print(f"  [{lab}] #{d.get('id')} {d['problem'][:80]}")
print(f"\n  真·元问题命中：{hit} / 1467")

print()
print("=" * 68)
print("各类样例（看边界是否判对）")
print("=" * 68)
for (lab, cat), lst in list(samples.items())[:14]:
    print(f"  [{lab} / {cat[:14]}]")
    for q in lst[:2]:
        print(f"      {q[:96]}")
