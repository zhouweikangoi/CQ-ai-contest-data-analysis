"""
Held-out 泛化评测（含泄漏探针 + RAG 开关对照）

目的：回答"84.4% 是不是在索引原题上刷出来的"。

三件事：
1. 泄漏探针：对每题检索 top-5 历史 Q→SQL，用「问题文本相似度」判定索引里
   是否存在这道题本身（same_question / near_dup / related / none）。
   原 45 题里大量题目本身就是索引条目（bge-m3 余弦 0.9999），held-out 题
   若探针结果是 none，才说明测的是泛化而非记忆。
2. 双组对照：--mode both 时先跑 RAG 关闭组（基线），再跑 RAG 开启组。
   RAG 关闭 = 只关动态示例注入，静态 few-shot 保留（那是提示词工程，不是检索）。
3. 判定四档：exact / result（行序一致）/ resultset（集合一致，忽略行序）/ rowcount。
   原脚本只有前三档，held-out 题带 ORDER BY 的并列值容易因行序误判，
   故新增 resultset 一档并单独统计。

用法：
  python run_benchmark_heldout.py --mode both
  python run_benchmark_heldout.py --mode on --only fh,hh
"""
import argparse
import asyncio
import difflib
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from config import Config  # noqa: E402

HELD_FILE = Path(__file__).parent / "benchmark_heldout.json"
ORIG_FILE = Path(__file__).parent / "benchmark.json"
OUT_FILE = Path(__file__).parent.parent / "backend" / "data" / "benchmark_heldout_results.json"

_SUFFIX_RE = re.compile(r"(请)?(输出|给出|生成)?(对应|相应的)?\s*sql\s*(语句|查询)?\s*[。.]?$", re.I)
_PUNCT_RE = re.compile(r"[\s，。、？！,.?!:：;；\"'“”‘’()（）\[\]【】]+")


def norm_question(q: str) -> str:
    """问题归一化：去标点与「请输出SQL」类尾巴，用于同题判定"""
    s = _PUNCT_RE.sub("", (q or "").strip())
    return _SUFFIX_RE.sub("", s).lower()


def norm_sql(sql: str) -> str:
    sql = (sql or "").strip().rstrip(";").strip()
    return re.sub(r"\s+", " ", sql).lower()


def execute(db_path: str, sql: str):
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = conn.execute(sql).fetchall()
        conn.close()
        return rows
    except Exception:
        return None


def canon(rows) -> list:
    """行集合规范化：忽略行序，用于 resultset 判定"""
    return sorted(repr(tuple(r)) for r in rows)


def judge(exp_sql: str, gen_sql: str, exp_rows, gen_rows) -> tuple[str, str]:
    if gen_rows is None:
        return "fail", "生成 SQL 不可执行"
    if norm_sql(gen_sql) == norm_sql(exp_sql):
        return "exact", "SQL 完全匹配"
    if gen_rows == exp_rows:
        return "result", "结果逐行一致"
    if canon(gen_rows) == canon(exp_rows):
        return "resultset", "结果集合一致(行序不同)"
    if len(gen_rows) == len(exp_rows):
        return "rowcount", "行数一致(列选择差异)"
    return "fail", f"行数不同(生成{len(gen_rows)} vs 预期{len(exp_rows)})"


