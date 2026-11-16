# -*- coding: utf-8 -*-
"""生成 PPT 用的动态演示图（GIF，放映时自动循环播放）。

产出（写入 ppt_assets/）：
- motion_pipeline.gif  一次提问穿过 6 个环节（动线页）
- motion_arch.gif      请求自上而下穿过 6 层架构（架构页）

设计约束：
- 背景色与幻灯片底色一致（F7F8FB），贴上去无缝；
- 全部平面色，无渐变，GIF 调色板量化后不出现色带；
- 3 倍超采样后缩小，边线与文字不发虚；
- 帧数控制在 41 帧内，单图 < 800 KB。

用法：python scripts/make_ppt_motion.py
"""
from __future__ import annotations

import math
import pathlib

from PIL import Image, ImageDraw, ImageFont

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "ppt_assets"
ASSETS.mkdir(exist_ok=True)

S = 3  # 超采样倍数
BG = "F7F8FB"
CARD = "FFFFFF"
DIM = "EDEFF5"
RULE = "DCE0E9"
PRIMARY = "2E2A78"
PRIMARY_MD = "4F46E5"
PRIMARY_LT = "E7E7FB"
ACCENT = "A9691F"
TEXT = "111827"
MUTED = "6B7280"
MUTED_LT = "8A93A6"

FONT_B = "C:/Windows/Fonts/msyhbd.ttc"
FONT_R = "C:/Windows/Fonts/msyh.ttc"


def c(h: str):
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a: str, b: str, t: float):
    t = max(0.0, min(1.0, t))
    ca, cb = c(a), c(b)
    return tuple(round(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))


def font(size: int, bold: bool = False):
    return ImageFont.truetype(FONT_B if bold else FONT_R, size * S)


def canvas(w: int, h: int):
    im = Image.new("RGB", (w * S, h * S), c(BG))
    return im, ImageDraw.Draw(im)


def rr(d, box, radius, fill=None, outline=None, width=1):
    d.rounded_rectangle([v * S for v in box], radius=radius * S,
                        fill=fill, outline=outline, width=max(1, int(width * S)))


def text(d, xy, s, f, fill):
    d.text((xy[0] * S, xy[1] * S), s, font=f, fill=fill, anchor="mm")


def glow(im, x, y, r, color=PRIMARY_MD, strength=90):
    ov = Image.new("RGBA", im.size, (0, 0, 0, 0))
    dd = ImageDraw.Draw(ov)
    cr, cg, cb = c(color)
    for i in range(9, 0, -1):
        k = i / 9
        rad = r * k * S
        a = int(strength * (1 - k) ** 1.7)
        if a <= 1:
            continue
        dd.ellipse([x * S - rad, y * S - rad, x * S + rad, y * S + rad],
                   fill=(cr, cg, cb, a))
    return Image.alpha_composite(im.convert("RGBA"), ov).convert("RGB")


# ══════════════════════ 图 1：端到端动线 ══════════════════════

W1, H1 = 1400, 216
NODE_W, NODE_H, GAP, M1 = 206, 112, 21, 29
NODE_Y = 34
RAIL_Y = 184

STAGES = [
    ("01", "提问", "一句中文"),
    ("02", "理解", "表结构 + 值域"),
    ("03", "生成", "大模型写 SQL"),
    ("04", "校验", "S1 → S2 → S3"),
    ("05", "执行", "SQLite 本地"),
    ("06", "交付", "表格 · 图表 · 报告"),
]
CENTERS = [M1 + NODE_W / 2 + i * (NODE_W + GAP) for i in range(len(STAGES))]


