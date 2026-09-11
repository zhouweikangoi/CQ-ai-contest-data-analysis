"""
改动后的质量测试：
A. 元问题门控误伤扫描（1467 题全量，纯函数）——门控加在主链路最前面，
   一旦误伤正常数据问题就是严重回归，必须先排除
B. /api/ask 端到端抽检（元问题 + 数据问题，真实调用模型）
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from core.meta_qa import match_meta_kind  # noqa: E402

DATA = Path(r"E:\吴组\题一数据")
STRUCT = [
    ("金融", DATA / "结构化数据/金融/merged_problems1_task.json", "problem"),
    ("医疗", DATA / "结构化数据/医疗/merged_problems2_task.json", "problem"),
    ("通信", DATA / "结构化数据/通信/merged_problems3_task.json", "problem"),
]
UNSTRUCT = [
    ("table_query", DATA / "非结构化数据/Table_Query_task.json", "question"),
    ("domain_ops", DATA / "非结构化数据/Table_Domain-specific_Operations_task.json", "question"),
    ("multi_step", DATA / "非结构化数据/Multi-step_Retrieval_task.json", "question"),
]

print("=" * 70)
print("A. 元问题门控误伤扫描（1467 题）")
print("=" * 70)
hits = []
total = 0
for label, path, key in STRUCT + UNSTRUCT:
    qs = json.loads(path.read_text(encoding="utf-8"))
    total += len(qs)
    for d in qs:
        q = (d.get(key) or "").strip()
        kind = match_meta_kind(q)
        if kind:
            hits.append((label, kind, q[:70]))
print(f"扫描 {total} 题，被门控拦下 {len(hits)} 题")
for label, kind, q in hits[:12]:
    print(f"  [{label}/{kind}] {q}")
print("  → 无命中即为零误伤" if not hits else "  ⚠️ 需逐条确认是否误伤")

print()
print("=" * 70)
print("B. /api/ask 端到端抽检（真实调用）")
print("=" * 70)
import httpx  # noqa: E402

client = httpx.Client(trust_env=False, timeout=150)  # 绕开系统代理，直连本地
META_CASES = [
    ("lmcc", "这是什么数据？"),
    ("lmcc", "有哪些表"),
    ("lmcc", "有多少行数据"),
    ("lmcc", "有哪些字段"),
    ("finance", "客户类型有哪些取值"),
    ("finance", "有没有空值"),
]
DATA_CASES = [
    ("finance", "统计不同客户类型的客户数量"),
    ("finance", "找出总资产超过1000万的客户"),
    ("finance", "列出所有姓王的客户信息"),
    ("lmcc", "统计每个学校的人数"),
    ("lmcc", "计算机科学与技术专业有多少人"),
    ("lmcc", "年龄最大的三位学员"),
]

meta_pass = data_pass = 0
for domain, q in META_CASES:
    d = client.post("http://127.0.0.1:8000/api/ask", json={"question": q, "domain": domain}).json()
    ok = d.get("intent") == "meta" and (d.get("answer") or "").strip() and not d.get("sql")
    meta_pass += ok
    print(f"{'✅' if ok else '❌'} [元问题] {q}  → intent={d.get('intent')} sql={bool(d.get('sql'))} "
          f"答:{(d.get('answer') or d.get('error') or '')[:48]}")

for domain, q in DATA_CASES:
    d = client.post("http://127.0.0.1:8000/api/ask", json={"question": q, "domain": domain}).json()
    ok = (d.get("intent") != "meta") and bool(d.get("sql")) and not d.get("error")
    data_pass += ok
    print(f"{'✅' if ok else '❌'} [数据问题] {q} → intent={d.get('intent')} 行={len(d.get('rows') or [])} "
          f"notice={(d.get('notice') or '')[:40]} sql={(d.get('sql') or '').replace(chr(10), ' ')[:60]}")

print(f"\n元问题 {meta_pass}/{len(META_CASES)} 正确 | 数据问题 {data_pass}/{len(DATA_CASES)} 未被误伤")
