"""
RAG 索引清洗 — 删除污染条目、合并同题多答案、重建 BM25

用法：
    python scripts/clean_rag_index.py            # 只统计，不改动（dry-run）
    python scripts/clean_rag_index.py --apply    # 实际执行清洗

清洗规则（按优先级）：
  D1 无 FROM 的 SQL、纯常量 SELECT（测试/压测/预热残留）
  D2 问题含 压测/测试/预热 等非真实业务语
  D3 domain 不属于三个内置业务域（上传演示残留）
  M1 同一问题的多条答案，只保留一条

M1 保留优先级：benchmark 参考 SQL > few_shot.db 启用示例 > SQL 更完整者
"""
import argparse
import json
import re
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

VALID_DOMAINS = {"finance", "healthcare", "telecom"}
PROBE_RE = re.compile(r"压测|测试问题|预热|冒烟|smoke|probe|^测试")
SUFFIX_RE = re.compile(r"[，,]\s*请输出对应\s*SQL\s*语句\s*$", re.I)


def has_repeat(q: str) -> bool:
    """同一 8 字片段重复 3 次以上 → 并发/重试测试留下的畸形问题"""
    if len(q) < 20:
        return False
    for i in range(0, len(q) - 8, 4):
        if q.count(q[i:i + 8]) >= 3:
            return True
    return False


_QUOTE_RE = re.compile(r"['\u2018\u2019\"]([^'\u2018\u2019\"]{1,12})['\u2018\u2019\"]")


def value_substituted(q: str, sql: str) -> bool:
    """问题里明确写了某个取值，SQL 里却一个都没出现 → 取值被静默替换。

    实例：问「风险等级为'高风险'」，SQL 写成 risk_level = '进取'。
    这类示例会把错误映射当规范教给模型，危害远大于少一条例题。
    已知误伤：中文值→编码（'冻结' → status = 2）本可正确，一并剔除，
    因为值域映射应由 schema 提示承担，不该靠示例教。
    """
    quoted = _QUOTE_RE.findall(q or "")
    if not quoted:
        return False
    miss = [v for v in quoted if v not in (sql or "")]
    return bool(miss) and len(miss) == len(quoted)


def norm_q(q: str) -> str:
    q = SUFFIX_RE.sub("", (q or "").strip())
    return re.sub(r"[\s，。、？！,.?!]", "", q).lower()


def norm_sql(s: str) -> str:
    s = (s or "").strip().rstrip(";")
    s = re.sub(r"\s+", " ", s)
    return s.lower()


def load_expected() -> dict[str, set[str]]:
    """benchmark 里每个问题对应的参考 SQL（归一化）"""
    p = Path(__file__).parent / "benchmark.json"
    out: dict[str, set[str]] = defaultdict(set)
    if p.exists():
        for item in json.load(open(p, encoding="utf-8")):
            out[norm_q(item["question"])].add(norm_sql(item["expected_sql"]))
    return out