def draw_pipeline(dot_x, done=0.0):
    im, d = canvas(W1, H1)
    d.line([(34 * S, RAIL_Y * S), ((W1 - 34) * S, RAIL_Y * S)], fill=c(RULE), width=2 * S)
    if dot_x is not None:
        d.line([(34 * S, RAIL_Y * S), (dot_x * S, RAIL_Y * S)], fill=c(PRIMARY_MD), width=2 * S)

    for i, (num, name, subs) in enumerate(STAGES):
        cx = CENTERS[i]
        prog = 0.0 if dot_x is None else max(0.0, min(1.0, (dot_x - (cx - 58)) / 76))
        left = cx - NODE_W / 2
        rr(d, (left, NODE_Y, left + NODE_W, NODE_Y + NODE_H), radius=9,
           fill=c(CARD), outline=mix(RULE, PRIMARY_MD, prog), width=1.2 + 1.1 * prog)
        # 完成度色条：贴着底边生长
        if prog > 0:
            bh, inset = 2.5, 7
            rr(d, (left + inset, NODE_Y + NODE_H - bh - 1,
                   left + inset + (NODE_W - 2 * inset) * prog, NODE_Y + NODE_H - 1),
               radius=1.25, fill=mix(PRIMARY_LT, ACCENT, prog))
        # 轨道短竖线
        d.line([(cx * S, (NODE_Y + NODE_H) * S), (cx * S, RAIL_Y * S)],
               fill=mix(RULE, PRIMARY_MD, prog), width=2 * S)
        # 序号圆点
        cy = NODE_Y + 22
        rr(d, (cx - 15, cy - 11, cx + 15, cy + 11), radius=11,
           fill=mix(DIM, PRIMARY_MD, prog))
        text(d, (cx, cy), num, font(11, True), mix(MUTED_LT, CARD, prog))
        text(d, (cx, NODE_Y + 50), name, font(26, True), c(PRIMARY))
        text(d, (cx, NODE_Y + 84), subs, font(15), c(MUTED))

    if dot_x is not None:
        im = glow(im, dot_x, RAIL_Y, 24, PRIMARY_MD, 95)
        d = ImageDraw.Draw(im)
        d.ellipse([(dot_x - 6.5) * S, (RAIL_Y - 6.5) * S,
                   (dot_x + 6.5) * S, (RAIL_Y + 6.5) * S],
                  fill=(255, 255, 255), outline=c(PRIMARY_MD), width=3 * S)

    if done > 0:  # 终点对勾（自绘，避免字体缺字变成方框）
        bx, by, r = W1 - 34, RAIL_Y, 15
        rr(d, (bx - r, by - r, bx + r, by + r), radius=r, fill=mix(BG, ACCENT, done))
        lw = max(2, int(2.4 * S * done))
        d.line([((bx - 6.5) * S, by * S), ((bx - 1.5) * S, (by + 5) * S),
                ((bx + 6.5) * S, (by - 5.5) * S)], fill=mix(BG, CARD, done), width=lw,
               joint="curve")
    return im


def build_pipeline():
    n = 20
    frames, durs = [], []
    for f in range(n + 1):
        t = f / n
        x = 26 + (W1 - 52) * (0.5 - 0.5 * math.cos(math.pi * t))  # 缓入缓出
        frames.append(draw_pipeline(x))
        durs.append(80)
    for k in range(1, 6):
        frames.append(draw_pipeline(W1 - 34, k / 5))
        durs.append(70)
    for _ in range(14):
        frames.append(draw_pipeline(W1 - 34, 1.0))
        durs.append(80)
    return frames, durs


# ══════════════════════ 图 2：六层架构 ══════════════════════

W2, H2 = 1400, 580
LAY_H, LAY_GAP, TOP = 72, 12, 26
X0, LAY_W = 46, 1328
RAIL_X = 20
LAB_W = 118
CHIP_W, CHIP_H, CHIP_GAP = 150, 44, 10

LAYERS = [
    ("交互层", ["Web 网页版", "桌面悬浮球"], "用户只面对一个输入框"),
    ("服务层", ["FastAPI", "SSE 流式", "双通道降级"], "一个网关管流式、会话与降级"),
    ("能力层", ["Text2SQL", "混合检索", "决策报告", "自动建模", "表格问答"], "五种引擎共用一套上下文"),
    ("护栏层", ["S1→S2→S3 校验", "执行预算", "只读白名单"], "坏 SQL 进不了库"),
    ("数据层", ["SQLite 24 表", "本地向量 + BM25", "5 类数据源"], "单机零依赖，解压即用"),
    ("模型层", ["DeepSeek 主通道", "九天 / 焕新私有化"], "一行 .env 换模型"),
]


def layer_y(i: int):
    return TOP + i * (LAY_H + LAY_GAP)


