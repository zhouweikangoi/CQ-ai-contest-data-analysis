# -*- coding: utf-8 -*-
"""幻灯片渲染结果程序化验收（无图像输入能力时的替代方案）。

检查项：
1. 每页内容边界、墨迹占比、最大空白矩形
2. 出血：是否有内容越过 0.35in 安全边距
3. 深色页（1/14）浅色文字对比度
4. P10 图表是否真的画出柱子（按调色板取色计数）
5. P13 两张截图区域是否非空白（方差与非背景占比）

用法：python scripts/qa_render.py [render_dir]
"""
from __future__ import annotations

import pathlib
import re
import sys

import numpy as np
from PIL import Image

D = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "dist_submit/ppt_render")
W_IN, H_IN = 13.333, 7.5


def load(p):
    return np.asarray(Image.open(p).convert("RGB")).astype(int)


def page_bg(a):
    """取四角 20x20 众数颜色作为页面底色。"""
    H, W, _ = a.shape
    k = 40
    corners = np.concatenate([
        a[:k, :k].reshape(-1, 3), a[:k, -k:].reshape(-1, 3),
        a[-k:, :k].reshape(-1, 3), a[-k:, -k:].reshape(-1, 3),
    ])
    vals, cnt = np.unique(corners, axis=0, return_counts=True)
    return vals[cnt.argmax()]


def largest_blank(ink):
    """最大全空矩形（按行/列直方图近似：分块统计）。"""
    H, W = ink.shape
    bs = 40
    gh, gw = H // bs, W // bs
    blocks = ink[: gh * bs, : gw * bs].reshape(gh, bs, gw, bs).mean(axis=(1, 3))
    empty = blocks < 0.004
    best = 0
    for y0 in range(gh):
        for y1 in range(y0 + 1, gh + 1):
            if y1 - y0 <= best // gw:
                break
            for x0 in range(gw):
                for x1 in range(x0 + 1, gw + 1):
                    if (x1 - x0) * (y1 - y0) <= best:
                        break
                    if empty[y0:y1, x0:x1].all():
                        best = (x1 - x0) * (y1 - y0)
    return best / (gh * gw)


def main():
    files = sorted(D.glob("slide-*.png"), key=lambda p: int(re.search(r"(\d+)", p.name).group(1)))
    print(f"页面数 {len(files)}\n")
    bad = []
    for f in files:
        n = int(re.search(r"(\d+)", f.name).group(1))
        a = load(f)
        H, W, _ = a.shape
        bg = page_bg(a)
        # 墨迹：与底色差异超过阈值
        diff = np.abs(a - bg).max(axis=2)
        ink = diff > 18
        ratio = ink.mean()
        ys, xs = np.nonzero(ink)
        bbox = (xs.min() / W, ys.min() / H, xs.max() / W, ys.max() / H) if len(xs) else None
        blank = largest_blank(ink)
        # 出血：安全边距 0.35in
        m = int(0.35 / W_IN * W)
        edge = ink.copy()
        edge[m:H - m, m:W - m] = False
        bleed = edge.sum()
        page_bad = []
        if ratio < 0.02:
            page_bad.append(f"内容过少 ink={ratio:.1%}")
        if blank > 0.28:
            page_bad.append(f"最大空白矩形占 {blank:.0%}")
        if bleed > H * W * 0.0008:
            page_bad.append(f"超出安全边距 {bleed}px")
        # 深色页对比度
        if n in (1, 14):
            light = (a.min(axis=2) > 150) & ink
            if light.sum() < 500:
                page_bad.append("深色页浅色文字过少")
        print(f"P{n:02d} bg={tuple(bg)} ink={ratio:5.1%} 空白={blank:4.0%} "
              f"bbox=({bbox[0]:.2f},{bbox[1]:.2f})-({bbox[2]:.2f},{bbox[3]:.2f}) "
              f"{'⚠ ' + '; '.join(page_bad) if page_bad else 'OK'}")
        bad += [f"P{n}: {b}" for b in page_bad]

    # P10 图表取色
    a = load(D / "slide-10.png")
    H, W, _ = a.shape
    chart = a[:, int(0.40 * W):]
    for name, hexv, tol in [("靛蓝主体 4F46E5", (79, 70, 229), 26), ("浅靛 A9A4E8", (169, 164, 232), 20),
                            ("灰 D8DBE4", (216, 219, 228), 12)]:
        cnt = (np.abs(chart - np.array(hexv)).max(axis=2) < tol).sum()
        tag = "OK" if cnt > 3000 else "⚠ 过少"
        print(f"\nP10 图表色 {name}: {cnt}px {tag}")
        if cnt <= 3000:
            bad.append(f"P10 图表色 {name} 仅 {cnt}px")

    # P13 截图区域非空白
    a = load(D / "slide-13.png")
    H, W, _ = a.shape
    for label, x0, x1, y0, y1 in [("左截图", 0.04, 0.50, 0.18, 0.68), ("右截图", 0.52, 0.98, 0.18, 0.83)]:
        r = a[int(y0 * H):int(y1 * H), int(x0 * W):int(x1 * W)]
        std = r.reshape(-1, 3).std(axis=0).mean()
        tag = "OK" if std > 12 else "⚠ 近似空白"
        print(f"P13 {label} 区域 std={std:.1f} {tag}")
        if std <= 12:
            bad.append(f"P13 {label} 近似空白 (std={std:.1f})")

    print(f"\n合计问题 {len(bad)} 条")
    for b in bad:
        print(" -", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
