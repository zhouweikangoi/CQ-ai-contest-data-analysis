"""
微调数据生成：把项目沉淀的问答对整理成 SFT 数据集（默认输出到桌面）

数据来源与过滤规则（宁缺毋滥，凡"教坏模型"的一律剔除）：
1. 结构化 680 题提交 SQL —— 逐条执行，**只收录能跑通且非 0 行**的（自动剔除
   假 0 行、相对日期 0 行、报错题）；同问题去重
2. 金标准 45 题参考 SQL —— 只取 verdict ∈ {exact, result}，外加 rowcount 中
   排除 h07（参考口径把全院员工计为医生，属语义分歧，不作为训练目标）
3. 官方样例答案 4 条（大赛给出，含 SQL 的）
4. few-shot 库启用条目（入库前已过语义校验）
5. RAG 自积累问答（ChromaDB sql_few_shot；仅三个官方域，按问题去重）

敏感域黑名单：lmcc（培训账号表，含明文口令）等自定义域一律不收录。

表格问答数据（非结构化）：仅 table_query / domain_ops（小表），要求
答案非空、无 error、不以"无法确定/缺少"开头，且表格文本 ≤ 6000 字符。

产物（默认 %USERPROFILE%/Desktop/CQ微调数据/）：
  text2sql_chat.jsonl    messages 格式（OpenAI / DeepSeek 微调通用）
  text2sql_alpaca.jsonl  instruction/input/output（Llama-Factory 等）
  table_qa_chat.jsonl / table_qa_alpaca.jsonl
  README.md              来源、条数、过滤规则、使用说明

用法：
  python scripts/build_finetune_data.py                 # 输出到桌面
  python scripts/build_finetune_data.py --out D:\\data   # 指定目录
  python scripts/build_finetune_data.py --full-context   # 用生产同款完整上下文
                                                         # （含字段值域/字段参考，体积大）
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from config import Config  # noqa: E402
from core.db import get_table_schemas  # noqa: E402

ROOT = Path(__file__).parent.parent
SUBMIT_DIR = ROOT / "output" / "submission"
BENCH = ROOT / "backend" / "data" / "benchmark_results.json"
FEWSHOT_DB = ROOT / "backend" / "data" / "few_shot.db"
TABLE_QA_RESULTS = ROOT / "backend" / "data" / "table_qa_results.json"
SAMPLES_DIR = ROOT / "赛题1：智能数据分析系统" / "结构化数据"
DATA_DIR = ROOT / "赛题1：智能数据分析系统" / "非结构化数据"

OFFICIAL_DOMAINS = {"finance": "金融", "healthcare": "医疗", "telecom": "通信"}
SENSITIVE_DOMAINS = {"lmcc"}          # 含明文口令，绝不入训练集
TABLE_QA_TASKS = ("table_query", "domain_ops")
MAX_TABLE_CHARS = 6000
TEACHER_OUT_DIR = ROOT / "backend" / "data" / "teacher_output"

# 教师口径与提交口径**仍然分歧**的题：这些题的教师推理与其 SQL 绑定，放进 CoT 数据集
# 会与我们的目标 SQL 冲突，故排除。逐条裁决与证据见 docs/教师口径分歧裁决清单.md
#   #43/#78/#171：教师用 date('now')（静态快照下结果随日期漂移）→ 保持我们的锚点口径
#   #86：教师自行加了题面没要求的 c.status = 1 → 保持我们的无过滤口径
# 已被采纳的教师口径（#199 快照列、#217/#237 快照列）不再分歧 → 允许进 CoT 数据集
DIVERGENT_QIDS = {"43", "78", "86", "171"}


def _submission_sql_map() -> dict[tuple[str, str], str]:
    """(domain, qid) → 提交文件里的 SQL（CoT 数据集的目标 SQL 用我们自己的口径）"""
    m: dict[tuple[str, str], str] = {}
    for domain in OFFICIAL_DOMAINS:
        p = SUBMIT_DIR / f"{domain}.json"
        if not p.exists():
            continue
        for it in json.loads(p.read_text(encoding="utf-8")):
            sql = (it.get("sql") or "").strip()
            if sql:
                m[(domain, str(it.get("id")))] = sql
    return m


def collect_teacher_output() -> tuple[list[dict], dict]:
    """
    合并 teacher_output/{domain}_rewrite.jsonl + _newgen.jsonl。
    已在生成时通过 6 道闸门（validate_sql / execute / enum / columns /
    empty_result / date('now') trap），这里只做格式转换与去重。

    Returns: (samples, stats)
    samples: [{domain, question, sql, reasoning, source}, ...]
    """
    samples: list[dict] = []
    stats = {"rewrite": 0, "newgen": 0, "skip_no_reasoning": 0,
             "skip_duplicate": 0, "skip_divergent": 0}
    if not TEACHER_OUT_DIR.exists():
        return samples, stats
    seen: set[tuple[str, str]] = set()
    for path in sorted(TEACHER_OUT_DIR.glob("*.jsonl")):
        kind = "rewrite" if path.name.endswith("_rewrite.jsonl") else "newgen"
        for ln in path.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(ln)
            except Exception:
                continue
            domain = rec.get("domain", "")
            qid = str(rec.get("qid", ""))
            question = (rec.get("question") or "").strip()
            sql = (rec.get("sql") or "").strip()
            reasoning = (rec.get("reasoning") or "").strip()
            if not domain or not question or not sql:
                continue
            if domain not in OFFICIAL_DOMAINS:
                continue
            if qid in DIVERGENT_QIDS:
                stats["skip_divergent"] += 1     # 口径冲突，见裁决清单
                continue
            key = (domain, question)
            if key in seen:
                stats["skip_duplicate"] += 1
                continue
            seen.add(key)
            if not reasoning:
                stats["skip_no_reasoning"] += 1
            samples.append({
                "domain": domain, "qid": qid, "question": question, "sql": sql,
                "reasoning": reasoning,
                "source": f"teacher_{kind}",
            })
            stats[kind] += 1
    return samples, stats

TEXT2SQL_SYSTEM = """你是企业数据分析助手，负责把中文业务问题转成 SQLite 查询。
要求：
1. 只使用下方字段清单中真实存在的表名/列名，绝不编造；
2. 静态历史快照数据，禁止用 date('now') 过滤"最近/本月/今年"（必然 0 行），
   改为按时间列倒序取最新或按全量统计；
