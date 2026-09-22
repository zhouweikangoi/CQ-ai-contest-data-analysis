"""
教师模型样本生成（Claude Opus 5 / Anthropic API）

两个子任务：
  --task rewrite680    重写现有 680 题，输出 [THOUGHT]…[/SQL] CoT 答案
  --task newgen        在 schema 上生成全新题目（默认每域 300 题）

质量门（任一不过即 reject；记录到 stats）：
  - 响应含 [THOUGHT]…[/THOUGHT][SQL]…[/SQL] 结构
  - core.safety.validate_sql（3 道安全闸）
  - execute_query 非空（is_empty_result=False）
  - core.sql_columns.check_enum_values / check_columns 通过
  - 不含 date('now') 在真实日期列上

输出：
  backend/data/teacher_output/{domain}_rewrite.jsonl
  backend/data/teacher_output/{domain}_newgen.jsonl

幂等：已写出的 JSONL 行不重复生成；追加模式。

用法：
  python scripts/generate_with_teacher.py --task rewrite680 --dry-run --limit 5
  python scripts/generate_with_teacher.py --task rewrite680 --domain finance
  python scripts/generate_with_teacher.py --task newgen --domain finance --n 300
"""
import argparse
import asyncio
import json
import logging
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from config import Config  # noqa: E402
from core.db import get_table_schemas  # noqa: E402

logger = logging.getLogger(__name__)

OUT_DIR = ROOT / "backend" / "data" / "teacher_output"
SUBMIT_DIR = ROOT / "output" / "submission"
SCHEMA_CN_PATH = ROOT / "backend" / "data" / "schema_cn.json"

OFFICIAL_DOMAINS = ("finance", "healthcare", "telecom")
DOMAIN_CN = {"finance": "金融", "healthcare": "医疗", "telecom": "通信"}

THOUGHT_RE = re.compile(r"\[THOUGHT\]\s*(.*?)\s*\[/THOUGHT\]", re.DOTALL | re.IGNORECASE)
SQL_RE = re.compile(r"\[SQL\]\s*(.*?)\s*\[/SQL\]", re.DOTALL | re.IGNORECASE)

# ── Schema 上下文（复用 build_finetune_data._schema_text 风格） ─────────────

def _schema_text(domain: str, question: str = "", full: bool = True) -> str:
    """精简/完整表结构；full=True 用 core.text2sql.build_table_context"""
    if full:
        try:
            from core.text2sql import build_table_context
            return build_table_context(domain, question)
        except Exception:
            pass
    cn_meta = {}
    if SCHEMA_CN_PATH.exists():
        cn_meta = json.loads(SCHEMA_CN_PATH.read_text(encoding="utf-8")).get(domain, {})
    lines = []
    for s in get_table_schemas(domain):
        t = s["table_name"]
        meta = cn_meta.get(t, {})
        head = f"## {t}" + (f"（{meta['table_cn']}）" if meta.get("table_cn") else "")
        cols = []
        for c in s["columns"]:
            cn = (meta.get("columns", {}).get(c["name"], {}) or {}).get("cn", "")
            cols.append(f"{c['name']}({cn})" if cn else c["name"])
        lines.append(head + "\n  " + ", ".join(cols))
    return "\n".join(lines)


# ── 执行与闸门 ─────────────────────────────────────────────────────────────

def _execute(domain: str, sql: str, timeout: float = 10.0):
    """只读模式执行 SQL；返回 (rows, columns) 或抛异常"""
    db_path = Config.get_db_path(domain)
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=timeout)
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = cur.fetchall()
        return rows, cols
    finally:
        conn.close()


def _is_empty_result(rows) -> bool:
    """复用 api/ask.py 的空结果判定：行数为 0 或单行全 None"""
    if not rows:
        return True
    if len(rows) == 1 and all(v is None for v in rows[0]):
        return True
    return False


