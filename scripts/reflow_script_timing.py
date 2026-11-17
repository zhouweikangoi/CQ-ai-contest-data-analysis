# -*- coding: utf-8 -*-
"""重算答辩口播稿的逐页字数 / 秒数 / 累计时间，并重建时间表。

字数口径沿用原表：只数汉字，拉丁字母与数字不计（与原 1209 字的统计保持一致）。
"""
import io
import re

PATH = "docs/答辩口播稿.md"
RATE = 4.2          # 字/秒
DEMO_SEC = 137      # 现场演示固定时长
BUDGET = 420        # 7 分钟

src = io.open(PATH, encoding="utf-8").read()
lines = src.split("\n")


def count(text: str) -> int:
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def fmt(sec: int) -> str:
    return f"{sec // 60}:{sec % 60:02d}"


secs = []
cur = None
i = 0
while i < len(lines):
    m = re.match(r"^## (P\d+)　(.+?)　?（(.*)）\s*$", lines[i])
    if m:
        cur = {"line": i, "pid": m.group(1), "title": m.group(2),
               "raw": m.group(3), "chars": 0,
               "spoken": "不上台" not in m.group(3)}
        secs.append(cur)
        i += 1
        continue
    if lines[i] == "---":
        cur = None
    if cur is not None and lines[i].startswith("> "):
        cur["chars"] += count(lines[i][2:])
    i += 1

t = 0
for s in secs:
    if not s["spoken"]:
        s["sec"] = 0
        continue
    s["sec"] = max(1, round(s["chars"] / RATE))
    s["start"] = t
    t += s["sec"]
    if s["pid"] == "P4":
        s["demo_after"] = True
        t += DEMO_SEC

for s in secs:
    if not s["spoken"]:
        continue
    end = s["start"] + s["sec"]
    lines[s["line"]] = re.sub(r"（[^（）]*）\s*$", f"（{fmt(s['start'])}–{fmt(end)}，{s['chars']} 字）",
                              lines[s["line"]], count=1)

rows = []
for s in secs:
    if not s["spoken"]:
        continue
    rows.append(f"| {s['pid']} | {s['title']} | {s['chars']} | {s['sec']} | "
                f"{fmt(s['start'] + s['sec'])} |")
    if s.get("demo_after"):
        rows.append(f"| — | **现场演示** | — | **{DEMO_SEC}** | "
                    f"{fmt(s['start'] + s['sec'] + DEMO_SEC)} |")
    if s["pid"] == "P20":
        rows.append(f"| **合计** | | **{sum(x['chars'] for x in secs if x['spoken'])}** "
                    f"| **{t}（{fmt(t)}）** | 余 {BUDGET - t} 秒 |")

head = next(i for i, l in enumerate(lines) if l.startswith("| 页 | 内容 | 字数 | 口播秒 | 累计 |"))
tail = next(i for i, l in enumerate(lines) if i > head and "**合计**" in l)
lines[head + 2:tail + 1] = rows
io.open(PATH, "w", encoding="utf-8").write("\n".join(lines))

for s in secs:
    flag = "" if s["spoken"] else "  （不上台）"
    if s["spoken"]:
        print(f"  {s['pid']:>4} {s['title'][:16]:<18} {s['chars']:>4} 字 {s['sec']:>3}s "
              f"{fmt(s['start'])}–{fmt(s['start'] + s['sec'])}{flag}")
    else:
        print(f"  {s['pid']:>4} {s['title'][:16]:<18} ----{flag}")
print(f"口播 {sum(x['chars'] for x in secs if x['spoken'])} 字，{t - DEMO_SEC} 秒 + 演示 {DEMO_SEC} 秒 "
      f"= {t} 秒（{fmt(t)}），余 {BUDGET - t} 秒")