3. 统计类只返回分组列与聚合列，计数默认 COUNT(*)；
4. 求"每个X的最新一条"时用先聚合再关联（GROUP BY + JOIN），不要用相关子查询。

# 可用表结构
{schema}"""

JUDGE_UNSURE_RE = re.compile(r"^\s*(无法确定|缺少|抱歉|无法)")


def _schema_text(domain: str, question: str = "", full: bool = False) -> str:
    """精简表结构（表中文名 + 列中文名）；full=True 用生产同款完整上下文"""
    if full:
        from core.text2sql import build_table_context
        return build_table_context(domain, question)

    cn_meta_path = ROOT / "backend" / "data" / "schema_cn.json"
    cn_all = json.loads(cn_meta_path.read_text(encoding="utf-8")) if cn_meta_path.exists() else {}
    cn_meta = cn_all.get(domain, {})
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


def _rows_of(domain: str, sql: str):
    conn = sqlite3.connect(f"file:{Config.get_db_path(domain)}?mode=ro", uri=True)
    try:
        cur = conn.execute(sql)
        return cur.fetchall()
    finally:
        conn.close()


def collect_text2sql(full_context: bool) -> tuple[list[dict], dict]:
    """返回 (样本列表, 统计信息)。样本: {domain, question, sql, source}"""
    samples: list[dict] = []
    seen: set[tuple[str, str]] = set()
    stats = {"680_总": 0, "680_空结果剔除": 0, "680_报错剔除": 0, "680_收录": 0,
             "gold_收录": 0, "官方样例_收录": 0, "fewshot_收录": 0, "rag_收录": 0,
             "rag_跳过原因": "", "去重跳过": 0}

    def _add(domain: str, question: str, sql: str, source: str) -> bool:
        key = (domain, question.strip())
        if not question.strip() or not sql.strip() or key in seen:
            stats["去重跳过"] += 1
            return False
        seen.add(key)
        samples.append({"domain": domain, "question": question.strip(),
                        "sql": sql.strip(), "source": source})
        return True

    # 优先级顺序：官方样例 > 金标准参考 > few-shot > 680 提交 > RAG 索引兜底
    # （同一问题只保留第一个来源的 SQL；权威来源在前，避免被 680 版本占位）

    # 1) 官方样例答案（大赛给出，权威口径优先）
    for cn in OFFICIAL_DOMAINS.values():
        fp = SAMPLES_DIR / cn / "样例答案.json"
        if not fp.exists():
            continue
        domain = next(k for k, v in OFFICIAL_DOMAINS.items() if v == cn)
        for x in json.loads(fp.read_text(encoding="utf-8")):
            if (x.get("sql") or "").strip():
                if _add(domain, x.get("problem", ""), x["sql"], "official"):
                    stats["官方样例_收录"] += 1

    # 2) 金标准参考 SQL（exact/result + rowcount；排除 h07——参考把全院员工计为
    #    医生，属语义分歧，不作为训练目标）
    if BENCH.exists():
        for x in json.loads(BENCH.read_text(encoding="utf-8")):
            if x["id"] == "h07":
                continue
            if x.get("verdict") not in ("exact", "result", "rowcount"):
                continue
            if _add(x["domain"], x.get("question", ""), x.get("expected_sql", ""), "gold45"):
                stats["gold_收录"] += 1

    # 4) few-shot 库（启用条目，已过语义校验）
    if FEWSHOT_DB.exists():
        conn = sqlite3.connect(str(FEWSHOT_DB))
        for q, s, d in conn.execute(
                "SELECT question, sql, domain FROM few_shot WHERE enabled=1"):
            if d in OFFICIAL_DOMAINS and _add(d, q, s, "fewshot"):
                stats["fewshot_收录"] += 1
        conn.close()

    # 4) 680 提交 SQL（逐条执行，**非空结果**才要，自动剔除假 0 行、相对日期 0 行、
    #    报错题；与上游权威来源重复的问题已被占位）
    for domain in OFFICIAL_DOMAINS:
        path = SUBMIT_DIR / f"{domain}.json"
        if not path.exists():
            continue
        for item in json.loads(path.read_text(encoding="utf-8")):
            stats["680_总"] += 1
            sql = (item.get("sql") or "").strip()
            try:
                rows = _rows_of(domain, sql) if sql else []
            except Exception:
                stats["680_报错剔除"] += 1
                continue
            if not rows:
                stats["680_空结果剔除"] += 1
                continue
            if _add(domain, item.get("problem", ""), sql, "submit680"):
                stats["680_收录"] += 1

    # 5) RAG 索引兜底（仅官方域；放在最后，避免它把 680/权威来源"抢先占位"——
    #    索引里已包含 680 与金标准，若先跑会让来源标注全部变成 rag）
    try:
        from core import rag
        client = rag._get_client()
        coll = client.get_or_create_collection(rag.COLL_SQL_FEWSHOT)
        data = coll.get(include=["metadatas"])
        for m in data.get("metadatas") or []:
            d = (m or {}).get("domain", "")
            if d not in OFFICIAL_DOMAINS:
                continue
            if _add(d, m.get("question", ""), m.get("sql", ""), "rag"):
                stats["rag_收录"] += 1
    except Exception as e:  # RAG 不可用不影响其它来源
        stats["rag_跳过原因"] = str(e)[:80]

    return samples, stats


def collect_table_qa() -> tuple[list[dict], dict]:
    """非结构化小表问答：表格 + 问题 → 短答案"""
    samples, stats = [], {"总": 0, "无答案剔除": 0, "无法确定剔除": 0,
                          "表格过大剔除": 0, "读取失败剔除": 0, "收录": 0}
    if not TABLE_QA_RESULTS.exists():
        return samples, stats
    results = json.loads(TABLE_QA_RESULTS.read_text(encoding="utf-8"))
    for task in TABLE_QA_TASKS:
        for qid, item in (results.get(task) or {}).items():
            stats["总"] += 1
            answer = (item.get("answer") or "").strip()
            if item.get("error") or not answer:
                stats["无答案剔除"] += 1
                continue
            if JUDGE_UNSURE_RE.match(answer):
                stats["无法确定剔除"] += 1
                continue
            table_text = _load_table_text(task, qid)
            if not table_text:
                stats["读取失败剔除"] += 1
                continue
            if len(table_text) > MAX_TABLE_CHARS:
                stats["表格过大剔除"] += 1
                continue
            samples.append({"task": task, "qid": qid, "table": table_text.strip(),
                            "question": item.get("question", "").strip(), "answer": answer})
            stats["收录"] += 1
    return samples, stats


_table_cache: dict[str, dict] = {}


def _load_table_text(task: str, qid: str) -> str:
    """按 task 读取题目对应的表格文本（复用题库的加载逻辑）"""
    if task not in _table_cache:
        from core.table_qa import _load_data_file
        _table_cache[task] = _load_data_file(task)
    return _table_cache[task].get(qid, "")


def _chat_line(sample: dict, system: str, assistant: str, extra: dict) -> str:
    return json.dumps({
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": sample["question"]},
            {"role": "assistant", "content": assistant},
        ], **extra,
    }, ensure_ascii=False)


def _alpaca_line(sample: dict, system: str, assistant: str, extra: dict) -> str:
    return json.dumps({
        "instruction": sample["question"], "input": system,
        "output": assistant, **extra,
    }, ensure_ascii=False)


def _check_uniform_format(lines: list[str], fname: str) -> None:
    """护栏：同一文件内不能混 CoT 与裸 SQL——混了学生会学到不一致的输出协议"""
    if not lines:
        return
    tags = ["[THOUGHT]" in ln for ln in lines]
    if any(tags) and not all(tags):
        print(f"  ⚠️ 格式不统一：{fname} 含 CoT {sum(tags)} 条 / 裸 SQL "
              f"{len(tags) - sum(tags)} 条（SFT 大忌，请拆成两个文件）")


def write_datasets(out_dir: Path, t2s: list[dict], tqa: list[dict],
                   stats: dict, tqa_stats: dict, full_context: bool,
                   teacher_stats: dict | None = None,
                   teacher_samples: list[dict] | None = None) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    # ── Text2SQL 主数据集：**目标统一为裸 SQL**（与提交口径一致，格式不含 CoT）──
    chat_lines, alpaca_lines = [], []
    for s in t2s:
        system = TEXT2SQL_SYSTEM.format(schema=_schema_text(s["domain"], s["question"], full_context))
        extra = {"domain": s["domain"], "source": s["source"]}
        chat_lines.append(_chat_line(s, system, s["sql"], extra))
        alpaca_lines.append(_alpaca_line(s, system, s["sql"], extra))
    (out_dir / "text2sql_chat.jsonl").write_text("\n".join(chat_lines) + "\n", encoding="utf-8")
    (out_dir / "text2sql_alpaca.jsonl").write_text("\n".join(alpaca_lines) + "\n", encoding="utf-8")
    _check_uniform_format(chat_lines, "text2sql_chat.jsonl")

    # ── Text2SQL CoT 数据集（可选，独立文件）：教师思维链 + **我们的提交 SQL**
    #    目的：教"怎么想"，但目标口径仍是我们自己的（避免学生学到另一套口径）。
    #    口径存在真实分歧的题已在 collect_teacher_output 阶段排除。
    cot_files: list[str] = []
    teacher_samples = teacher_samples or []
    if teacher_samples:
        sub_map = _submission_sql_map()
        cot_chat, cot_alpaca, miss = [], [], 0
        for s in teacher_samples:
            our_sql = sub_map.get((s["domain"], s.get("qid", "")))
            if not our_sql:
                miss += 1
            sql = our_sql or s["sql"]
            system = TEXT2SQL_SYSTEM.format(
                schema=_schema_text(s["domain"], s["question"], full_context))
            assistant = f"[THOUGHT]\n{s['reasoning']}\n[/THOUGHT]\n[SQL]\n{sql}\n[/SQL]"
            extra = {"domain": s["domain"], "source": s["source"], "qid": s.get("qid", "")}
            cot_chat.append(_chat_line(s, system, assistant, extra))
            cot_alpaca.append(_alpaca_line(s, system, assistant, extra))
        doms = "_".join(sorted({s["domain"] for s in teacher_samples}))
        for lines, suffix in ((cot_chat, "chat"), (cot_alpaca, "alpaca")):
            fname = f"text2sql_cot_{doms}_{suffix}.jsonl"
            (out_dir / fname).write_text("\n".join(lines) + "\n", encoding="utf-8")
            cot_files.append(f"{fname}（{len(lines)} 条）")
            _check_uniform_format(lines, fname)
        if miss:
            print(f"  ℹ️ CoT 数据集中 {miss} 条未在提交文件里找到对应 SQL，已退回教师的 SQL")

    # ── 表格问答 ──
    qa_chat, qa_alpaca = [], []
    for s in tqa:
        system = ("你是表格问答助手。根据用户给出的表格回答问题，只输出答案本身"
                  "（不要解释过程）；确实无法从表中确定时输出「无法确定：缺少X」。")
        user = f"表格：\n{s['table']}\n\n问题：{s['question']}"
        qa_chat.append(json.dumps({
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
                {"role": "assistant", "content": s["answer"]},
            ],
            "task": s["task"],
        }, ensure_ascii=False))
        qa_alpaca.append(json.dumps({
            "instruction": s["question"], "input": s["table"],
            "output": s["answer"], "task": s["task"],
        }, ensure_ascii=False))
    (out_dir / "table_qa_chat.jsonl").write_text("\n".join(qa_chat) + "\n", encoding="utf-8")
    (out_dir / "table_qa_alpaca.jsonl").write_text("\n".join(qa_alpaca) + "\n", encoding="utf-8")

    # ── README ──
    from collections import Counter as _C
    by_domain = _C(s["domain"] for s in t2s)
    by_source = _C(s["source"] for s in t2s)
    readme = f"""# 微调数据集（由 scripts/build_finetune_data.py 生成）

