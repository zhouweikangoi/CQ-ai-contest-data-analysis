"""
A/B 金标准评测：完整 Prompt vs 剥离领域硬编码(规则16/17/23)

目的：量化 "欠费→customer_status"、"风险等级→risk_level"、"写 %北京市%"
等数据相关规则对 45 题金标准的命中率贡献，据此决定去留。

用    法：python ab_benchmark.py           # 跑 A(完整) 与 B(剥离) 两变体
        python ab_benchmark.py --variant A # 只跑 A（断点续跑）
        python ab_benchmark.py --variant B # 只跑 B
输    出：backend/data/ab_benchmark_results.json + 终端对比表

注意：每次调用真实打 LLM（45题×2变体，含修复链），耗时约 10~20 分钟。
"""
import asyncio
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from config import Config  # noqa: E402

BENCH_FILE = Path(__file__).parent / "benchmark.json"
OUTPUT_FILE = Path(__file__).parent.parent / "backend" / "data" / "ab_benchmark_results.json"

# 需要剥离的领域硬编码规则号（与 B2 过拟合分析一致）
STRIP_RULES = (16, 17, 23)


def strip_prompt(prompt: str, rules: tuple = STRIP_RULES) -> str:
    """按"行首规则号"切分 SYSTEM_PROMPT，剔除第 16/17/23 条规则（其余原样保留，多行规则 24/25 不误删）"""
    # 规则每条以 "数字. " 开行；在数字前换行处切分，多行规则整体保留
    chunks = re.split(r"\n(?=\d+\.\s)", prompt)
    keep = [
        c for c in chunks
        if not re.match(rf"^\s*({'|'.join(str(r) for r in rules)})\.\s", c)
    ]
    return "\n".join(keep)


def normalize_sql(sql: str) -> str:
    sql = (sql or "").strip().rstrip(";").strip()
    sql = re.sub(r"\s+", " ", sql)
    return sql.lower()


def execute(db_path: str, sql: str) -> list | None:
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = conn.execute(sql).fetchall()
        conn.close()
        return rows
    except Exception:
        return None


def grade(q: dict, gen_sql: str, gen_error: str | None) -> dict:
    db = Config.get_db_path(q["domain"])
    if gen_error or not gen_sql:
        return {"verdict": "fail", "reason": gen_error or "空 SQL"}
    exp_rows = execute(db, q["expected_sql"])
    gen_rows = execute(db, gen_sql)
    if gen_rows is None:
        return {"verdict": "fail", "reason": "生成 SQL 不可执行"}
    if normalize_sql(gen_sql) == normalize_sql(q["expected_sql"]):
        return {"verdict": "exact", "reason": "SQL 完全匹配"}
    if gen_rows == exp_rows:
        return {"verdict": "result", "reason": "结果一致"}
    if len(gen_rows) == len(exp_rows):
        return {"verdict": "rowcount", "reason": "行数一致(列选择差异)"}
    return {
        "verdict": "fail",
        "reason": f"行数不同(生成{len(gen_rows)} vs 预期{len(exp_rows)})",
    }


async def gen_one(question: str, domain: str) -> dict:
    """与 run_benchmark 相同的生成+安全修复链"""
    from core.text2sql import generate_sql, fix_sql
    from core.safety import validate_sql

    result = await generate_sql(question, domain=domain)
    if result["error"] or not result["sql"]:
        return {"sql": "", "error": result.get("error") or "空 SQL"}
    sql = result["sql"]
    ok, err_msg = validate_sql(sql, domain=domain)
    attempts = 0
    while not ok and attempts < 2:
        attempts += 1
        fix = await fix_sql(question, sql, err_msg, domain=domain)
        if fix["error"] or not fix["sql"]:
            break
        sql = fix["sql"]
        ok, err_msg = validate_sql(sql, domain=domain)
    if not ok:
        return {"sql": sql, "error": f"SQL 安全校验未通过: {err_msg}"}
    return {"sql": sql, "error": None}


