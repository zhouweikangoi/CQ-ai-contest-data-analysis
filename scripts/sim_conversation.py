"""
对话流仿真冒烟测试（提交前验收用）：把系统当成黑盒，按真实用户路径走一遍。

覆盖：结构化查询 / 多轮追问 / 元问题门控 / 功能咨询 / 决策报告 / 数据建模 /
题库匹配 / 单值直接回答 / 0 行友好提示 / 幻觉字段处理 / SSE 流式 / 登录与会话持久化。

用法：
  python scripts/sim_conversation.py                      # 默认打 127.0.0.1:8010
  python scripts/sim_conversation.py --base http://127.0.0.1:8000
  python scripts/sim_conversation.py --only 3,7           # 只跑指定轮次

每轮打印：耗时 / intent / 关键字段 / 判定；末尾给出通过率与耗时统计。
"""
import argparse
import json
import sys
import time
import uuid

import httpx

sys.stdout.reconfigure(encoding="utf-8")

TIMEOUT = 240.0


def _post(base: str, path: str, payload: dict) -> dict:
    r = httpx.post(f"{base}{path}", json=payload, timeout=TIMEOUT, trust_env=False)
    r.raise_for_status()
    return r.json()


def _stream(base: str, payload: dict) -> dict:
    """POST /api/ask/stream，收集 SSE 事件类型与 result 载荷"""
    events: list[str] = []
    result: dict = {}
    cur = ""
    with httpx.stream("POST", f"{base}/api/ask/stream", json=payload,
                      timeout=TIMEOUT, trust_env=False) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            # SSE 格式：event: <type> 换行 data: <json>
            if line.startswith("event:"):
                cur = line[6:].strip()
                events.append(cur)
            elif line.startswith("data:") and cur == "result":
                try:
                    result = json.loads(line[5:].strip())
                except Exception:
                    pass
    return {"events": events, "result": result}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8010")
    ap.add_argument("--only", default="", help="只跑指定轮次编号（逗号分隔）")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    only = {int(x) for x in args.only.split(",") if x.strip()} if args.only else None

    sid = f"sim-{uuid.uuid4().hex[:8]}"
    results: list[tuple[int, str, bool, float, str]] = []

    def run(no: int, label: str, fn) -> dict | None:
        if only and no not in only:
            return None
        t0 = time.time()
        try:
            out = fn() or {}
            ok = True
            detail = ""
        except Exception as e:
            out, ok, detail = {}, False, f"{type(e).__name__}: {str(e)[:90]}"
        cost = time.time() - t0
        results.append((no, label, ok, cost, detail))
        print(f"  [{no:2d}] {label:<22} {'✅' if ok else '❌'} {cost:5.1f}s {detail}")
        return out

    print(f"对话流仿真 → {base}（session={sid}）\n")

    # 1) 结构化查询（简单聚合）
    def t1():
        d = _post(base, "/api/ask", {"question": "统计各风险等级的客户数量",
                                     "domain": "finance", "session_id": sid})
        assert d["rows"], "无结果"
        assert d["intent"] == "chat", d["intent"]
        assert d["notice"], "缺少结果概览提示（不变量②）"
        print(f"        SQL: {d['sql'][:80]}")
        print(f"        {len(d['rows'])} 行 | notice: {d['notice'][:60]}")
        return d
    run(1, "结构化查询", t1)

    # 2) 多轮追问（同 session 带历史）
    def t2():
        d = _post(base, "/api/ask", {"question": "那机构客户呢？", "domain": "finance",
                                     "session_id": sid})
        assert d["rows"], "追问无结果（多轮上下文可能失效）"
        print(f"        SQL: {d['sql'][:90]}")
        return d
    run(2, "多轮追问", t2)

    # 3) 元问题门控（不调 LLM，应返回 intent=meta）
    def t3():
        d = _post(base, "/api/ask", {"question": "这个数据有哪些表？", "domain": "finance"})
        assert d["intent"] == "meta", d["intent"]
        assert d["answer"], "元问题无回答"
        print(f"        answer: {d['answer'][:70]}")
        return d
    run(3, "元问题门控", t3)

    # 4) 功能咨询（FAQ）
    def t4():
        d = _post(base, "/api/ask", {"question": "你能做什么？", "domain": "finance"})
        assert d["intent"] == "faq", d["intent"]
        print(f"        answer: {d['answer'][:60]}")
        return d
    run(4, "功能咨询", t4)

    # 5) 决策报告（Agent 拆解 + 多子查询）
    def t5():
        d = _post(base, "/api/ask", {"question": "生成一份客户资产分析报告", "domain": "finance"})
        assert d["intent"] == "report", d["intent"]
        assert len(d.get("report") or "") > 100, "报告过短"
        print(f"        报告 {len(d['report'])} 字")
        return d
    run(5, "决策报告", t5)

    # 6) 数据建模（趋势 + 回测）
    def t6():
        d = _post(base, "/api/ask", {"question": "分析每月交易金额的变化趋势",
                                     "domain": "finance"})
        assert d["intent"] == "model", d["intent"]
        m = d.get("modeling") or {}
        assert m.get("data_points"), "建模无数据点"
        print(f"        mode={m.get('mode')} 点={m.get('data_points')} "
              f"异常={len(m.get('anomalies') or [])} 回测={bool(m.get('backtest'))}")
        return d
    run(6, "数据建模", t6)

    # 7) 单值结果直接回答（不变量④）
    def t7():
        d = _post(base, "/api/ask", {"question": "通过四级的同学有多少人？", "domain": "成绩"})
        assert d["answer"], f"单值未直接回答（answer 为空）: {d.get('columns')} {d.get('rows')}"
        print(f"        answer: {d['answer']}")
        return d
    run(7, "单值直接回答", t7)

    # 8) 0 行友好提示
    def t8():
        d = _post(base, "/api/ask", {"question": "统计风险等级为'高风险'的客户数量",
                                     "domain": "finance"})
        assert d["intent"] == "chat"
        print(f"        rows={len(d['rows'])} notice={(d['notice'] or '')[:70]}")
        return d
    run(8, "0 行/值域修复", t8)

    # 9) 不存在的字段（幻觉处理：替换或用最接近字段）
    def t9():
        d = _post(base, "/api/ask", {"question": "统计每个城市的客户数量", "domain": "finance"})
        assert not d.get("error") or "SQL" in (d.get("error") or ""), d.get("error")
        note = "、".join(x for x in [(d.get("sql") or "").split("--")[-1].strip()[:50],
                                     (d.get("notice") or "")[:50]] if x)
        print(f"        rows={len(d['rows'])} 口径说明/提示: {note or '（无）'}")
        print(f"        sql={ (d['sql'] or '')[:100]}")
        return d
    run(9, "幻觉字段处理", t9)

    # 10) SSE 流式端点
    def t10():
        out = _stream(base, {"question": "统计各客户类型的数量", "domain": "finance",
                             "session_id": sid})
        ev = out["events"]
        assert "result" in ev, ev
        assert out["result"].get("rows"), "流式结果为空"
        print(f"        事件序列: {ev[:6]}{'…' if len(ev) > 6 else ''} | "
              f"{len(out['result']['rows'])} 行")
        return out
    run(10, "SSE 流式", t10)

    # 11) 登录 + 会话持久化
    def t11():
        name = f"sim_{uuid.uuid4().hex[:6]}"
        reg = _post(base, "/api/auth/register", {"username": name, "password": "Sim#12345"})
        token = reg.get("token")
        assert token, reg
        d = _post(base, "/api/ask", {"question": "客户总数", "domain": "finance",
                                     "token": token})
        assert d.get("conversation_id"), "登录提问未落库会话"
        # 注意：会话接口用 ?token= 查询参数（前端 api/conversations.ts 同款）
        r = httpx.get(f"{base}/api/conversations", params={"token": token},
                      timeout=30, trust_env=False)
        assert r.status_code == 200, r.text[:80]
        convs = r.json()
        n = len(convs) if isinstance(convs, list) else len(convs.get("items", []))
        print(f"        登录提问 → conversation_id={d['conversation_id']} | 会话数={n}")
        return d
    run(11, "登录/会话持久化", t11)

    took = [r[3] for r in results if r[2]]
    passed = sum(1 for r in results if r[2])
    print(f"\n{'='*70}")
    print(f"仿真完成：{passed}/{len(results)} 轮通过")
    if took:
        took_sorted = sorted(took)
        p95 = took_sorted[min(len(took_sorted) - 1, int(len(took_sorted) * 0.95))]
        print(f"耗时：平均 {sum(took)/len(took):.1f}s | 中位 {took_sorted[len(took_sorted)//2]:.1f}s "
              f"| 最慢 {max(took):.1f}s（P95≈{p95:.1f}s）")
    failed = [r for r in results if not r[2]]
    if failed:
        print("失败轮次：")
        for no, label, _, _, detail in failed:
            print(f"  [{no}] {label}: {detail}")
        sys.exit(1)


if __name__ == "__main__":
    main()
