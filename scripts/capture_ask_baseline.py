"""抓取 /api/ask 与 /api/ask/stream 的结构基线（不比对文本，只比对字段与事件形状）。

用法：python scripts/capture_ask_baseline.py <out.json>
"""
import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"

CASES = [
    ("faq", "你有什么功能"),
    ("table_qa", "表格中哪一列被称为谓词"),
    ("model", "分析销售额的趋势变化"),
    ("report", "生成一份客户资产分析决策报告"),
    ("chat", "统计各风险等级的客户数量"),
]


def run_once(question: str) -> dict:
    out = {"nonstream": {}, "stream": {}}
    with httpx.Client(timeout=300) as c:
        r = c.post(f"{BASE}/api/ask", json={"question": question, "domain": "finance"})
        try:
            body = r.json()
        except Exception:
            body = {"_raw": r.text[:200]}
        out["nonstream"] = {
            "status": r.status_code,
            "intent": body.get("intent"),
            "keys": sorted(k for k, v in body.items() if v not in ("", None, [], {}, 0)),
            "error_is_none": body.get("error") is None,
            "has_answer": bool(body.get("answer")),
            "has_summary": bool(body.get("summary")),
            "has_report": bool(body.get("report")),
            "has_modeling": bool(body.get("modeling")),
            "row_count": body.get("row_count"),
        }

        r = c.post(f"{BASE}/api/ask/stream", json={"question": question, "domain": "finance"})
        events, result_keys, intent_ev = [], [], None
        for block in r.text.split("\n\n"):
            if not block.strip():
                continue
            head, _, data = block.partition("\n")
            ev = head.replace("event: ", "").strip()
            payload = data.replace("data: ", "", 1).strip()
            events.append(ev)
            if ev == "intent":
                intent_ev = json.loads(payload).get("intent")
            if ev == "result":
                d = json.loads(payload)
                result_keys = sorted(k for k, v in d.items() if v not in ("", None, [], {}, 0))
        out["stream"] = {
            "status": r.status_code,
            "intent_event": intent_ev,
            "event_seq": events,
            "result_keys": result_keys,
        }
    return out


def main():
    dest = sys.argv[1] if len(sys.argv) > 1 else "baseline.json"
    data = {}
    for name, q in CASES:
        t0 = time.time()
        data[name] = {"question": q, **run_once(q)}
        print(f"{name:9} {time.time() - t0:6.1f}s  "
              f"nonstream.intent={data[name]['nonstream'].get('intent')}  "
              f"stream.intent={data[name]['stream'].get('intent_event')}")
    with open(dest, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("saved:", dest)


if __name__ == "__main__":
    main()