async def run_variant(questions: list[dict], variant: str) -> list[dict]:
    """生成 + 判定并返回逐题结果（SYSTEM_PROMPT 已由 main 按变体设置）"""

    results, fails = [], 0
    for i, q in enumerate(questions):
        try:
            data = await gen_one(q["question"], q["domain"])
            g = grade(q, data.get("sql", ""), data.get("error"))
        except Exception as e:  # noqa: BLE001
            data = {"sql": "", "error": ""}
            g = {"verdict": "fail", "reason": f"请求失败: {str(e)[:60]}"}
        if g["verdict"] == "fail":
            fails += 1
        results.append({
            "id": q["id"], "domain": q["domain"], "difficulty": q["difficulty"],
            "question": q["question"], "expected_sql": q["expected_sql"],
            "generated_sql": data.get("sql", ""),
            "verdict": g["verdict"], "reason": g["reason"],
        })
        mark = {"exact": "✅", "result": "✅", "rowcount": "🟡"}.get(g["verdict"], "❌")
        print(f"  [{i+1}/{len(questions)}] {variant} ({q['difficulty']}) {mark} {q['question'][:32]}")
        time.sleep(0.2)

    return results


def main():
    import argparse
    import core.text2sql as t2s

    parser = argparse.ArgumentParser()
    parser.add_argument("--variant", type=str, default="", choices=["", "A", "B"])
    args = parser.parse_args()

    questions = json.load(open(BENCH_FILE, encoding="utf-8"))
    out = {}
    if OUTPUT_FILE.exists():
        out = json.load(open(OUTPUT_FILE, encoding="utf-8"))

    variants = [args.variant] if args.variant else ["A", "B"]
    for variant in variants:
        print(f"\n{'='*66}\n变体 {variant}: " + ("完整 Prompt" if variant == "A" else "剥离 16/17/23"))
        print("=" * 66)
        t2s.SYSTEM_PROMPT = t2s.SYSTEM_PROMPT if variant == "A" else strip_prompt(t2s.SYSTEM_PROMPT)
        out[variant] = asyncio.run(run_variant(questions, variant))
        with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)

    # 汇总对比
    print("\n" + "=" * 66 + "\nA/B 对比结果\n" + "=" * 66)
    for variant in ["A", "B"]:
        res = out.get(variant, [])
        n = len(res)
        exact = sum(1 for r in res if r["verdict"] == "exact")
        result_ok = sum(1 for r in res if r["verdict"] in ("exact", "result"))
        rowcount = sum(1 for r in res if r["verdict"] == "rowcount")
        fav = {"A": "完整", "B": "剥离"}
        print(f"\n{variant}（{fav[variant]}）共 {n} 题:")
        print(f"  SQL 完全匹配: {exact}/{n} ({exact/n*100:.1f}%)")
        print(f"  结果一致:    {result_ok}/{n} ({result_ok/n*100:.1f}%)")
        print(f"  行数一致:    {rowcount}/{n} ({rowcount/n*100:.1f}%)")

    if "A" in out and "B" in out:
        a, b = out["A"], out["B"]
        pairs = {r["id"]: r for r in a}
        print("\n逐题差异（A 判对而 B 判错的，即靠领域规则拉回的题）:")
        diffs = 0
        for rb in b:
            ra = pairs.get(rb["id"])
            if not ra or (ra["verdict"] == rb["verdict"]):
                continue
            diffs += 1
            ok_a = ra["verdict"] in ("exact", "result")
            ok_b = rb["verdict"] in ("exact", "result")
            arrow = "A✅/B❌" if ok_a and not ok_b else ("A❌/B✅" if ok_b and not ok_a else f"A{ra['verdict']}/B{rb['verdict']}")
            print(f"  [{ra['id']}] ({ra['difficulty']}) {arrow} {ra['question'][:40]}")
        print(f"\n存在差异的题共 {diffs} 题（含 A/B 优劣逆转与级别变化），详见 {OUTPUT_FILE}")


if __name__ == "__main__":
    main()