"""
样例验证脚本：用系统回答赛题，验证 SQL 正确性

用法：
  python batch_test.py --sample         # 只跑样例答案（6题）
  python batch_test.py --all            # 跑全部 680 题
  python batch_test.py --domain 金融     # 只跑金融域
"""
import json
import re
import time
import argparse
import httpx
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))
from config import Config

API_URL = "http://127.0.0.1:8000/api/chat"
DATA_DIR = r"E:\吴组\题一数据\结构化数据"

DOMAIN_MAP = {
    "金融": {"dir": "金融", "key": "finance", "task": "merged_problems1_task.json"},
    "医疗": {"dir": "医疗", "key": "healthcare", "task": "merged_problems2_task.json"},
    "通信": {"dir": "通信", "key": "telecom", "task": "merged_problems3_task.json"},
}


SUBMIT_DIR_NAME = "题一_结构化"


def _submit_path(domain_cn: str) -> Path:
    """提交格式文件路径（与赛题 task 文件同构：id / problem / sql）"""
    submit_dir = Path(__file__).parent.parent / "output" / SUBMIT_DIR_NAME
    submit_dir.mkdir(parents=True, exist_ok=True)
    return submit_dir / f"{domain_cn}_result.json"


def _dump_submission(domain_cn: str, items: list) -> None:
    with open(_submit_path(domain_cn), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=1)


def load_sample_answers(domain_dir: str) -> dict:
    """加载样例答案 → {problem_text: expected_sql}（样例里 sql 为空的会被跳过）"""
    path = Path(domain_dir) / "样例答案.json"
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return {item["problem"]: item.get("sql", "") for item in data if item.get("sql")}


def load_task_questions(domain_dir: str, task_file: str) -> list:
    """加载考题"""
    path = Path(domain_dir) / task_file
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def ask_system(question: str, domain: str) -> dict:
    """调用系统 API 获取回答"""
    try:
        # 单题预算：API 侧最坏 = 快速执行 30s + 改写 LLM 调用 + 宽松执行 90s ≈ 140s，
        # 再加上 SQL 生成时间，客户端超时必须留足（否则慢题会被误判为请求失败）
        resp = httpx.post(API_URL, json={"question": question, "domain": domain}, timeout=240.0,
                          trust_env=False)  # 本地服务直连，避免被系统 HTTP_PROXY 劫持
        return resp.json()
    except Exception as e:
        return {"error": str(e), "sql": "", "columns": [], "rows": []}


def validate_sql_executable(sql: str, domain: str = "", timeout_seconds: float = 30.0) -> tuple[bool, str]:
    """验证 SQL 能否在对应域的数据库中执行

    注意：SQLite 没有 query_timeout，必须用 progress handler 中断，
    否则遇到笛卡尔积等超慢查询会永久挂住（实测踩过：整批卡死 20 分钟）。
    """
    if not sql.strip():
        return False, "空 SQL"
    import time as _time
    try:
        db_path = Config.get_db_path(domain)
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        deadline = _time.monotonic() + timeout_seconds
        conn.set_progress_handler(lambda: 1 if _time.monotonic() > deadline else 0, 100000)
        try:
            cursor = conn.execute(sql)
            row_count = len(cursor.fetchall())
            return True, f"执行成功，返回 {row_count} 行"
        finally:
            conn.close()
    except Exception as e:
        msg = str(e)
        if "interrupted" in msg.lower():
            return False, f"执行超时（>{timeout_seconds:.0f}s，多为相关子查询/全表扫描，SQL 可能正确但偏慢）"
        return False, msg


def normalize_sql(sql: str) -> str:
    """标准化 SQL 用于比较（去空格、去分号、统一大小写关键字）"""
    sql = sql.strip().rstrip(";").strip()
    # 简单标准化：去多余空格
    import re
    sql = re.sub(r"\s+", " ", sql)
    return sql.lower()


