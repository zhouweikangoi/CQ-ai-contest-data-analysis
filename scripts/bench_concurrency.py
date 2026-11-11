"""并发压测：测出本系统在单机上的真实并发能力（不调大模型）。

为什么要区分场景
----------------
问「能扛多少并发」必须先说清是**哪一段**的并发：
- ``health``  —— 纯框架开销（路由 + 中间件），是理论上限
- ``meta``    —— 确定性通道（不调 LLM），但要读 SQLite 表结构 + 逐表 COUNT(*)，
                 最能暴露「同步 SQL 阻塞事件循环」这个问题
- ``mixed``   —— 一边跑 meta（占住事件循环），一边打 health，
                 用来量化「一个慢请求会拖慢多少无关请求」
- ``stream``  —— 真实问答链路（会调 LLM，默认不跑，需显式 --allow-llm）

用法
----
    # 先起后端（正常模式）
    backend\\venv\\Scripts\\python.exe backend\\main.py

    # 框架基线
    python scripts/bench_concurrency.py --mode health -c 50 -n 500
    # 确定性通道（含 SQLite 同步 IO）
    python scripts/bench_concurrency.py --mode meta -c 1  -n 10
    python scripts/bench_concurrency.py --mode meta -c 20 -n 100
    # 阻塞对比：慢请求存在时，无关请求被拖慢多少
    python scripts/bench_concurrency.py --mode mixed -c 20 --seconds 8
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    v = sorted(values)
    idx = min(int(len(v) * p / 100), len(v) - 1)
    return v[idx]


async def _one(client, mode: str, base: str, domain: str):
    if mode == "health":
        r = await client.get(f"{base}/api/health")
    elif mode == "meta":
        r = await client.post(f"{base}/api/ask",
                              json={"question": "这个数据库有多少张表", "domain": domain})
    else:
        raise ValueError(mode)
    r.raise_for_status()
    return r


async def _worker(client, mode, base, domain, sem, lat, errs):
    async with sem:
        t0 = time.perf_counter()
        try:
            await _one(client, mode, base, domain)
            lat.append(time.perf_counter() - t0)
        except Exception as e:
            errs.append(str(e)[:80])
            lat.append(time.perf_counter() - t0)


async def run_bench(base: str, mode: str, concurrency: int, total: int, domain: str):
    import httpx

    lat: list[float] = []
    errs: list[str] = []
    sem = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency + 10,
                          max_keepalive_connections=concurrency + 10)
    async with httpx.AsyncClient(timeout=120, limits=limits) as client:
        # 预热：排除首次连接/首次 SQLite 打开的干扰
        await _one(client, mode, base, domain)
        t0 = time.perf_counter()
        await asyncio.gather(*[
            _worker(client, mode, base, domain, sem, lat, errs) for _ in range(total)
        ])
        wall = time.perf_counter() - t0

    ok = len(lat) - len(errs)
    print(f"  并发 {concurrency:>3} × {total:>4} 次  |  墙钟 {wall:6.2f}s  "
          f"|  QPS {ok / wall:7.2f}  |  成功 {ok}/{total}")
    print(f"    延迟  P50 {_pct(lat,50)*1000:7.1f}ms   P95 {_pct(lat,95)*1000:7.1f}ms   "
          f"P99 {_pct(lat,99)*1000:7.1f}ms   最大 {max(lat)*1000:7.1f}ms")
    if errs:
        print(f"    失败 {len(errs)} 次，样例: {errs[0]}")
    return {"qps": ok / wall, "p50": _pct(lat, 50), "p95": _pct(lat, 95)}


async def run_mixed(base: str, concurrency: int, seconds: float, domain: str):
    """混合负载：持续打 health，同时用 meta 请求占住事件循环"""
    import httpx

    async with httpx.AsyncClient(timeout=120) as client:
        # 基线：无干扰时的 health 延迟
        base_lat: list[float] = []
        t_end = time.perf_counter() + 2.0
        while time.perf_counter() < t_end:
            t0 = time.perf_counter()
            await client.get(f"{base}/api/health")
            base_lat.append(time.perf_counter() - t0)
            await asyncio.sleep(0.01)

        # 混合：后台持续发 meta（每个都读 SQLite 表结构），同时照常打 health
        stop = False

        async def _hog():
            while not stop:
                try:
                    await client.post(f"{base}/api/ask",
                                      json={"question": "这个数据库有多少张表",
                                            "domain": domain})
                except Exception:
                    pass

        hogs = [asyncio.create_task(_hog()) for _ in range(max(1, concurrency // 4))]
        mix_lat: list[float] = []
        t_end = time.perf_counter() + seconds
        while time.perf_counter() < t_end:
            t0 = time.perf_counter()
            await client.get(f"{base}/api/health")
            mix_lat.append(time.perf_counter() - t0)
            await asyncio.sleep(0.01)
        stop = True
        for h in hogs:
            h.cancel()
        await asyncio.gather(*hogs, return_exceptions=True)

    b50, b95 = _pct(base_lat, 50) * 1000, _pct(base_lat, 95) * 1000
    m50, m95 = _pct(mix_lat, 50) * 1000, _pct(mix_lat, 95) * 1000
    print(f"  health 单独:      P50 {b50:7.1f}ms  P95 {b95:7.1f}ms   (样本 {len(base_lat)})")
    print(f"  health + {len(hogs)} 个 meta 占位: P50 {m50:7.1f}ms  P95 {m95:7.1f}ms   (样本 {len(mix_lat)})")
    print(f"  → 无关请求 P95 放大 {m95 / b95 if b95 else 0:.1f}×，P50 放大 {m50 / b50 if b50 else 0:.1f}×")


async def main_async(args):
    base = args.base_url.rstrip("/")
    print(f"目标 {base} | 模式 {args.mode} | 数据域 {args.domain}\n")
    if args.mode == "mixed":
        await run_mixed(base, args.concurrency, args.seconds, args.domain)
    else:
        await run_bench(base, args.mode, args.concurrency, args.total, args.domain)


def main() -> int:
    ap = argparse.ArgumentParser(description="并发压测（默认不调大模型）")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--mode", default="health", choices=["health", "meta", "mixed"])
    ap.add_argument("-c", "--concurrency", type=int, default=20)
    ap.add_argument("-n", "--total", type=int, default=100)
    ap.add_argument("--seconds", type=float, default=8.0, help="mixed 模式采样时长")
    ap.add_argument("--domain", default="finance")
    args = ap.parse_args()
    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
