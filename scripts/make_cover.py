"""生成作品封面：AI 背景 + 程序化中文排版（深藏青 + 琥珀金品牌色）

用法: python scripts/make_cover.py
产物: docs/作品封面.png
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
BG_PATH = ROOT / "docs" / "figures" / "cover_bg.jpg"
OUT_PATH = ROOT / "docs" / "作品封面.png"

W, H = 2560, 1440
L = 150

NAVY = (11, 22, 34)
GOLD = (200, 145, 47)
GOLD_LIGHT = (226, 176, 92)
WHITE = (255, 255, 255)
GRAY = (176, 188, 202)
GRAY_DIM = (140, 154, 170)

FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_REG = r"C:\Windows\Fonts\msyh.ttc"
FONT_LIGHT = r"C:\Windows\Fonts\msyhl.ttc"


def font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def fix_artifacts(img: Image.Image) -> Image.Image:
    """消除生成图的竖向接缝与右下角水印：用重度模糊层做局部修补。"""
    blurred = img.filter(ImageFilter.GaussianBlur(60))

    # 1) 竖向接缝：在左侧暗部找列间差异最大的位置
    gray = img.convert("L")
    px = gray.load()
    step = 4
    best_x, best_d = 0, 0.0
    for x in range(40, int(W * 0.75), step):
        d = sum(abs(px[x, y] - px[x - step, y]) for y in range(0, H, 8)) / (H / 8)
        if d > best_d:
            best_d, best_x = d, x
    if best_d > 2.5:
        band = 90
        mask = Image.new("L", (W, H), 0)
        md = ImageDraw.Draw(mask)
        md.rectangle([best_x - band, 0, best_x + band, H], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(band // 2))
        img = Image.composite(blurred, img, mask)

    # 2) 右下角水印：先把水印区填成周边均值再模糊，避免模糊层把水印亮度带回来
    wx0, wy0 = int(W * 0.80), int(H * 0.87)
    wx1, wy1 = W, H
    pad = 60
    ring = img.crop((max(0, wx0 - pad), max(0, wy0 - pad), min(W, wx1 + pad), min(H, wy1 + pad)))
    rp = ring.load()
    acc = [0, 0, 0]
    n = 0
    for y in range(ring.height):
        for x in range(ring.width):
            if wx0 - pad + x < wx0 or wx0 - pad + x > wx1 or wy0 - pad + y < wy0 or wy0 - pad + y > wy1:
                c = rp[x, y]
                acc[0] += c[0]; acc[1] += c[1]; acc[2] += c[2]; n += 1
    mean = tuple(v // max(n, 1) for v in acc)
    filled = img.copy()
    ImageDraw.Draw(filled).rounded_rectangle([wx0, wy0, wx1, wy1], radius=24, fill=mean)
    blurred = filled.filter(ImageFilter.GaussianBlur(70))

    mask = Image.new("L", (W, H), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([wx0, wy0, wx1, wy1], radius=24, fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(26))
    img = Image.composite(blurred, img, mask)
    return img


def left_shade(img: Image.Image) -> Image.Image:
    """左半加一层由深到透的遮罩，保证文字对比度。"""
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for x in range(0, int(W * 0.72)):
        a = int(215 * (1 - x / (W * 0.72)) ** 1.5)
        sd.line([(x, 0), (x, H)], fill=(*NAVY, a))
    return Image.alpha_composite(img.convert("RGBA"), shade)


def logo_mark(d: ImageDraw.ImageDraw, x: int, y: int, s: int) -> None:
    d.rounded_rectangle([x, y, x + s, y + s], radius=int(s * 0.24), fill=GOLD)
    bw = max(3, s // 12)
    bars = [(0.22, 0.42), (0.42, 0.62), (0.62, 0.30)]
    for i, (bx, bh) in enumerate(bars):
        left = x + s * (0.20 + i * 0.22)
        d.rounded_rectangle(
            [left, y + s * (0.78 - bh), left + s * 0.13, y + s * 0.78],
            radius=bw, fill=WHITE,
        )


def build() -> None:
    img = Image.open(BG_PATH).convert("RGB").resize((W, H), Image.LANCZOS)
    img = fix_artifacts(img)
    canvas = left_shade(img)
    d = ImageDraw.Draw(canvas)

    f_kicker = font(FONT_BOLD, 33)
    f_title = font(FONT_BOLD, 128)
    f_sub = font(FONT_LIGHT, 44)
    f_label = font(FONT_BOLD, 29)
    f_desc = font(FONT_REG, 20)
    f_foot = font(FONT_REG, 29)

    logo_mark(d, L, 104, 82)

    d.text((L + 106, 122), "AI-POWERED DATA ANALYTICS", font=font(FONT_BOLD, 27), fill=GOLD_LIGHT)
    d.text((L + 106, 158), "自然语言驱动的数据分析引擎",
           font=font(FONT_REG, 22), fill=GRAY_DIM)

    d.text((L, 232), "2026 第二届重庆市 AI 大模型创新应用大赛", font=f_kicker, fill=GOLD)
    d.text((L, 282), "中国移动「九天·梧桐」AI+数据创新赛道 · 赛题一", font=f_kicker, fill=GOLD)

    d.text((L, 372), "智能数据分析系统", font=f_title, fill=WHITE)
    d.text((L, 556), "对话即分析 —— 一句话直达 SQL、图表与决策报告",
           font=f_sub, fill=GRAY)

    d.line([(L, 655), (1240, 655)], fill=(*GOLD, 150), width=2)

    caps = [
        ("对话式 Text2SQL", ["自然语言直出 SQL", "秒级返回结果与图表"]),
        ("RAG 混合检索", ["向量 + BM25 双路召回", "重排精排，题库精准匹配"]),
        ("Agent 决策报告", ["自动拆解多子问题", "输出多维决策报告"]),
        ("自动数据建模", ["异常检测 · 趋势预测", "季节性分解，通俗化解读"]),
    ]
    for i, (label, lines) in enumerate(caps):
        x = L + i * 280
        d.line([(x, 770), (x + 46, 770)], fill=GOLD, width=4)
        d.text((x, 800), label, font=f_label, fill=GOLD_LIGHT)
        for j, ln in enumerate(lines):
            d.text((x, 848 + j * 32), ln, font=f_desc, fill=GRAY_DIM)

    d.ellipse([L, 1006, L + 9, 1015], fill=GOLD)
    d.text((L + 24, 1000),
           "多数据源接入 · 多轮对话 · SQL 三层安全校验 · 执行超时保护 · 性能监控",
           font=font(FONT_REG, 22), fill=GRAY_DIM)

    d.text((L, 1246), "团队名称：【请填写团队名称】", font=f_foot, fill=GRAY)
    d.text((L, 1290), "团队成员：【请填写成员姓名】", font=f_foot, fill=GRAY)
    d.text((L + 560, 1290), "日期：2026 年 9 月", font=f_foot, fill=GRAY)

    canvas.convert("RGB").save(OUT_PATH, "PNG")
    print(f"saved: {OUT_PATH}  ({canvas.width}x{canvas.height})")


if __name__ == "__main__":
    build()