生成时间：{__import__('time').strftime('%Y-%m-%d %H:%M')}
上下文模式：{'生产同款完整上下文（含字段值域/字段参考）' if full_context else '精简表结构（表名/列名 + 中文名）'}

## 文件

| 文件 | 条数 | 格式 | 用途 |
|---|---|---|---|
| `text2sql_chat.jsonl` | {len(t2s)} | messages(system/user/assistant) | OpenAI / DeepSeek 等微调 |
| `text2sql_alpaca.jsonl` | {len(t2s)} | instruction/input/output | Llama-Factory 等 |
| `table_qa_chat.jsonl` | {len(tqa)} | messages | 表格问答（非结构化） |
| `table_qa_alpaca.jsonl` | {len(tqa)} | instruction/input/output | 同上 |

## Text2SQL 数据来源分布

- 按域：{dict(by_domain)}
- 按来源：{dict(by_source)}
  - `submit680`：大赛 680 题提交 SQL，**逐条执行过、非 0 行才收录**（自动剔除假 0 行、
    相对日期 0 行、报错题）
  - `gold45`：金标准参考 SQL（仅 verdict = exact/result/rowcount；h07 因参考口径把
    全院员工计为医生（语义分歧）已排除）
  - `official`：大赛官方样例答案（4 条）
  - `fewshot`：few-shot 库启用条目（入库前已过语义校验）
  - `rag`：线上问答自积累（质量门禁：执行成功且非 0 行、未经语义修复）
  - `teacher_rewrite` / `teacher_newgen`：Claude Opus 5 教师重写/新生成（仅当
    --include-teacher-output；assistant 输出含 [THOUGHT]…[/SQL] CoT 结构）
