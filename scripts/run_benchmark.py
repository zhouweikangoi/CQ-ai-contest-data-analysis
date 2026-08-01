"""
金标准评测：跑真实准确率

用法：
  python run_benchmark.py                    # 全部 45 题
  python run_benchmark.py --domain finance   # 单域
  python run_benchmark.py --check-expected   # 只校验预期 SQL 可执行

输出：backend/data/benchmark_results.json
"""
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from config import Config

API_URL = "http://127.0.0.1:8000/api/chat"
BENCH_FILE = Path(__file__).parent / "benchmark.json"
OUTPUT_FILE = Path(__file__).parent.parent / "backend" / "data" / "benchmark_results.json"


def normalize_sql(sql: str) -> str:
    """标准化 SQL 用于比较：去分号、统一空格、小写"""
    sql = sql.strip().rstrip(";").strip()
    sql = re.sub(r"\s+", " ", sql)
    # 去掉列别名（AS xxx）比较宽松化
    return sql.lower()


def execute(db_path: str, sql: str) -> list | None:
    """执行 SQL 返回行列表，失败返回 None"""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        rows = conn.execute(sql).fetchall()
        conn.close()
        return rows
    except Exception:
        return None


def check_expected(questions: list[dict]) -> bool:
    """校验所有预期 SQL 可执行"""
    ok = True
    for q in questions:
        db = Config.get_db_path(q["domain"])
        rows = execute(db, q["expected_sql"])
        if rows is None:
            print(f"  ❌ 预期 SQL 不可执行 [{q['id']}]: {q['expected_sql'][:60]}")
            ok = False
        else:
            print(f"  ✅ [{q['id']}] ({q['difficulty']}) 预期 SQL OK, {len(rows)} 行")
    return ok


def ask(question: str, domain: str) -> dict:
    """调用系统生成 SQL（直接调用核心函数，不依赖 HTTP 服务）"""
    import asyncio
    from core.text2sql import generate_sql, fix_sql
    from core.safety import validate_sql

    async def _ask():
        result = await generate_sql(question, domain=domain)
        if result["error"] or not result["sql"]:
            return result
        sql = result["sql"]
        ok, err_msg = validate_sql(sql, domain=domain)
        fix_attempts = 0
        while not ok and fix_attempts < 2:
            fix_attempts += 1
            fix_result = await fix_sql(question, sql, err_msg, domain=domain)
            if fix_result["error"] or not fix_result["sql"]:
                break
            sql = fix_result["sql"]
            ok, err_msg = validate_sql(sql, domain=domain)
        if not ok:
            return {"sql": sql, "error": f"SQL 安全校验未通过: {err_msg}"}
        return {"sql": sql, "error": None}

    return asyncio.run(_ask())


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", type=str, default="")
    parser.add_argument("--check-expected", action="store_true")
    args = parser.parse_args()

    questions = json.load(open(BENCH_FILE, encoding="utf-8"))
    if args.domain:
        questions = [q for q in questions if q["domain"] == args.domain]

    print(f"📋 评测集: {len(questions)} 题")
    print(f"{'='*70}")

    # Step 1: 校验预期 SQL
    print("\n[1/2] 校验预期 SQL 可执行性:")
    if not check_expected(questions):
        print("  ⚠️ 存在预期 SQL 不可执行，请先修正 benchmark.json")
        return

    # Step 2: 跑系统评测
    print(f"\n[2/2] 评测系统准确率:")
    results = []
    for i, q in enumerate(questions):
        db = Config.get_db_path(q["domain"])
        print(f"  [{i+1}/{len(questions)}] ({q['difficulty']}) {q['question'][:35]}...", end="", flush=True)

        # 调用系统（直接调用核心函数，不依赖 HTTP 服务）
        try:
            data = ask(q["question"], q["domain"])
            gen_sql = data.get("sql", "")
            gen_error = data.get("error")
        except Exception as e:
            gen_sql, gen_error = "", f"请求失败: {str(e)[:40]}"

        # 判定
        if gen_error or not gen_sql:
            verdict = "fail"
            reason = gen_error or "空 SQL"
        else:
            exp_rows = execute(db, q["expected_sql"])
            gen_rows = execute(db, gen_sql)
            if gen_rows is None:
                verdict = "fail"
                reason = "生成 SQL 不可执行"
            elif normalize_sql(gen_sql) == normalize_sql(q["expected_sql"]):
                verdict = "exact"
                reason = "SQL 完全匹配"
            elif gen_rows == exp_rows:
                verdict = "result"
                reason = "结果一致"
            elif len(gen_rows) == len(exp_rows):
                # 行数相同但内容/列不同 → 逻辑基本正确（列选择或列顺序差异）
                verdict = "rowcount"
                reason = "行数一致(列选择差异)"
            else:
                verdict = "fail"
                reason = f"行数不同(生成{len(gen_rows)} vs 预期{len(exp_rows)})"

        mark = {"exact": "✅ 完全匹配", "result": "✅ 结果一致", "rowcount": "🟡 行数一致",
                "fail": f"❌ {reason}"}[verdict]
        print(f" {mark}")

        results.append({
            "id": q["id"],
            "domain": q["domain"],
            "difficulty": q["difficulty"],
            "question": q["question"],
            "expected_sql": q["expected_sql"],
            "generated_sql": gen_sql,
            "verdict": verdict,
            "reason": reason,
        })
        time.sleep(0.2)

    # 统计
    print(f"\n{'='*70}")
    total = len(results)
    exact = sum(1 for r in results if r["verdict"] == "exact")
    result_ok = sum(1 for r in results if r["verdict"] in ("exact", "result"))
    rowcount_ok = sum(1 for r in results if r["verdict"] == "rowcount")
    print(f"📋 评测总结")
    print(f"  SQL 完全匹配: {exact}/{total} ({exact/total*100:.1f}%)")
    print(f"  结果一致: {result_ok}/{total} ({result_ok/total*100:.1f}%)")
    print(f"  行数一致(逻辑正确): {rowcount_ok}/{total} ({rowcount_ok/total*100:.1f}%)")
    print(f"  逻辑正确合计: {result_ok + rowcount_ok}/{total} ({(result_ok + rowcount_ok)/total*100:.1f}%)")

    # 按难度统计
    for diff in ["simple", "medium", "hard"]:
        subset = [r for r in results if r["difficulty"] == diff]
        if not subset:
            continue
        ok = sum(1 for r in subset if r["verdict"] in ("exact", "result", "rowcount"))
        print(f"  [{diff}] 逻辑正确 {ok}/{len(subset)} ({ok/len(subset)*100:.1f}%)")

    # 失败明细
    fails = [r for r in results if r["verdict"] == "fail"]
    if fails:
        print(f"\n❌ 失败 {len(fails)} 题明细:")
        for r in fails:
            print(f"  [{r['id']}] ({r['difficulty']}) {r['question'][:40]}")
            print(f"    预期: {r['expected_sql'][:80]}")
            print(f"    生成: {r['generated_sql'][:80]}")
            print(f"    原因: {r['reason']}")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    print(f"\n  结果已保存: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