def _has_date_now_trap(sql: str, domain: str) -> bool:
    """
    检测 date('now') + 真实日期列的组合（snapshot 数据陷阱，
    训练出 0 行 SQL）
    """
    if "date('now')" not in sql:
        return False
    try:
        from core.text2sql import _load_table_ranges
        for schema in get_table_schemas(domain):
            hints = _load_table_ranges(domain, schema["table_name"], schema["columns"])
            for col_name, hint in (hints or {}).items():
                # 日期列 hint 形如 "日期范围: 2023-01-01 ~ 2024-12-31"
                if "日期" in str(hint) or "date" in str(hint).lower():
                    if col_name.lower() in sql.lower():
                        return True
    except Exception:
        return False
    return False


def _gate(sql: str, domain: str) -> tuple[bool, str]:
    """5 道闸门：(passed, reason_if_fail)"""
    try:
        from core.safety import validate_sql
        ok, err = validate_sql(sql, domain=domain)
        if not ok:
            return False, f"safety:{err[:120]}"
    except Exception as e:
        return False, f"safety_unavailable:{e!s:.120s}"

    try:
        rows, _ = _execute(domain, sql)
    except Exception as e:
        return False, f"execute:{e!s:.120s}"

    if _is_empty_result(rows):
        return False, "empty_result"

    try:
        from core.sql_columns import check_enum_values, check_columns
        ok_enum, enum_msg = check_enum_values(sql, domain)
        if not ok_enum:
            return False, f"enum:{enum_msg[:120]}"
        ok_col, col_msg = check_columns(sql, domain)
        if not ok_col:
            return False, f"columns:{col_msg[:120]}"
    except Exception as e:
        return False, f"columns_check_unavailable:{e!s:.120s}"

    if _has_date_now_trap(sql, domain):
        return False, "date_now_trap"

    return True, ""


def parse_thought_sql(text: str) -> tuple[str, str] | None:
    """解析 [THOUGHT]…[/SQL]；缺失任一即 None"""
    t = THOUGHT_RE.search(text)
    s = SQL_RE.search(text)
    if not t or not s:
        return None
    thought = t.group(1).strip()
    sql = s.group(1).strip()
    if not thought or not sql:
        return None
    return thought, sql


# ── 教师 Prompt 模板 ──────────────────────────────────────────────────────

SYSTEM_PROMPT = """你是一位资深中文数据分析架构师。任务：把中文业务问题转成 SQLite 查询，并给出推理步骤。

约束：
1. 只使用 schema 中真实存在的表名/列名，绝不编造
2. 静态历史快照数据；禁止 date('now') / datetime('now') 过滤"最近/本月/今年"
3. 求"每个X的最新一条"用 GROUP BY + JOIN，不要相关子查询
4. 严格按 [THOUGHT]…[/THOUGHT][SQL]…[/SQL] 格式输出；除这两个标签外不要输出其他内容
"""


REWRITE_USER_TEMPLATE = """[Schema]
{schema}

[Question]
{question}

请按以下格式输出：

[THOUGHT]
1. 涉及的表与字段（说明理由）
2. WHERE / GROUP BY / JOIN 的关键决策
3. 数据快照陷阱（date('now') / 字段取值口语化 / 字段不存在等）的回避策略
[/THOUGHT]
[SQL]
SELECT ...
[/SQL]
"""


NEWGEN_USER_TEMPLATE = """[Schema]
{schema}

请基于以上 schema 一次性输出 {n} 道多样化业务问题，覆盖：
- 简单过滤（LIKE / 区间 / IN）
- 聚合（COUNT/SUM/AVG + GROUP BY）
- 排序（前 N / 最大最小）
- 联表（主外键 JOIN）
- 时间窗口（GROUP BY 月/季度）

严格按以下 JSON 数组格式输出（数组外不要任何文字）：
[
  {{"question": "...", "reasoning": "...", "sql": "SELECT ..."}},
  ...
]
- reasoning：1-3 句话的 THOUGHT 说明
- sql：单条 SQLite SELECT，可执行且必须返回非空结果
"""


# ── 子任务 1: rewrite680 ───────────────────────────────────────────────────

