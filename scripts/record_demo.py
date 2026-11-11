"""录制演示问题 → backend/data/demo_replay.json（供 DEMO_MODE 回放）。

为什么需要它
------------
现场答辩最怕的不是「答得不够好」，是「网不通、演示挂了」。这个脚本在**有网时**
把演示要用的固定问题跑一遍，把完整 SSE 事件流与结构化响应存下来；现场用
`DEMO_MODE=replay` 启动，命中清单就直接重放，不联网、不调模型。

用法
----
    # 1) 先按正常模式起后端（DEMO_MODE 必须为 off，否则录到的是回放）
    backend\\venv\\Scripts\\python.exe backend\\main.py

    # 2) 录制（脚本内置清单：scripts/demo_questions.json）
    python scripts/record_demo.py

    # 3) 录制完抽查（可选）：某个问题是否录进去了
    python scripts/record_demo.py --list

    # 4) 现场：DEMO_MODE=replay 启动
    双击「一键启动_演示模式.bat」

要点
----
- 多轮追问（如"那机构客户呢？"）必须与上一问在**同一会话**里录，否则答案没有上下文。
  清单里用 ``group`` 表达"同组同会话、按顺序发送"。
- 录制会把 ``conversation_id`` 清空：现场回放不落库，也不会指向一个不存在的会话。
- 单题失败不影响其它题，最后统一报告；失败题可单独用 --only 重录。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))  # 复用 core.demo_replay 的归一化逻辑

DEFAULT_QUESTIONS = ROOT / "scripts" / "demo_questions.json"
DEFAULT_OUT = ROOT / "backend" / "data" / "demo_replay.json"


def _clean_chunk(chunk: str) -> str:
    """清空事件里的 conversation_id（回放不落库，避免指向不存在的会话）"""
    lines = chunk.split("\n")
    out = []
    for line in lines:
        if line.startswith("data: "):
            try:
                data = json.loads(line[6:])
            except Exception:
                out.append(line)
                continue
            if isinstance(data, dict):
                for k in ("conversation_id", "conv_id"):
                    if k in data:
                        data[k] = None
            out.append("data: " + json.dumps(data, ensure_ascii=False))
        else:
            out.append(line)
    return "\n".join(out)


def _clean_body(body: dict) -> dict:
    body = dict(body)
    for k in ("conversation_id", "conv_id"):
        if k in body:
            body[k] = None
    return body


def record_one(requests, base: str, domain: str, question: str, session_id: str):
    """录一道题：返回 (sse_chunks, ask_body)"""
    payload = {"question": question, "domain": domain, "session_id": session_id}

    # 流式：按 \n\n 切事件，保留原始格式（前端就是按这个格式解析的）
    chunks: list[str] = []
    with requests.post(f"{base}/api/ask/stream", json=payload, stream=True, timeout=300) as r:
        r.raise_for_status()
        buf = ""
        for raw in r.iter_content(chunk_size=None):
            if not raw:
                continue
            buf += raw.decode("utf-8", "ignore")
            parts = buf.split("\n\n")
            buf = parts.pop()
            for p in parts:
                if p.strip():
                    chunks.append(_clean_chunk(p.strip() + "\n\n"))

    # 非流式：/api/ask 的等价响应（脚本/测试走这条）
    body = {}
    try:
        r2 = requests.post(f"{base}/api/ask", json=payload, timeout=300)
        if r2.ok:
            body = _clean_body(r2.json())
    except Exception:
        pass

    return chunks, body


def main() -> int:
    ap = argparse.ArgumentParser(description="录制演示问题供 DEMO_MODE 回放")
    ap.add_argument("--base-url", default="http://127.0.0.1:8000")
    ap.add_argument("--questions", default=str(DEFAULT_QUESTIONS))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--only", default="", help="只录包含该关键词的题（便于单题重录）")
    ap.add_argument("--force", action="store_true", help="后端已开 DEMO_MODE 时仍然录制")
    ap.add_argument("--list", action="store_true", help="只列出已录制条目，不录制")
    args = ap.parse_args()

    out_path = Path(args.out)

    if args.list:
        if not out_path.exists():
            print(f"尚未录制：{out_path}")
            return 1
        data = json.loads(out_path.read_text(encoding="utf-8"))
        items = data.get("items", {})
        print(f"{out_path} 共 {len(items)} 条（录制于 {data.get('_meta', {}).get('recorded_at', '?')}）")
        for k, v in items.items():
            kind = v.get("kind", "ask")
            tag = "表格题" if kind == "table_qa" else v.get("domain")
            n = len(v.get("sse") or []) if kind == "ask" else len(v.get("table_qa", {}).get("answer") or "")
            unit = "事件" if kind == "ask" else "字答案"
            print(f"  - [{tag}] {v.get('question')}  ({n} {unit})")
        return 0

    try:
        import requests
    except ImportError:
        print("缺少 requests：pip install requests")
        return 1

    base = args.base_url.rstrip("/")

    # 前置检查：后端在线？DEMO_MODE 是否误开（开着录到的就是回放，白录）
    try:
        h = requests.get(f"{base}/api/health", timeout=10).json()
    except Exception as e:
        print(f"后端未响应（{base}）：{e}\n先启动后端：backend\\venv\\Scripts\\python.exe backend\\main.py")
        return 1
    demo = h.get("demo") or {}
    if demo.get("enabled") and not args.force:
        print(f"后端当前 DEMO_MODE={demo.get('mode')}，此时录制到的是回放结果。"
              f"\n请以 DEMO_MODE=off 重启后端后再录，或加 --force 强制录制。")
        return 1

    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    if args.only:
        questions = [q for q in questions if args.only in q["question"]]
        if not questions:
            print(f"--only {args.only} 没有匹配的问题")
            return 1

    # 同 group 共用一个 session_id（保证多轮追问有上下文）
    sessions: dict[str, str] = {}
    items: dict[str, dict] = {}
    if out_path.exists():
        try:
            items = json.loads(out_path.read_text(encoding="utf-8")).get("items", {})
        except Exception:
            items = {}

    ok, fail = 0, []
    for i, q in enumerate(questions, 1):
        domain, question = q.get("domain", "finance"), q["question"]
        kind = q.get("kind", "ask")
        sid = sessions.setdefault(q.get("group", question),
                                  f"demo-{uuid.uuid4().hex[:8]}")
        label = f"{q.get('task', domain)}" if kind == "table_qa" else domain
        print(f"[{i}/{len(questions)}] {label} | {question} ... ", end="", flush=True)
        t0 = time.time()

        from core import demo_replay as dr

        if kind == "table_qa":
            # 表格题库：按题号请求（与前端点题行为一致），响应是普通 JSON
            try:
                r = requests.post(f"{base}/api/table-qa", json={
                    "task": q["task"],
                    "question_id": q.get("question_id") or "",
                    "question": question,
                }, timeout=300)
                r.raise_for_status()
                body = r.json()
            except Exception as e:
                print(f"失败：{e}")
                fail.append((label, question, str(e)))
                continue
            if body.get("error") or not body.get("answer"):
                err = body.get("error") or "答案为空"
                print(f"失败（{err}）")
                fail.append((label, question, err))
                continue
            items[dr.key_table_qa(q["task"], q.get("question_id") or "", question)] = {
                "domain": domain,
                "question": question,
                "kind": "table_qa",
                "table_qa": body,
                "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            ok += 1
            print(f"OK（{len(body.get('answer') or '')} 字 / {time.time()-t0:.1f}s）")
            continue

        try:
            chunks, body = record_one(requests, base, domain, question, sid)
        except Exception as e:
            print(f"失败：{e}")
            fail.append((domain, question, str(e)))
            continue

        has_result = any(c.startswith("event: result") for c in chunks)
        if not has_result or (body.get("error")):
            err = body.get("error") or "响应里没有 result 事件"
            print(f"失败（{err}）")
            fail.append((domain, question, err))
            continue

        # 用与运行时完全一致的归一化 key，避免"录了却命不中"
        items[dr.key_of(domain, question)] = {
            "domain": domain,
            "question": question,
            "kind": "ask",
            "sse": chunks,
            "ask": body,
            "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        ok += 1
        rows = body.get("row_count") or len(body.get("rows") or [])
        print(f"OK（{len(chunks)} 事件 / {rows} 行 / {time.time()-t0:.1f}s）")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({
        "_meta": {
            "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": base,
            "count": len(items),
            "note": "由 scripts/record_demo.py 生成；conversation_id 已清空",
        },
        "items": items,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    size_kb = out_path.stat().st_size / 1024
    print(f"\n录制完成：成功 {ok} 条，失败 {len(fail)} 条 → {out_path}（{size_kb:.0f} KB）")
    if fail:
        print("失败清单：")
        for d, q, e in fail:
            print(f"  - [{d}] {q} → {e}")
        print("可单独重录：python scripts/record_demo.py --only 关键词")
    print("\n现场使用：双击「一键启动_演示模式.bat」（等价于 DEMO_MODE=replay 启动后端）")
    return 0 if not fail else 2


if __name__ == "__main__":
    raise SystemExit(main())
