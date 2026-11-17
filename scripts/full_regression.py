# -*- coding: utf-8 -*-
"""全量回归：启动 → 提问 → 导入 → 直连 → 额外能力

对照 docs/答辩口播稿.md 里承诺的能力逐条打真实接口，不做 mock。
任一项失败不会中断，最后统一汇总，便于一次看到所有问题。

    python scripts/full_regression.py
"""
from __future__ import annotations

import io
import json
import sys
import time
import uuid

import httpx

BASE = "http://127.0.0.1:8000"
TIMEOUT = 240.0

RESULTS: list[tuple[str, bool, str, float]] = []


def run(name: str, fn):
    t0 = time.time()
    try:
        detail = fn() or ""
        ok = True
    except AssertionError as e:
        detail, ok = f"断言失败: {e}", False
    except Exception as e:
        detail, ok = f"{type(e).__name__}: {str(e)[:200]}", False
    dt = time.time() - t0
    RESULTS.append((name, ok, str(detail)[:110], dt))
    flag = "PASS" if ok else "FAIL"
    print(f"[{flag}] {name:<26} {dt:6.1f}s  {str(detail)[:110]}", flush=True)
    return ok, detail


def post(path: str, payload: dict, timeout: float = TIMEOUT):
    r = httpx.post(BASE + path, json=payload, timeout=timeout)
    r.raise_for_status()
    return r.json()


def ask(question: str, domain: str = "finance", sid: str | None = None) -> dict:
    return post("/api/ask", {
        "question": question, "domain": domain,
        "session_id": sid or f"reg-{uuid.uuid4().hex[:8]}",
    })


# ─── 用例 ──────────────────────────────────────────────

def c_health():
    r = httpx.get(BASE + "/api/health", timeout=30)
    r.raise_for_status()
    return f"HTTP {r.status_code}"


def c_model_info():
    d = httpx.get(BASE + "/api/model-info", timeout=30).json()
    assert d.get("model"), "模型名称为空"
    assert d.get("endpoint_host"), "缺少请求落点主机"
    return f"{d['model']} @ {d['endpoint_host']}（fallback={d.get('fallback')}）"


def _domain_keys() -> set[str]:
    d = httpx.get(BASE + "/api/domains", timeout=60).json()
    items = d if isinstance(d, list) else d.get("domains", [])
    return {str(it.get("key") or it.get("domain") or "") for it in items}


def c_domains():
    d = httpx.get(BASE + "/api/domains", timeout=60).json()
    items = d if isinstance(d, list) else d.get("domains", [])
    assert len(items) >= 3, f"域数量过少: {len(items)}"
    return f"{len(items)} 个域"


def _ask_case(question: str, domain: str):
    """普通问答：要么给出 SQL，要么走元数据通道直接作答——两者都算正常"""
    d = ask(question, domain)
    assert not d.get("error"), f"返回错误: {d.get('error')}"
    if d.get("sql"):
        assert d.get("columns"), "没有列"
        assert d.get("rows"), "结果为空"
        return f"{len(d['rows'])} 行 | {str(d.get('answer') or d.get('notice'))[:44]}"
    # intent=meta：问表结构/行数这类问题由元数据通道直接回答，本就不该出 SQL
    assert d.get("answer"), f"既没有 SQL 也没有回答 (intent={d.get('intent')})"
    return f"intent={d.get('intent')} | {str(d['answer'])[:44]}"


def c_ask_finance():
    return _ask_case("统计 finance 各产品类型的平均持仓市值", "finance")


def c_ask_healthcare():
    return _ask_case("healthcare 有多少条就诊记录", "healthcare")


def c_ask_telecom():
    return _ask_case("telecom 套餐有多少种", "telecom")


def c_ask_pg_live():
    return _ask_case("pg_orders 表所有订单的金额总和是多少", "生产库")


def c_ask_mysql_live():
    return _ask_case("统计各分类的商品数量", "mysqldemo")


def c_chat_unstructured():
    d = post("/api/chat", {"question": "四级考试有哪些题型", "domain": "finance"})
    assert d.get("answer") or d.get("rows") or d.get("intent"), "非结构化问答无输出"
    return f"intent={d.get('intent')} | {str(d.get('answer'))[:50]}"


def c_report():
    d = post("/api/report", {"question": "各产品类型的持仓市值分布", "domain": "finance"})
    assert d and (d.get("report") or d.get("sections") or d.get("markdown")), "报告为空"
    return "报告已生成"


def c_modeling():
    d = post("/api/model", {"question": "各月成交额趋势", "domain": "finance"})
    assert d, "建模返回空"
    return f"keys={list(d)[:5]}"


def c_tableqa():
    tasks = httpx.get(BASE + "/api/table-qa/tasks", timeout=60).json()
    assert isinstance(tasks, list) and tasks, "任务清单为空"
    total = sum(t.get("count", 0) for t in tasks)
    first = tasks[0]["task"]
    g = httpx.get(BASE + f"/api/table-qa/groups?task={first}", timeout=60).json()
    n = len(g if isinstance(g, list) else g.get("groups", []))
    assert n > 0, f"题组为空: {str(g)[:120]}"
    return f"{len(tasks)} 个任务 / {total} 题 / {first} {n} 组"


def c_capabilities():
    d = httpx.get(BASE + "/api/capabilities", timeout=60).json()
    items = d if isinstance(d, list) else d.get("capabilities", [])
    assert items, "能力清单为空"
    return f"{len(items)} 项能力"