async def rewrite680(domain: str, *, limit: int | None = None, dry_run: bool = False) -> dict:
    """
    重写现有 680 题；保留原始 SQL 兜底
    Returns: 统计 dict
    """
    from core.llm_anthropic import call_anthropic_batch

    sub_path = SUBMIT_DIR / f"{domain}.json"
    if not sub_path.exists():
        return {"error": f"missing {sub_path}"}
    items = json.loads(sub_path.read_text(encoding="utf-8"))
    if limit:
        items = items[:limit]

    out_path = OUT_DIR / f"{domain}_rewrite.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 幂等：跳过已写出
    seen_qids: set[str] = set()
    if out_path.exists():
        for ln in out_path.read_text(encoding="utf-8").splitlines():
            try:
                seen_qids.add(json.loads(ln).get("qid", ""))
            except Exception:
                pass

    schema_text = _schema_text(domain, full=True)
    stats = {"total": len(items), "kept_new": 0, "kept_original": 0,
             "parse_fail": 0, "gate_fail": 0, "skipped": 0, "error": 0,
             "cost_est_input": 0, "cost_est_output": 0}

    pending: list[dict] = []
    for idx, item in enumerate(items):
        qid = str(item.get("id", idx))
        if qid in seen_qids:
            stats["skipped"] += 1
            continue
        question = (item.get("problem") or "").strip()
        original_sql = (item.get("sql") or "").strip()
        if not question or not original_sql:
            stats["skipped"] += 1
            continue
        pending.append({
            "domain": domain,
            "qid": qid,
            "question": question,
            "original_sql": original_sql,
        })

    if dry_run or not pending:
        if dry_run:
            print(f"[dry-run] {domain} 计划生成 {len(pending)} 条；样例 prompt:")
            if pending:
                print("---")
                print(REWRITE_USER_TEMPLATE.format(schema=schema_text[:600] + "...",
                                                  question=pending[0]["question"]))
        return stats

    # 批量调用
    batch_items = [{
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": REWRITE_USER_TEMPLATE.format(
                schema=schema_text, question=p["question"])},
        ],
        "meta": p,
    } for p in pending]

    t0 = time.time()
    results = await call_anthropic_batch(batch_items, max_tokens=2048, temperature=0.2)
    elapsed = time.time() - t0

    new_lines: list[str] = []
    for p, r in zip(pending, results):
        if not r["ok"]:
            stats["error"] += 1
            continue
        parsed = parse_thought_sql(r["text"])
        if not parsed:
            stats["parse_fail"] += 1
            continue
        thought, new_sql = parsed
        ok, reason = _gate(new_sql, p["domain"])
        if not ok:
            stats["gate_fail"] += 1
            continue
        # 行数对比：采纳新 SQL 或保留原 SQL
        try:
            old_rows, _ = _execute(p["domain"], p["original_sql"])
        except Exception:
            old_rows = []
        try:
            new_rows, _ = _execute(p["domain"], new_sql)
        except Exception:
            new_rows = []
        old_count, new_count = len(old_rows), len(new_rows)
        adopt_new = (new_count == old_count) or (old_count == 0 and new_count > 0)
        if adopt_new:
            final_sql, kept = new_sql, "new"
            row_count = new_count
            stats["kept_new"] += 1
        else:
            final_sql, kept = p["original_sql"], "original"
            row_count = old_count
            stats["kept_original"] += 1

        new_lines.append(json.dumps({
            "domain": p["domain"], "qid": p["qid"], "question": p["question"],
            "reasoning": thought, "sql": final_sql, "kept": kept,
            "row_count": row_count, "source": "teacher_rewrite",
        }, ensure_ascii=False))

    if new_lines:
        with out_path.open("a", encoding="utf-8") as f:
            f.write("\n".join(new_lines) + "\n")

    print(f"[{domain}] {len(pending)} calls in {elapsed:.1f}s → "
          f"new={stats['kept_new']} original={stats['kept_original']} "
          f"gate_fail={stats['gate_fail']} parse_fail={stats['parse_fail']} error={stats['error']}")
    return stats