- 过滤统计：{json.dumps(stats, ensure_ascii=False)}
{("- 教师样本统计：" + json.dumps(teacher_stats, ensure_ascii=False)) if teacher_stats else ""}

## 表格问答数据

- 任务范围：{list(TABLE_QA_TASKS)}（小表）；表格文本 ≤ {MAX_TABLE_CHARS} 字符
- 过滤：{json.dumps(tqa_stats, ensure_ascii=False)}

## 安全与合规

- 敏感域黑名单：{sorted(SENSITIVE_DOMAINS)}（培训账号表含明文口令，绝不收录）
- 数据为大赛赛题/项目沉淀数据，仅用于本作品模型微调
- 未收录任何 API Key / 账号口令 / 个人信息表

## 重新生成

```bash
python scripts/build_finetune_data.py                 # 输出到桌面
python scripts/build_finetune_data.py --out <目录>     # 指定输出目录
python scripts/build_finetune_data.py --full-context   # 用生产同款完整上下文
```

> 提示：`--full-context` 会把生产提示词里的字段值域/字段参考一起写入 system，
> 单条样本更大（KB 级），更贴近线上表现；默认精简表结构更省上下文。
"""
    (out_dir / "README.md").write_text(readme, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    default_out = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / "CQ微调数据"
    ap.add_argument("--out", type=str, default=str(default_out))
    ap.add_argument("--full-context", action="store_true")
    ap.add_argument("--include-teacher-output", action="store_true",
                    help="合并 backend/data/teacher_output/*.jsonl 的教师样本")
    args = ap.parse_args()

    print("收集 Text2SQL 数据（执行过滤中，请稍候）…")
    t2s, stats = collect_text2sql(args.full_context)
    print("收集表格问答数据…")
    tqa, tqa_stats = collect_table_qa()

    teacher_stats: dict = {}
    teacher_samples: list[dict] = []
    if args.include_teacher_output:
        print("收集教师模型样本（单独产出 CoT 数据集，不混进主数据集）…")
        teacher_samples, teacher_stats = collect_teacher_output()
        print(f"   教师样本：{teacher_stats}")

    out_dir = Path(args.out)
    write_datasets(out_dir, t2s, tqa, stats, tqa_stats, args.full_context,
                   teacher_stats=teacher_stats, teacher_samples=teacher_samples)

    print(f"\n✅ 输出目录: {out_dir}")
    print(f"   text2sql_chat.jsonl   {len(t2s)} 条（目标 = 裸 SQL，口径与提交一致）")
    if teacher_samples:
        print(f"   text2sql_cot_*.jsonl  {len(teacher_samples)} 条"
              f"（教师思维链 + 我们的 SQL，格式统一）")
    print(f"   table_qa_chat.jsonl   {len(tqa)} 条")
    print(f"   README.md / alpaca 版本已一并生成")
    print(f"   Text2SQL 过滤统计: {json.dumps(stats, ensure_ascii=False)}")
    if teacher_stats:
        print(f"   教师样本统计: {json.dumps(teacher_stats, ensure_ascii=False)}")


if __name__ == "__main__":
    main()
