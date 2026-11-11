# -*- coding: utf-8 -*-
"""把作品封面图底部的「团队名称/团队成员（请填写…）」占位行去掉，换成中性说明。

背景：赛事要求隐去团队信息，而封面图里留着"（请填写团队名称）"这类占位——
留空像没做完，填上又违反隐去要求。这里做非破坏性处理：
输入 docs/作品封面.png → 输出 docs/作品封面_匿名.png（原图不动）。

做法：对整个文字带按行做背景插值（封面是平滑渐变深底，插值后无痕迹），
再以原图的文字颜色与字高重写一行说明。

用法：python scripts/anonymize_cover.py [输入] [输出]
"""
from __future__ import annotations

import pathlib
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "作品封面.png"
DST = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "docs" / "作品封面_匿名.png"

# 要抹掉的文字带（含上下留白），以及原图这两行的文字颜色
BAND_Y0, BAND_Y1 = 1232, 1338
TEXT_COLOR = (176, 188, 202)
LABEL_X = 152
NOTE = "（按赛事要求隐去团队名称与成员信息）"
FONT_PATH = "C:/Windows/Fonts/msyh.ttc"


def repair_band(a: np.ndarray) -> np.ndarray:
    """对文字带逐行做水平背景插值。

    阈值取得比较低（中位亮度 +8）并在水平方向膨胀 3px：
    只擦"明显是文字"的像素会把抗锯齿边缘留下，形成一层淡淡的字影。
    """
    out = a.copy()
    for y in range(BAND_Y0, BAND_Y1 + 1):
        row = out[y]
        lum = row.mean(axis=1)
        med = np.median(lum)
        mask = lum > med + 8
        if not mask.any():
            continue
        # 水平膨胀，吃掉字符边缘的过渡像素
        grown = mask.copy()
        for k in range(1, 4):
            grown[k:] |= mask[:-k]
            grown[:-k] |= mask[k:]
        mask = grown
        if mask.all():
            continue
        idx = np.arange(row.shape[0])
        for ch in range(3):
            vals = row[:, ch].astype(float)
            vals[mask] = np.interp(idx[mask], idx[~mask], vals[~mask])
            row[:, ch] = np.clip(vals, 0, 255).astype(np.uint8)
        out[y] = row
    return out


def pick_size(draw, target_h: int) -> ImageFont.FreeTypeFont:
    """选一个使汉字墨迹高度接近 target_h 的字号。"""
    best, best_err = None, 1e9
    probe = Image.new("L", (10, 10))
    for size in range(24, 56):
        f = ImageFont.truetype(FONT_PATH, size)
        d = ImageDraw.Draw(probe)
        bbox = d.textbbox((0, 0), "团队名称", font=f)
        h = bbox[3] - bbox[1]
        err = abs(h - target_h)
        if err < best_err:
            best, best_err = f, err
    return best


def main() -> int:
    if not SRC.exists():
        print(f"❌ 输入不存在：{SRC}")
        return 1
    im = Image.open(SRC).convert("RGB")
    a = np.asarray(im).astype(np.uint8)
    before = a[BAND_Y0:BAND_Y1 + 1].copy()

    a = repair_band(a)
    im2 = Image.fromarray(a)
    draw = ImageDraw.Draw(im2)

    # 原图两行文字高约 37px，用同字高渲染说明
    font = pick_size(draw, 37)
    bbox = draw.textbbox((0, 0), NOTE, font=font)
    h = bbox[3] - bbox[1]
    center_y = (1243 + 1327) // 2
    y = center_y - h // 2 - bbox[1]
    draw.text((LABEL_X, y), NOTE, font=font, fill=TEXT_COLOR)

    im2.save(DST)
    diff = int((np.abs(a[BAND_Y0:BAND_Y1 + 1].astype(int) - before.astype(int)) > 12).any(axis=2).sum())
    print(f"输入 {SRC.name} ({im.size})")
    print(f"已抹掉文字带 y{BAND_Y0}~{BAND_Y1}，重写说明于 (x={LABEL_X}, y={y})，字号 {font.size}")
    print(f"该带内被改动的像素：{diff}")
    print(f"输出 {DST}  ({DST.stat().st_size/1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
