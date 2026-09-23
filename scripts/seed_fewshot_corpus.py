"""
把手上所有高质量「问题 → SQL」语料灌进 RAG few-shot 索引（全量替换）。

背景：实测当前 94 条示例库对 680 题的覆盖度——**27% 的题检索不到有用示例**
（最差分数 0.07~0.18，集中在通信域），而 680 提交 SQL、金标准、官方样例这些
现成素材根本没进索引。示例库太小 → few-shot 注入帮不上忙。

语料来源（**优先级从高到低，同问题只保留权威版本**）：
  1. 官方样例答案（大赛给出）
  2. 金标准参考 SQL（verdict = exact/result/rowcount；h07 因参考口径语义分歧排除）
  3. few-shot 库启用条目（入库前已过语义校验）
  4. RAG 线上自积累（--runtime-export 导出文件；质量门禁：执行成功且非 0 行）
  5. 680 提交 SQL（**逐条执行、非 0 行才收录**）

安全：敏感域黑名单 {lmcc, api调用} 一律不收录（培训账号表含明文口令，
且 RAG 示例会被注入到发往 DeepSeek 的提示里）。

用法：
  python scripts/seed_fewshot_corpus.py                  # 重建（全量替换）
  python scripts/seed_fewshot_corpus.py --dry-run        # 只统计不写入
  python scripts/seed_fewshot_corpus.py --runtime-export archive/rag_accumulated_20260923.jsonl
"""
import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from config import Config  # noqa: E402
from core import rag  # noqa: E402

ROOT = Path(__file__).parent.parent
SUBMIT_DIR = ROOT / "output" / "submission"
BENCH = ROOT / "backend" / "data" / "benchmark_results.json"
FEWSHOT_DB = ROOT / "backend" / "data" / "few_shot.db"
SAMPLES_DIR = ROOT / "赛题1：智能数据分析系统" / "结构化数据"

DOMAINS = {"finance": "金融", "healthcare": "医疗", "telecom": "通信"}
SENSITIVE_DOMAINS = {"lmcc", "api调用"}     # 含明文口令 / 测试垃圾域，绝不收录
EXCLUDE_GOLD_IDS = {"h07"}                   # 参考口径语义分歧，不作为示例


def _rows_ok(domain: str, sql: str) -> bool:
    """执行校验：能跑通且非 0 行（宁缺毋滥，避免教模型写空结果）"""
    try:
        conn = sqlite3.connect(f"file:{Config.get_db_path(domain)}?mode=ro", uri=True)
        try:
            deadline = time.monotonic() + 10
            conn.set_progress_handler(
                lambda: 1 if time.monotonic() > deadline else 0, 100000)
            return len(conn.execute(sql).fetchall()) > 0
        finally:
            conn.close()
    except Exception:
        return False


def collect(runtime_export: Path | None, dry_run: bool) -> tuple[list[dict], dict]:
    pairs: list[dict] = []
    seen: set[tuple[str, str]] = set()
    stats = {"官方样例": 0, "金标准": 0, "few-shot库": 0, "线上自积累": 0,
             "680提交": 0, "重复跳过": 0, "执行过滤剔除": 0, "敏感域剔除": 0}

    def add(domain: str, question: str, sql: str, source: str) -> None:
        q, s = (question or "").strip(), (sql or "").strip()
        if not q or not s:
            return
        if domain in SENSITIVE_DOMAINS:
            stats["敏感域剔除"] += 1
            return
        key = (domain, q)
        if key in seen:
            stats["重复跳过"] += 1
            return
        seen.add(key)
        pairs.append({"question": q, "sql": s, "domain": domain, "source": source})

    # 1) 官方样例答案
    for domain, cn in DOMAINS.items():
        fp = SAMPLES_DIR / cn / "样例答案.json"
        if not fp.exists():
            continue
        for x in json.loads(fp.read_text(encoding="utf-8")):
            if (x.get("sql") or "").strip():
                add(domain, x.get("problem", ""), x["sql"], "official")
                stats["官方样例"] += 1

    # 2) 金标准
    if BENCH.exists():
        for x in json.loads(BENCH.read_text(encoding="utf-8")):
            if x["id"] in EXCLUDE_GOLD_IDS or x.get("verdict") not in (
                    "exact", "result", "rowcount"):
                continue
            add(x["domain"], x.get("question", ""), x.get("expected_sql", ""), "gold45")
            stats["金标准"] += 1

    # 3) few-shot 库（启用条目）
    if FEWSHOT_DB.exists():
        conn = sqlite3.connect(str(FEWSHOT_DB))
        for q, s, d in conn.execute(
                "SELECT question, sql, domain FROM few_shot WHERE enabled=1"):
            add(d, q, s, "fewshot")
            stats["few-shot库"] += 1
        conn.close()

    # 4) RAG 线上自积累（导出文件）
    if runtime_export and runtime_export.exists():
        for line in runtime_export.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            add(r.get("domain", ""), r.get("question", ""), r.get("sql", ""), "runtime")
            stats["线上自积累"] += 1

    # 5) 680 提交（执行过滤）
    for domain in DOMAINS:
        fp = SUBMIT_DIR / f"{domain}.json"
        if not fp.exists():
            continue
        for item in json.loads(fp.read_text(encoding="utf-8")):
            sql = (item.get("sql") or "").strip()
            if not sql:
                continue
            if dry_run or _rows_ok(domain, sql):
                add(domain, item.get("problem", ""), sql, "submit680")
                stats["680提交"] += 1
            else:
                stats["执行过滤剔除"] += 1

    return pairs, stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计不写入")
    ap.add_argument("--runtime-export", type=str,
                    default=str(ROOT / "archive" / "rag_accumulated_20260923.jsonl"),
                    help="RAG 线上自积累的导出文件（重建前用导出脚本导出）")
    args = ap.parse_args()

    export = Path(args.runtime_export)
    print(f"收集语料…（自积累导出: {export.name}{'' if export.exists() else ' — 不存在，跳过'}）")
    pairs, stats = collect(export if export.exists() else None, args.dry_run)
    by_domain = {}
    for p in pairs:
        by_domain[p["domain"]] = by_domain.get(p["domain"], 0) + 1

    print(f"\n语料合计: {len(pairs)} 条 | 按域: {by_domain}")
    print(f"来源统计: {json.dumps(stats, ensure_ascii=False)}")
    if stats["敏感域剔除"]:
        print(f"⚠️ 已剔除敏感域样本 {stats['敏感域剔除']} 条（{sorted(SENSITIVE_DOMAINS)}）")

    if args.dry_run:
        print("\n[dry-run] 未写入索引")
        return

    before = rag._get_client().get_collection(rag.COLL_SQL_FEWSHOT).count()
    n = rag.build_sql_fewshot_index(pairs)          # 全量替换（先删后建）
    print(f"\n✅ 索引已重建: {before} 条 → {n} 条")

    # BM25 语料必须同步重建（否则混合检索仍按旧语料召回）
    from core.rag_hybrid import bm25_path, save_bm25_corpus
    coll = rag._get_client().get_collection(rag.COLL_SQL_FEWSHOT)
    data = coll.get(include=["metadatas"])
    ids, metas = data.get("ids") or [], data.get("metadatas") or []
    texts = [(m or {}).get("question") or cid for cid, m in zip(ids, metas)]
    save_bm25_corpus(ids, texts, bm25_path(rag.COLL_SQL_FEWSHOT))
    print(f"✅ BM25 已同步重建: {len(ids)} 条 → {bm25_path(rag.COLL_SQL_FEWSHOT).name}")

if __name__ == "__main__":
    main()
