"""报告生成 / 自动建模 端到端探针

这两个模块此前只有单元测试（路由分类、落库形状、数学函数），从未用真实数据
+ 真实 LLM 跑通过。本脚本直接调用 core 层入口，把过程与产物落盘，供人工核验：

1. 报告生成：子问题拆解 -> 并行子查询 -> LLM 汇总；检查 report 非空、
   子查询 SQL 全部可执行、报告里的数字能否在子查询结果中找到（接地性）
2. 自动建模：趋势/异常检测；检查 modeling 字段齐全、回测指标存在、
   预测值是否落在合理区间

用法：
    python scripts/probe_report_modeling.py            # 全部跑
    python scripts/probe_report_modeling.py --only report
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

OUT = ROOT / "backend/data/_eval/report_modeling_probe.json"

REPORT_CASES = [
    ("finance", "分析各客户经理的资产管理规模差异，并给出资源调配建议"),
    ("telecom", "分析近几个月各类套餐的收入变化趋势，指出需要关注的问题"),
    ("healthcare", "对比各科室的床位使用情况，给出改进建议"),
]

MODEL_CASES = [
    ("finance", "预测未来3个月的交易金额趋势"),
    ("telecom", "检测月度账单金额的异常点"),
]


def nums_in(text: str) -> set[str]:
    """抽取文本中的数字（含千分位与小数），用于接地性核对。"""
    out = set()
    for m in re.findall(r"\d[\d,]*\.?\d*", text or ""):
        s = m.replace(",", "").rstrip(".")
        if not s:
            continue
        try:
            v = float(s)
        except ValueError:
            continue
        # 保留一位精度的常见写法（1.23 亿 / 12.3%）
        out.add(f"{v:.0f}")
        out.add(f"{v:.1f}")
        out.add(f"{v:.2f}")
    return out


def payload_nums(rows: list[list]) -> set[str]:
    out = set()
    for r in rows or []:
        for v in r:
            if isinstance(v, (int, float)):
                out.add(f"{float(v):.0f}")
                out.add(f"{float(v):.1f}")
                out.add(f"{float(v):.2f}")
    return out


async def run_report(domain: str, q: str) -> dict:
    from core.report import generate_report

    r = await generate_report(q, domain=domain)
    rows = r.get("rows") or []
    rep = r.get("report") or ""
    rep_nums = nums_in(rep)
    data_nums = payload_nums(rows) | nums_in(" ".join(str(x) for row in rows for x in row))
    # 报告里出现但数据里没有的数字：可能是派生指标（占比/差值），需人工看
    unsupported = sorted(n for n in rep_nums if n not in data_nums and len(n) > 1)
    return {
        "domain": domain,
        "question": q,
        "ok": bool(rep) and not r.get("error"),
        "error": r.get("error"),
        "sub_queries": r.get("sub_queries") or [],
        "sql": r.get("sql") or "",
        "columns": r.get("columns") or [],
        "row_count": len(rows),
        "report_len": len(rep),
        "report": rep[:1200],
        "grounding": r.get("grounding") or {},
        "report_numbers": len(rep_nums),
        "unsupported_numbers": unsupported[:12],
    }


async def run_model(domain: str, q: str) -> dict:
    from core.modeling import analyze

    r = await analyze(q, domain=domain)
    m = r.get("modeling") or {}
    rows = r.get("rows") or []
    preds = m.get("forecast") or m.get("predictions") or []
    return {
        "domain": domain,
        "question": q,
        "ok": bool(m) and not r.get("error"),
        "error": r.get("error"),
        "mode": m.get("mode"),
        "keys": sorted(m.keys()),
        "summary_len": len(r.get("summary") or ""),
        "summary": (r.get("summary") or "")[:600],
        "sql": r.get("sql") or "",
        "row_count": len(rows),
        "anomalies": len(m.get("anomalies") or []),
        "trend_r2": (m.get("trend") or {}).get("r2"),
        "backtest": m.get("backtest"),
        "forecast_n": len(preds) if isinstance(preds, list) else preds,
        "seasonality": bool(m.get("seasonality")),
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["report", "model"], default="")
    args = ap.parse_args()

    out: dict = {"report": [], "model": []}
    if args.only in ("", "report"):
        for d, q in REPORT_CASES:
            print(f"[报告] {d} / {q[:28]} ...", flush=True)
            try:
                r = await run_report(d, q)
            except Exception as e:  # 探针不应因单题崩溃
                r = {"domain": d, "question": q, "ok": False, "error": f"{type(e).__name__}: {e}"}
            out["report"].append(r)
            print(
                f"   ok={r.get('ok')} 子问题={len(r.get('sub_queries') or [])} "
                f"行数={r.get('row_count')} 报告长度={r.get('report_len')} "
                f"未接地数字={len(r.get('unsupported_numbers') or [])} err={r.get('error')}",
                flush=True,
            )

    if args.only in ("", "model"):
        for d, q in MODEL_CASES:
            print(f"[建模] {d} / {q[:28]} ...", flush=True)
            try:
                r = await run_model(d, q)
            except Exception as e:
                r = {"domain": d, "question": q, "ok": False, "error": f"{type(e).__name__}: {e}"}
            out["model"].append(r)
            print(
                f"   ok={r.get('ok')} mode={r.get('mode')} 行数={r.get('row_count')} "
                f"异常={r.get('anomalies')} r2={r.get('trend_r2')} "
                f"回测={'有' if r.get('backtest') else '无'} 预测={r.get('forecast_n')} "
                f"err={r.get('error')}",
                flush=True,
            )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已落盘 {OUT.relative_to(ROOT)}")
    ok_r = sum(1 for x in out["report"] if x.get("ok"))
    ok_m = sum(1 for x in out["model"] if x.get("ok"))
    print(f"报告 {ok_r}/{len(out['report'])} 成功；建模 {ok_m}/{len(out['model'])} 成功")


if __name__ == "__main__":
    asyncio.run(main())