# ── 子任务 2: newgen ──────────────────────────────────────────────────────

async def newgen(domain: str, n: int, *, dry_run: bool = False, max_batches: int = 3) -> dict:
    """生成新题；接受数达到 n 即停"""
    from core.llm_anthropic import call_anthropic

    out_path = OUT_DIR / f"{domain}_newgen.jsonl"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    accepted = 0
    existing_questions: set[str] = set()
    if out_path.exists():
        for ln in out_path.read_text(encoding="utf-8").splitlines():
            try:
                existing_questions.add(json.loads(ln).get("question", ""))
            except Exception:
                pass

    stats = {"target": n, "accepted": 0, "parse_fail": 0,
             "gate_fail": 0, "duplicate": 0, "batches": 0}
    schema_text = _schema_text(domain, full=True)

    if dry_run:
        print(f"[dry-run] {domain} 计划生成 {n} 条；样例 prompt:")
        print(NEWGEN_USER_TEMPLATE.format(schema=schema_text[:600] + "...", n=min(n, 5)))
        return stats

    for batch_idx in range(max_batches):
        if accepted >= n:
            break
        remaining = n - accepted
        # 一次多生成 1.5x，预留 reject 余地
        ask_n = max(5, int(remaining * 1.5))
        prompt = NEWGEN_USER_TEMPLATE.format(schema=schema_text, n=ask_n)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
        ]
        try:
            text = await call_anthropic(messages, max_tokens=4096, temperature=0.7)
        except Exception as e:
            print(f"[{domain}] batch {batch_idx} 调用失败: {e}")
            break

        m = re.search(r"\[.*\]", text, re.DOTALL)
        if not m:
            stats["parse_fail"] += 1
            break
        try:
            items = json.loads(m.group(0))
        except Exception:
            stats["parse_fail"] += 1
            break
        if not isinstance(items, list):
            stats["parse_fail"] += 1
            break

        new_lines: list[str] = []
        for item in items:
            if accepted >= n:
                break
            q = (item.get("question") or "").strip()
            r = (item.get("reasoning") or "").strip()
            sql = (item.get("sql") or "").strip()
            if not q or not r or not sql:
                stats["parse_fail"] += 1
                continue
            if q in existing_questions:
                stats["duplicate"] += 1
                continue
            ok, reason = _gate(sql, domain)
            if not ok:
                stats["gate_fail"] += 1
                continue
            try:
                rows, _ = _execute(domain, sql)
                row_count = len(rows)
            except Exception:
                row_count = 0
            new_lines.append(json.dumps({
                "domain": domain, "qid": f"newgen_{int(time.time()*1000)}_{accepted}",
                "question": q, "reasoning": r, "sql": sql,
                "kept": "new", "row_count": row_count, "source": "teacher_newgen",
            }, ensure_ascii=False))
            existing_questions.add(q)
            accepted += 1
            stats["accepted"] += 1
        stats["batches"] += 1

        if new_lines:
            with out_path.open("a", encoding="utf-8") as f:
                f.write("\n".join(new_lines) + "\n")
        print(f"[{domain}] batch {batch_idx} accepted={accepted}/{n}")

    return stats


# ── 入口 ──────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", choices=["rewrite680", "newgen"], required=True)
    ap.add_argument("--domain", choices=OFFICIAL_DOMAINS,
                    help="newgen 必填；rewrite680 可省略=全部")
    ap.add_argument("--n", type=int, default=300, help="newgen 每域目标数")
    ap.add_argument("--limit", type=int, help="rewrite680 限制条数（测试用）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.task == "rewrite680":
        domains = [args.domain] if args.domain else list(OFFICIAL_DOMAINS)
        for d in domains:
            asyncio.run(rewrite680(d, limit=args.limit, dry_run=args.dry_run))
    elif args.task == "newgen":
        if not args.domain:
            ap.error("--task newgen 必须指定 --domain")
        asyncio.run(newgen(args.domain, args.n, dry_run=args.dry_run))


if __name__ == "__main__":
    main()