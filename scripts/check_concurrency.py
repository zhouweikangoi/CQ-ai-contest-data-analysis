"""并发与连接池压力检查（一次性验证脚本，非测试集）

关注三件事：
1. 连接池在多线程下是否错配/泄漏（拿到别人的连接、事务状态串台）
2. 结果是否在高并发下仍然正确（不串行化到错值）
3. 延迟是否有锁竞争恶化
"""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

from core.db import execute_query, get_connection


def run(domain: str, table: str, threads: int = 8, per: int = 20):
    errs, lat, results = [], [], []
    lock = threading.Lock()

    def work():
        for _ in range(per):
            t0 = time.perf_counter()
            try:
                r = execute_query(f'SELECT COUNT(*) AS n FROM "{table}"', domain=domain)
                with lock:
                    lat.append((time.perf_counter() - t0) * 1000)
                    results.append(r["rows"][0][0] if r["rows"] else None)
            except Exception as e:
                with lock:
                    errs.append(f"{type(e).__name__}: {str(e)[:70]}")

    ths = [threading.Thread(target=work) for _ in range(threads)]
    t0 = time.perf_counter()
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    dt = time.perf_counter() - t0

    lat.sort()
    uniq = sorted(set(results))
    print(
        f"  {domain:<10} {threads}线程x{per}: 总 {dt:5.2f}s  "
        f"中位 {lat[len(lat) // 2]:>5.0f}ms  p95 {lat[int(len(lat) * 0.95)]:>5.0f}ms  "
        f"错误 {len(errs)}  结果一致={len(uniq) == 1} {uniq[:3]}"
    )
    for e in errs[:3]:
        print("      ", e)
    return errs


print("=== 并发查询 ===")
e1 = run("finance", "clients")
e2 = run("healthcare", "patient_master_index")
e3 = run("pgdemo", "pg_orders")

print("\n=== 连接池状态（并发后不应有残留借出）===")
from core import remote

for dom in ("pgdemo",):
    pool = getattr(remote, "_POOLS", {}).get(dom)
    if pool is None:
        print(f"  {dom}: 无池对象")
        continue
    info = {k: v for k, v in vars(pool).items() if isinstance(v, (int, list, dict, bool))}
    print(f"  {dom}: {info}")

print("\n=== 混合并发（SQLite 与直连同时跑，检查互不干扰）===")
mixed_errs = []


def mixed(dom, table):
    for _ in range(15):
        try:
            execute_query(f'SELECT COUNT(*) FROM "{table}"', domain=dom)
        except Exception as e:
            mixed_errs.append(f"{dom}: {type(e).__name__}")


jobs = [("finance", "clients"), ("pgdemo", "pg_orders"), ("telecom", "customers"), ("healthcare", "medical_orders")]
ths = [threading.Thread(target=mixed, args=j) for j in jobs for _ in range(3)]
t0 = time.perf_counter()
for t in ths:
    t.start()
for t in ths:
    t.join()
print(f"  12 线程混跑 {time.perf_counter() - t0:.2f}s，错误 {len(mixed_errs)} {mixed_errs[:3]}")

total_err = len(e1) + len(e2) + len(e3) + len(mixed_errs)
print(f"\n结论：{'全部通过' if total_err == 0 else f'{total_err} 处错误'}")
sys.exit(0 if total_err == 0 else 1)
