# -*- coding: utf-8 -*-
"""PPT 几何自检：文字溢出、越界、文本块重叠。

估算规则（保守）：中文字宽 ≈ 字号，西文/数字 ≈ 0.55×字号；行高 = 字号 × 1.22 × 行距。
用法：python scripts/check_ppt_layout.py <pptx>
"""
from __future__ import annotations

import math
import pathlib
import sys

from pptx import Presentation
from pptx.util import Emu

EMU_IN = 914400.0


def text_w(s: str, pt: float) -> float:
    w = 0.0
    for ch in s:
        w += pt * (1.0 if ord(ch) > 0x2E80 else 0.55)
    return w


def est_height(tf, box_w_in: float) -> float:
    total = 0.0
    for p in tf.paragraphs:
        runs = p.runs
        if not runs:
            total += 12 * 1.22
            continue
        pt = max((r.font.size.pt if r.font.size else 14) for r in runs)
        txt = "".join(r.text for r in runs)
        ls = p.line_spacing if isinstance(p.line_spacing, float) else 1.0
        avail_pt = box_w_in * 72.0
        lines = max(1, math.ceil(text_w(txt, pt) / max(avail_pt, 1.0)))
        total += lines * pt * 1.22 * ls
        if p.space_after is not None:
            total += p.space_after.pt
    return total / 72.0


def main(pptx: pathlib.Path) -> int:
    prs = Presentation(str(pptx))
    SW, SH = prs.slide_width / EMU_IN, prs.slide_height / EMU_IN
    problems = []
    for idx, slide in enumerate(prs.slides, 1):
        boxes = []
        for sh in slide.shapes:
            l, t = sh.left / EMU_IN, sh.top / EMU_IN
            w, h = sh.width / EMU_IN, sh.height / EMU_IN
            if l < -0.01 or t < -0.01 or l + w > SW + 0.01 or t + h > SH + 0.01:
                problems.append(f"P{idx} 越界: {sh.shape_type} @({l:.2f},{t:.2f},{w:.2f},{h:.2f})")
            if not sh.has_text_frame or not sh.text_frame.text.strip():
                continue
            need = est_height(sh.text_frame, max(w - 0.06, 0.4))
            if need > h + 0.06:
                snippet = sh.text_frame.text.replace("\n", " ")[:34]
                problems.append(
                    f"P{idx} 可能溢出: 需 {need:.2f}in / 框 {h:.2f}in  「{snippet}…」"
                )
            boxes.append((l, t, w, h, sh.text_frame.text.replace("\n", " ")[:22]))
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                ox = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
                oy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
                if not ox or not oy:
                    continue
                inter = ox * oy
                small = min(a[2] * a[3], b[2] * b[3])
                if small and inter / small > 0.30:
                    problems.append(
                        f"P{idx} 文本重叠 {inter / small:.0%}: 「{a[4]}」 × 「{b[4]}」"
                    )
    print(f"页数 {len(prs.slides._sldIdLst)}  问题 {len(problems)} 条")
    for p in problems:
        print(" -", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(pathlib.Path(sys.argv[1])))