def build_schema_vocab() -> set[str]:
    """三域所有表名 + 列名，用于从 SQL 中抽取"系统可识别的标识符"。
    只比对这些词，避免把 cnt/total 之类别名当成语义信号。"""
    vocab = set()
    for d in ("finance", "healthcare", "telecom"):
        try:
            conn = sqlite3.connect(f"file:{Config.get_db_path(d)}?mode=ro", uri=True)
            for (t,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name!='sqlite_sequence'"):
                vocab.add(t.lower())
                for r in conn.execute(f"PRAGMA table_info({t})"):
                    vocab.add(str(r[1]).lower())
            conn.close()
        except Exception:
            pass
    return vocab


SCHEMA_VOCAB = None
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def sql_idents(sql: str) -> set[str]:
    """SQL 中命中的 schema 标识符集合（表名 + 列名）"""
    global SCHEMA_VOCAB
    if SCHEMA_VOCAB is None:
        SCHEMA_VOCAB = build_schema_vocab()
    return {t.lower() for t in _IDENT_RE.findall(sql or "") if t.lower() in SCHEMA_VOCAB}


_AGG_RE = re.compile(r"\b(COUNT|SUM|AVG|MAX|MIN)\s*\(", re.I)
_GROUP_RE = re.compile(r"\bGROUP\s+BY\s+(.+?)(?=\bORDER\s+BY\b|\bHAVING\b|\bLIMIT\b|$)",
                       re.I | re.S)


def struct_sig(sql: str) -> tuple:
    """SQL 操作形状：聚合函数集合 + GROUP BY 字段 + 是否有 WHERE/LIMIT。
    同字段不同聚合（各类型平均收益率 vs 某类型明细）是两道题，靠标识符无法区分，
    必须比这个。"""
    s = sql or ""
    aggs = tuple(sorted({m.group(1).upper() for m in _AGG_RE.finditer(s)}))
    m = _GROUP_RE.search(s)
    groups = tuple(sorted(t.strip().lower() for t in m.group(1).split(","))) if m else ()
    return (aggs, groups, bool(re.search(r"\bWHERE\b", s, re.I)),
            bool(re.search(r"\bLIMIT\b", s, re.I)))


def leak_level(q: str, exp_sql: str, top: dict) -> tuple[str, float, float]:
    """双信号判定索引里是否存在本题：
    - 问题文本相似度：识别同义改写的问法
    - 表/列标识符 Jaccard + 操作形状一致：识别"换问法但同解法"。
      用标识符而非 SQL 文本，因为 payment_method 与 payment_status 只差几个字符，
      却是两个不同问题；再叠加聚合/分组形状，排除"同字段不同聚合"的假同题。
    """
    rq = norm_question(top.get("question", ""))
    qq = norm_question(q)
    if not rq:
        return "none", 0.0, 0.0
    q_ratio = difflib.SequenceMatcher(None, qq, rq).ratio()
    a, b = sql_idents(exp_sql), sql_idents(top.get("sql", ""))
    s_ratio = len(a & b) / len(a | b) if (a or b) else 0.0
    same_shape = struct_sig(exp_sql) == struct_sig(top.get("sql", ""))
    if rq == qq:
        return "same_question", q_ratio, s_ratio
    if q_ratio >= 0.90 or (s_ratio >= 0.75 and same_shape):
        return "near_dup", q_ratio, s_ratio
    if q_ratio >= 0.70 or s_ratio >= 0.60:
        return "related", q_ratio, s_ratio
    return "none", q_ratio, s_ratio


async def probe(questions: list[dict]) -> dict:
    """泄漏探针：检索 top-5，记录相似度与同题判定"""
    from core import rag

    out = {}
    print("\n[探针] 索引同题检测（top-5 检索）")
    print(f"{'id':6s} {'top1':>7s} {'问相似':>7s} {'SQL相似':>8s} {'等级':13s} top1 历史问题")
    for q in questions:
        try:
            hits = await rag.search_similar_sql(q["question"], domain=q["domain"], top_k=5)
        except Exception as e:
            hits = []
            print(f"  {q['id']} 探针失败: {e}")
        top = hits[0] if hits else {}
        lvl, q_ratio, s_ratio = leak_level(q["question"], q["expected_sql"], top) if top \
            else ("none", 0.0, 0.0)
        out[q["id"]] = {
            "top1_score": round(float(top.get("score", 0)), 4) if top else 0.0,
            "top1_question": top.get("question", ""),
            "top1_sql": top.get("sql", ""),
            "text_ratio": round(q_ratio, 3),
            "sql_ratio": round(s_ratio, 3),
            "leak": lvl,
            "top3": [
                {"question": h.get("question", ""), "score": round(float(h.get("score", 0)), 4)}
                for h in hits[:3]
            ],
        }
        print(f"{q['id']:6s} {out[q['id']]['top1_score']:7.4f} {q_ratio:7.3f} {s_ratio:8.3f} "
              f"{lvl:13s} {out[q['id']]['top1_question'][:32]}")
    return out


def patch_modules(rag_on: bool):
    """RAG 开关 + 禁用批内语义缓存（避免题目之间互相喂答案）"""
    import core.text2sql as t2s

    async def _no_cache(question, domain):
        return None

    async def _no_store(question, sql, domain):
        return None

    t2s._cache_lookup = _no_cache
    t2s._cache_store = _no_store

    if not rag_on:
        async def _no_rag(question, domain, max_examples=3):
            return ""
        t2s._build_rag_fewshot = _no_rag


async def run_group(questions: list[dict], rag_on: bool) -> list[dict]:
    from core.safety import validate_sql
    from core.text2sql import generate_sql, fix_sql

    patch_modules(rag_on)
    results = []
    label = "RAG ON" if rag_on else "RAG OFF"
    print(f"\n[评测] {label} — {len(questions)} 题")
    for i, q in enumerate(questions, 1):
        db = Config.get_db_path(q["domain"])
        t0 = time.time()
        try:
            r = await generate_sql(q["question"], domain=q["domain"])
            sql, err = r.get("sql", ""), r.get("error")
            if sql and not err:
                ok, msg = validate_sql(sql, domain=q["domain"])
                tries = 0
                while not ok and tries < 2:
                    tries += 1
                    fr = await fix_sql(q["question"], sql, msg, domain=q["domain"])
                    if fr.get("error") or not fr.get("sql"):
                        break
                    sql = fr["sql"]
                    ok, msg = validate_sql(sql, domain=q["domain"])
                if not ok:
                    sql, err = sql, f"安全校验未通过: {msg}"
        except Exception as e:
            sql, err = "", f"调用失败: {str(e)[:60]}"
        dt = time.time() - t0

        if err or not sql:
            verdict, reason = "fail", err or "空 SQL"
            gen_rows = None
        else:
            exp_rows = execute(db, q["expected_sql"])
            gen_rows = execute(db, sql)
            verdict, reason = judge(q["expected_sql"], sql, exp_rows, gen_rows)

        mark = {"exact": "✅ exact", "result": "✅ result", "resultset": "✅ set",
                "rowcount": "🟡 count", "fail": "❌ fail"}[verdict]
        print(f"  [{i:2d}/{len(questions)}] {q['id']} {mark:9s} {dt:5.1f}s  {q['question'][:28]}")
        results.append({
            "id": q["id"], "domain": q["domain"], "difficulty": q["difficulty"],
            "dims": q.get("dims", ""), "question": q["question"],
            "expected_sql": q["expected_sql"], "generated_sql": sql,
            "verdict": verdict, "reason": reason, "seconds": round(dt, 1),
            "group": label,
        })
        time.sleep(0.2)
    return results


def summarize(results: list[dict], label: str) -> dict:
    total = len(results)
    c = {k: sum(1 for r in results if r["verdict"] == k)
         for k in ("exact", "result", "resultset", "rowcount", "fail")}
    strict = c["exact"]
    res_ok = c["exact"] + c["result"]
    logic = res_ok + c["resultset"] + c["rowcount"]
    print(f"\n{'=' * 66}\n📊 {label}  ({total} 题)")
    print(f"  SQL 完全匹配 : {strict}/{total} ({strict / total * 100:.1f}%)")
    print(f"  结果逐行一致 : {res_ok}/{total} ({res_ok / total * 100:.1f}%)")
    print(f"  结果集合一致 : {res_ok + c['resultset']}/{total} "
          f"({(res_ok + c['resultset']) / total * 100:.1f}%)")
    print(f"  逻辑正确合计 : {logic}/{total} ({logic / total * 100:.1f}%)")
    for d in ("simple", "medium", "hard"):
        sub = [r for r in results if r["difficulty"] == d]
        if sub:
            ok = sum(1 for r in sub if r["verdict"] != "fail")
            print(f"    [{d:6s}] {ok}/{len(sub)} ({ok / len(sub) * 100:.0f}%)")
    for d in ("finance", "healthcare", "telecom"):
        sub = [r for r in results if r["domain"] == d]
        if sub:
            ok = sum(1 for r in sub if r["verdict"] != "fail")
            print(f"    [{d:10s}] {ok}/{len(sub)} ({ok / len(sub) * 100:.0f}%)")
    fails = [r for r in results if r["verdict"] == "fail"]
    if fails:
        print(f"\n❌ 失败 {len(fails)} 题：")
        for r in fails:
            print(f"  [{r['id']}] {r['question']}")
            print(f"     预期: {r['expected_sql'][:96]}")
            print(f"     生成: {(r['generated_sql'] or '')[:96]}")
            print(f"     原因: {r['reason']}")
    return {"label": label, "total": total, **c,
            "pct_exact": round(strict / total * 100, 1),
            "pct_result": round(res_ok / total * 100, 1),
            "pct_resultset": round((res_ok + c["resultset"]) / total * 100, 1),
            "pct_logic": round(logic / total * 100, 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["on", "off", "both"], default="both")
    ap.add_argument("--only", default="", help="按 id 前缀过滤，如 fh,hh")
    ap.add_argument("--no-probe", action="store_true")
    ap.add_argument("--probe-only", action="store_true", help="只跑泄漏探针，不调 LLM")
    args = ap.parse_args()

    questions = json.load(open(HELD_FILE, encoding="utf-8"))
    if args.only:
        prefixes = tuple(p.strip() for p in args.only.split(",") if p.strip())
        questions = [q for q in questions if q["id"].startswith(prefixes)]
    print(f"🧪 held-out 评测集：{len(questions)} 题（{HELD_FILE.name}）")

    # 预期 SQL 自检
    bad = [q["id"] for q in questions if execute(Config.get_db_path(q["domain"]),
                                                 q["expected_sql"]) is None]
    if bad:
        print(f"❌ 预期 SQL 不可执行: {bad}")
        return

    probes = {} if args.no_probe else asyncio.run(probe(questions))

    if args.probe_only:
        by = {}
        for k, v in probes.items():
            by.setdefault(v["leak"], []).append(k)
        print("\n泄漏分级：")
        for lvl in ("same_question", "near_dup", "related", "none"):
            ids = by.get(lvl, [])
            print(f"  {lvl:14s} {len(ids):2d} 题  {', '.join(ids)}")
        print(f"\n严格 held-out（无同题/近同题）：{len(by.get('none', []))}/{len(probes)} 题")
        OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(OUT_FILE, "w", encoding="utf-8") as f:
            json.dump({"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                       "probes": probes}, f, ensure_ascii=False, indent=1)
        return

    groups = []
    if args.mode in ("off", "both"):
        groups.append(asyncio.run(run_group(questions, rag_on=False)))
    if args.mode in ("on", "both"):
        groups.append(asyncio.run(run_group(questions, rag_on=True)))

    summaries = []
    strict_ids = {k for k, v in probes.items() if v["leak"] == "none"}
    for g in groups:
        if not g:
            continue
        label = g[0]["group"]
        summaries.append(summarize(g, label))
        sub = [r for r in g if r["id"] in strict_ids]
        if probes and sub and len(sub) < len(g):
            summaries.append(summarize(sub, f"{label} · 严格子集（索引无同题）"))

    # 对照差异（逐题）
    if len(groups) == 2:
        off = {r["id"]: r for r in groups[0]}
        on = {r["id"]: r for r in groups[1]}
        print(f"\n{'=' * 66}\n🔀 RAG 增益逐题对比（off → on）")
        gain = lose = 0
        for qid in off:
            a, b = off[qid]["verdict"], on[qid]["verdict"]
            if a == b:
                continue
            rank = {"fail": 0, "rowcount": 1, "resultset": 2, "result": 2, "exact": 3}
            if rank[b] > rank[a]:
                gain += 1
                print(f"  ↑ {qid}: {a} → {b}")
            else:
                lose += 1
                print(f"  ↓ {qid}: {a} → {b}")
        print(f"  合计：RAG 带来提升 {gain} 题，造成回退 {lose} 题")

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "held_set": str(HELD_FILE.name),
        "probes": probes,
        "summaries": summaries,
        "runs": groups,
    }
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"\n  结果已保存: {OUT_FILE}")


if __name__ == "__main__":
    main()