def load_enabled_examples() -> dict[str, set[str]]:
    """few_shot.db 中已启用示例的 SQL（归一化）"""
    out: dict[str, set[str]] = defaultdict(set)
    db = Path(__file__).parent.parent / "backend" / "data" / "few_shot.db"
    if not db.exists():
        return out
    conn = sqlite3.connect(db)
    try:
        for q, sql in conn.execute("SELECT question, sql FROM few_shot WHERE enabled=1"):
            out[norm_q(q)].add(norm_sql(sql))
    finally:
        conn.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="实际执行删除")
    args = ap.parse_args()

    from core import rag
    from core.rag_hybrid import build_bm25_index, save_bm25_index, save_bm25_corpus, bm25_path

    client = rag._get_client()
    if client is None:
        print("chroma 客户端不可用")
        return 1
    coll = client.get_collection(rag.COLL_SQL_FEWSHOT)

    data = coll.get(include=["metadatas"])
    ids, metas = data["ids"], data["metadatas"]
    print(f"当前索引条目：{len(ids)}")

    expected = load_expected()
    enabled = load_enabled_examples()

    drop: dict[str, str] = {}       # id -> 原因
    keep: list[tuple[str, dict]] = []

    for rid, m in zip(ids, metas):
        q, sql, dom = m.get("question", ""), m.get("sql", ""), m.get("domain", "")
        if not re.search(r"\bFROM\b", sql or "", re.I):
            drop[rid] = "D1 无 FROM"
            continue
        if re.fullmatch(r"\s*SELECT\s+[\d'\"\s]+\s*;?\s*", sql or "", re.I):
            drop[rid] = "D1 纯常量 SELECT"
            continue
        if PROBE_RE.search(q or ""):
            drop[rid] = "D2 压测/测试语"
            continue
        if dom not in VALID_DOMAINS:
            drop[rid] = f"D3 域残留({dom})"
            continue
        if has_repeat(q or ""):
            drop[rid] = f"D4 问题文本畸形({len(q)}字)"
            continue
        if value_substituted(q or "", sql or ""):
            drop[rid] = "D5 取值被替换"
            continue
        keep.append((rid, m))

    # M1 同题去重
    groups: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for rid, m in keep:
        groups[norm_q(m.get("question", ""))].append((rid, m))

    survivors: list[tuple[str, dict]] = []
    merged = 0
    for key, items in groups.items():
        if len(items) == 1:
            survivors.append(items[0])
            continue
        merged += 1

        def rank(item):
            sql = norm_sql(item[1].get("sql", ""))
            if sql in expected.get(key, set()):
                return (0, -len(sql))
            if sql in enabled.get(key, set()):
                return (1, -len(sql))
            return (2, -len(sql))

        items_sorted = sorted(items, key=rank)
        survivors.append(items_sorted[0])
        for rid, _ in items_sorted[1:]:
            drop[rid] = "M1 同题重复"

    print(f"拟删除：{len(drop)} 条（其中同题合并 {merged} 组）")
    reasons = defaultdict(int)
    for r in drop.values():
        reasons[r.split("(")[0]] += 1
    for r, n in sorted(reasons.items()):
        print(f"    {r}: {n}")

    samples = [d for d in drop.items() if d[1].startswith(("D1", "D2", "D3"))][:8]
    if samples:
        print("  抽样：")
        id2m = dict(zip(ids, metas))
        for rid, why in samples:
            m = id2m[rid]
            print(f"    [{why}] {m.get('question','')[:36]} | {' '.join((m.get('sql') or '').split())[:52]}")

    print(f"保留：{len(survivors)} 条")

    if not args.apply:
        print("\n（dry-run，未改动。加 --apply 执行）")
        return 0
    if drop:
        coll.delete(ids=list(drop.keys()))
        print(f"\n已删除 {len(drop)} 条")
    else:
        print("\n无需删除，直接重建 BM25")

    # 重建 BM25 一律以「collection 当前实际内容」为准，避免删除后 id 悬空
    data2 = coll.get(include=["metadatas"])
    recs = [{"id": rid, "text": m.get("question", ""), "question": m.get("question", ""),
             "sql": m.get("sql", ""), "domain": m.get("domain", "")}
            for rid, m in zip(data2["ids"], data2["metadatas"])]
    idx = build_bm25_index(recs, id_key="id", text_key="text")
    path = bm25_path(rag.COLL_SQL_FEWSHOT)
    save_bm25_index(idx, path)
    save_bm25_corpus([r["id"] for r in recs], [r["text"] for r in recs], path)
    rag._BM25_CACHE.pop(rag.COLL_SQL_FEWSHOT, None)
    rag.write_marker(rerank_model="BAAI/bge-reranker-base", bm25_version=2)

    print(f"BM25 重建完成（{len(recs)} 条）；marker 已更新")
    print(f"索引剩余：{coll.count()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