def run_test(domains_to_test: list[str], mode: str, limit: int = 0, resume: bool = False):
    """运行测试"""
    total = 0
    passed_exec = 0  # SQL 可执行
    failed_exec = 0  # SQL 不可执行
    empty_result = 0  # 可执行但 0 行（可能是错误口径，需人工抽查）
    sample_match = 0
    sample_total = 0
    errors = []
    results_output = []
    submissions = {}  # 域 → 提交格式 [{id, problem, sql}]

    for domain_cn in domains_to_test:
        info = DOMAIN_MAP[domain_cn]
        domain_dir = Path(DATA_DIR) / info["dir"]
        domain_key = info["key"]

        # 加载数据
        sample_answers = load_sample_answers(str(domain_dir))
        questions = load_task_questions(str(domain_dir), info["task"])

        if mode == "sample":
            # 只跑有样例答案的题
            questions = [q for q in questions if q["problem"] in sample_answers]
        if limit:
            questions = questions[:limit]

        print(f"\n{'='*60}")
        print(f"📊 {domain_cn} ({domain_key}) — {len(questions)} 题")
        print(f"{'='*60}")

        submissions[domain_cn] = []
        # 断点续跑：复用提交文件里已有 SQL 的题目（长跑中断后不必从头再来）
        done_ids = set()
        if resume and _submit_path(domain_cn).exists():
            try:
                for it in json.loads(_submit_path(domain_cn).read_text(encoding="utf-8")):
                    if (it.get("sql") or "").strip():
                        submissions[domain_cn].append(it)
                        done_ids.add(it["id"])
            except Exception:
                done_ids = set()
            if done_ids:
                print(f"  ⏩ 断点续跑：已完成 {len(done_ids)} 题，跳过")
        for i, q in enumerate(questions):
            if q["id"] in done_ids:
                continue
            total += 1
            problem = q["problem"]
            # 去掉"请输出对应SQL语句"后缀，让问题更自然
            clean_problem = problem.replace("，请输出对应SQL语句", "").replace("请输出对应SQL语句", "")

            print(f"  [{i+1}/{len(questions)}] {clean_problem[:50]}...", end="", flush=True)

            # 调用系统
            resp = ask_system(clean_problem, domain_key)
            gen_sql = resp.get("sql", "")
            gen_error = resp.get("error")

            if gen_error:
                print(f" ❌ API错误: {gen_error[:50]}")
                errors.append({"id": q["id"], "domain": domain_cn, "problem": problem, "error": gen_error})
                failed_exec += 1
                results_output.append({"id": q["id"], "problem": problem, "sql": "", "error": gen_error})
                submissions[domain_cn].append({"id": q["id"], "problem": problem, "sql": ""})
                continue

            # 验证 SQL 可执行性
            ok, msg = validate_sql_executable(gen_sql, domain_key)

            # 与样例答案比较
            expected_sql = sample_answers.get(problem, "")
            sample_result = ""
            if expected_sql:
                sample_total += 1
                norm_gen = normalize_sql(gen_sql)
                norm_exp = normalize_sql(expected_sql)
                if norm_gen == norm_exp:
                    sample_match += 1
                    sample_result = " ✅完全匹配"
                else:
                    # 检查是否能返回相同结果（同样装超时：慢 SQL 不能把整批挂住）
                    try:
                        db_path = Config.get_db_path(domain_key)
                        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                        _deadline = time.monotonic() + 30.0
                        conn.set_progress_handler(
                            lambda: 1 if time.monotonic() > _deadline else 0, 100000)
                        try:
                            gen_rows = conn.execute(gen_sql).fetchall()
                            exp_rows = conn.execute(expected_sql).fetchall()
                        finally:
                            conn.close()
                        if gen_rows == exp_rows:
                            sample_match += 1
                            sample_result = " ✅结果一致"
                        else:
                            sample_result = f" ⚠️结果不同(生成{len(gen_rows)}行 vs 预期{len(exp_rows)}行)"
                    except:
                        sample_result = " ⚠️SQL不同"

            if ok:
                passed_exec += 1
                # 注意：不能用 "0 行" in msg——"返回 10 行" 也含该子串
                m = re.search(r"返回 (\d+) 行", msg)
                if m and int(m.group(1)) == 0:
                    empty_result += 1
                print(f" ✅ 可执行{sample_result}")
            else:
                failed_exec += 1
                print(f" ❌ {msg[:60]}{sample_result}")
                errors.append({"id": q["id"], "domain": domain_cn, "problem": problem,
                              "generated_sql": gen_sql, "error": msg})

            results_output.append({
                "id": q["id"],
                "problem": problem,
                "sql": gen_sql,
                "executable": ok,
                "exec_error": msg if not ok else None,
                "sample_match": "match" in sample_result.lower() if sample_result else None,
            })
            submissions[domain_cn].append({"id": q["id"], "problem": problem, "sql": gen_sql})

            # 增量落盘：长跑中途中断不丢结果
            if (i + 1) % 10 == 0:
                _dump_submission(domain_cn, submissions[domain_cn])

            # 限流：避免 API 过载
            time.sleep(0.3)

    # 保存提交格式（与赛题 task 文件同构：id / problem / sql）
    for domain_cn, items in submissions.items():
        _dump_submission(domain_cn, items)
        print(f"  📤 提交文件: {_submit_path(domain_cn)}（{len(items)} 题）")

    # 输出总结
    print(f"\n{'='*60}")
    print(f"📋 测试总结")
    print(f"{'='*60}")
    print(f"  总题数: {total}")
    if total:
        print(f"  SQL 可执行: {passed_exec}/{total} ({passed_exec/total*100:.1f}%)")
        print(f"  其中 0 行结果（需人工抽查口径）: {empty_result}")
    print(f"  SQL 不可执行: {failed_exec}/{total}")
    if sample_total > 0:
        print(f"  样例答案匹配: {sample_match}/{sample_total} ({sample_match/sample_total*100:.1f}%)")

    # 保存结果
    output_path = Path(__file__).parent.parent / "backend" / "data" / "test_results.json"
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump({
            "summary": {
                "total": total,
                "passed_exec": passed_exec,
                "failed_exec": failed_exec,
                "sample_match": sample_match,
                "sample_total": sample_total,
            },
            "results": results_output,
            "errors": errors,
        }, f, ensure_ascii=False, indent=2)
    print(f"  结果已保存: {output_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="赛题样例验证")
    parser.add_argument("--sample", action="store_true", help="只跑有样例答案的题")
    parser.add_argument("--all", action="store_true", help="跑全部题")
    parser.add_argument("--domain", type=str, help="指定域（金融/医疗/通信）")
    parser.add_argument("--limit", type=int, default=0, help="限制每个域的题数")
    parser.add_argument("--resume", action="store_true", help="跳过提交文件里已有 SQL 的题目（断点续跑）")
    args = parser.parse_args()

    if args.domain:
        domains = [args.domain]
    else:
        domains = ["金融", "医疗", "通信"]

    mode = "sample" if args.sample else "all"
    run_test(domains, mode, args.limit, args.resume)