def draw_arch(dot_y, caption=0.0):
    im, d = canvas(W2, H2)
    y_top = layer_y(0) + LAY_H / 2
    y_bot = layer_y(len(LAYERS) - 1) + LAY_H / 2
    d.line([(RAIL_X * S, y_top * S), (RAIL_X * S, y_bot * S)], fill=c(RULE), width=2 * S)
    for i, (name, chips, note) in enumerate(LAYERS):
        y = layer_y(i)
        prog = 0.0 if dot_y is None else max(0.0, min(1.0, (dot_y - (y + 20)) / 42))
        # 轨道接线
        d.line([(RAIL_X * S, (y + LAY_H / 2) * S), ((X0) * S, (y + LAY_H / 2) * S)],
               fill=mix(RULE, ACCENT, prog), width=2 * S)
        # 行容器
        rr(d, (X0, y, X0 + LAY_W, y + LAY_H), radius=8,
           fill=mix(CARD, "F2F3FD", prog), outline=mix("E8EAF1", "C9C7F2", prog), width=1.1)
        # 层名
        rr(d, (X0 + 12, y + 12, X0 + 12 + LAB_W, y + LAY_H - 12), radius=6,
           fill=mix(PRIMARY_LT, PRIMARY, prog))
        text(d, (X0 + 12 + LAB_W / 2, y + LAY_H / 2), name, font(18, True),
             mix(PRIMARY, CARD, prog))
        # 组成
        cx0 = X0 + LAB_W + 32
        for j, ch in enumerate(chips):
            cx = cx0 + j * (CHIP_W + CHIP_GAP)
            rr(d, (cx, y + (LAY_H - CHIP_H) / 2, cx + CHIP_W, y + (LAY_H + CHIP_H) / 2),
               radius=6, fill=mix("F4F5F9", CARD, prog),
               outline=mix("E2E5ED", "AEACEC", prog), width=1.1)
            text(d, (cx + CHIP_W / 2, y + LAY_H / 2), ch, font(13),
                 mix(MUTED, PRIMARY, prog * 0.9))
        # 一句话作用（右对齐）
        fs = font(12, True)
        tw = d.textlength(note, font=fs) / S
        d.text(((X0 + LAY_W - 14 - tw) * S, (y + LAY_H / 2) * S), note, font=fs,
               fill=mix("C3C9D6", MUTED, prog), anchor="lm")

    if dot_y is not None:
        px = RAIL_X
        im = glow(im, px, dot_y, 26, ACCENT, 100)
        d = ImageDraw.Draw(im)
        d.ellipse([(px - 6) * S, (dot_y - 6) * S, (px + 6) * S, (dot_y + 6) * S],
                  fill=(255, 255, 255), outline=c(ACCENT), width=3 * S)

    if caption > 0:
        text(d, (W2 / 2, H2 - 22), "自上而下：用户的每一句话，都要穿过这六层",
             font(12, True), mix(BG, MUTED_LT, caption))
    return im


def build_arch():
    n = 20
    frames, durs = [], []
    y0 = layer_y(0) + LAY_H / 2
    y1 = layer_y(len(LAYERS) - 1) + LAY_H / 2
    for f in range(n + 1):
        y = y0 + (y1 - y0) * (f / n)
        frames.append(draw_arch(y))
        durs.append(75)
    for k in range(1, 5):
        frames.append(draw_arch(y1, k / 4))
        durs.append(70)
    for _ in range(13):
        frames.append(draw_arch(y1, 1.0))
        durs.append(80)
    return frames, durs


def save(frames, durs, out: pathlib.Path):
    small = [f.resize((f.width // S, f.height // S), Image.LANCZOS) for f in frames]
    pal = [f.convert("P", palette=Image.ADAPTIVE, colors=192) for f in small]
    pal[0].save(out, save_all=True, append_images=pal[1:], duration=durs,
                loop=0, optimize=True, disposal=1)
    print(f"{out.name}  {len(pal)} 帧  {out.stat().st_size / 1024:.0f} KB")


if __name__ == "__main__":
    f1, d1 = build_pipeline()
    save(f1, d1, ASSETS / "motion_pipeline.gif")
    f2, d2 = build_arch()
    save(f2, d2, ASSETS / "motion_arch.gif")
    f1[len(f1) - 8].resize((W1, H1), Image.LANCZOS).save(ASSETS / "_preview_pipeline.png")
    f2[len(f2) - 8].resize((W2, H2), Image.LANCZOS).save(ASSETS / "_preview_arch.png")