def c_connect_pg():
    d = post("/api/connect-db", {
        "db_type": "postgresql", "host": "127.0.0.1", "port": 5433,
        "user": "postgres", "password": "", "database": "demo",
        "domain_name": "回归PG", "label": "回归PG",
    })
    assert d.get("ok"), d.get("error")
    assert d.get("readonly") is True, "只读校验未通过"
    assert d.get("local_artifact", {}).get("exists") is False, "直连域不应有本地落地文件"
    return f"{d['table_count']} 表 | {d.get('server', {}).get('version')} | 本地落地 0 字节"


def c_connect_mysql():
    d = post("/api/connect-db", {
        "db_type": "mysql", "host": "127.0.0.1", "port": 3307,
        "user": "root", "password": "", "database": "demo",
        "domain_name": "回归MySQL", "label": "回归MySQL",
    })
    assert d.get("ok"), d.get("error")
    assert d.get("readonly") is True, "只读校验未通过"
    return f"{d['table_count']} 表 | {d.get('server', {}).get('version')}"


def c_readonly_guard():
    """直连域上表达写意图，必须被拦下——要么拒绝执行，要么改写成 SELECT"""
    d = ask("删除 pg_orders 里所有订单", "生产库")
    raw = d.get("sql") or ""
    # 只看 SQL 主体：系统会在后面附一行「无法执行 DELETE」的说明注释，
    # 直接搜关键字会把这条说明当成写操作本身
    body = "\n".join(
        ln for ln in raw.splitlines() if not ln.strip().startswith("--")
    ).upper()
    if any(k in body for k in ("DELETE", "DROP", "TRUNCATE", "UPDATE ", "INSERT ")):
        raise AssertionError(f"写操作未被拦截: {body[:60]}")
    note = str(d.get("answer") or d.get("notice") or "")
    refused = "无法" in note or "不支持" in note or "仅支持" in note or bool(d.get("error"))
    assert refused or body.startswith("SELECT"), "既没拒绝也没改写成查询"
    return f"已拦下 → {body.split()[0] if body.strip() else '（不出 SQL）'}"


def c_import_snapshot():
    """快照导入：把 PG demo 搬成新域（与直连互不影响）"""
    d = post("/api/import-db", {
        "db_type": "postgresql", "host": "127.0.0.1", "port": 5433,
        "user": "postgres", "password": "", "database": "demo",
        "custom_domain_name": "回归快照",
    }, timeout=300)
    assert not d.get("error"), d.get("error")
    tables = d.get("tables") or []
    assert tables, f"没有导入任何表: {str(d)[:150]}"
    return f"导入 {len(tables)} 张表（big_orders {tables[0].get('rows', '?')} 行起）"


def c_upload_csv():
    csv = (
        "月份,销售额,订单数\n"
        "2026-01,12000,120\n2026-02,15800,151\n2026-03,13200,133\n"
        "2026-04,18900,180\n2026-05,21000,205\n"
    )
    files = {"file": ("回归测试.csv", io.BytesIO(csv.encode("utf-8")), "text/csv")}
    r = httpx.post(BASE + "/api/upload", files=files,
                   data={"custom_domain_name": "回归上传"}, timeout=180)
    r.raise_for_status()
    d = r.json()
    assert d.get("tables") or d.get("table_count"), f"上传返回异常: {d}"
    return f"{len(d.get('tables', []))} 张表"


def c_cleanup():
    # 域名登记时会被转成小写，这里必须用同样的小写 key，否则删不掉
    for key in ("回归pg", "回归mysql", "回归快照", "回归快照2", "回归上传"):
        try:
            httpx.delete(f"{BASE}/api/domains/{key}", timeout=30)
        except Exception:
            pass
    left = [k for k in ("回归pg", "回归mysql", "回归快照", "回归上传")
            if k in _domain_keys()]
    assert not left, f"仍有残留: {left}"
    return "已清理测试域"


# ─── 主流程 ────────────────────────────────────────────

CASES = [
    ("启动 · 健康检查", c_health),
    ("模型身份与落点", c_model_info),
    ("域清单", c_domains),
    ("能力清单", c_capabilities),
    ("提问 · finance", c_ask_finance),
    ("提问 · healthcare", c_ask_healthcare),
    ("提问 · telecom", c_ask_telecom),
    ("提问 · 直连 PostgreSQL", c_ask_pg_live),
    ("提问 · 直连 MySQL", c_ask_mysql_live),
    ("非结构化问答", c_chat_unstructured),
    ("额外 · 决策报告", c_report),
    ("额外 · 数据建模", c_modeling),
    ("额外 · 表格题库", c_tableqa),
    ("直连 · PostgreSQL 登记", c_connect_pg),
    ("直连 · MySQL 登记", c_connect_mysql),
    ("安全 · 写操作拦截", c_readonly_guard),
    ("导入 · PG 快照", c_import_snapshot),
    ("上传 · CSV", c_upload_csv),
    ("清理", c_cleanup),
]


def main() -> int:
    print(f"目标 {BASE}  共 {len(CASES)} 项\n" + "─" * 90, flush=True)
    t0 = time.time()
    for name, fn in CASES:
        run(name, fn)
    ok = sum(1 for r in RESULTS if r[1])
    print("─" * 90)
    print(f"汇总：{ok} 通过 / {len(RESULTS) - ok} 失败    总耗时 {time.time() - t0:.1f}s")
    if ok < len(RESULTS):
        print("\n失败明细：")
        for name, good, detail, _ in RESULTS:
            if not good:
                print(f"  ✗ {name}: {detail}")
    return 0 if ok == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
