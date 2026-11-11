# -*- coding: utf-8 -*-
"""生成技术文档所需的两张图：业务流程图、技术架构图。

关键约束：图片按 Word 中的最终宽度（15.5cm = 6.1in）1:1 出图，
字号即最终字号（7.6~8.5pt），避免插入文档后被缩放成 5pt 看不清。
脚本内置「文字必须装进方框」的自动校验，溢出会直接报错。

输出：docs/figures/fig1_business_flow.png、fig2_architecture.png
用法：python scripts/make_doc_figures.py
"""
from __future__ import annotations

import pathlib

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei"]
plt.rcParams["axes.unicode_minus"] = False

FIG_W_IN = 6.1                     # = 15.5cm，与 Word 中插入宽度一致
OUT = pathlib.Path(__file__).resolve().parent.parent / "docs" / "figures"
OUT.mkdir(parents=True, exist_ok=True)

INK = "#1F2937"
PRIMARY = "#2E2A78"
PRIMARY_MD = "#4F46E5"
PRIMARY_LT = "#E7E7FB"
ACCENT = "#A9691F"
ACCENT_LT = "#FBF2E4"
LINE = "#B9BEC9"
GRAY = "#6B7280"

_renderer = None
PROBLEMS: list[str] = []


def _measure(text: str, pt: float, fig) -> tuple[float, float]:
    """返回文本在给定字号下的 (宽, 高)，单位英寸。"""
    t = fig.text(0, 0, text, fontsize=pt)
    bb = t.get_window_extent(renderer=_renderer)
    t.remove()
    return bb.width / fig.dpi, bb.height / fig.dpi


def box(ax, fig, x, y, w, h, text, *, fc="white", ec=PRIMARY, tc=INK, size=8,
        radius=0.02, bold=False, lw=1.0, fig_w_in=FIG_W_IN):
    """画方框并写入文字；文字装不下时记录为问题（不静默溢出）。"""
    ux = fig_w_in / 100.0          # x 方向：图单位 → 英寸
    lines = text.split("\n")
    maxw = max(_measure(ln, size, fig)[0] for ln in lines)
    lh = _measure("汉字Ag", size, fig)[1]
    total_h = lh * len(lines) * 1.35
    if maxw > w * ux - 0.04:
        PROBLEMS.append(f"横向溢出 {maxw:.3f}in > 可用 {w * ux - 0.04:.3f}in："
                        f"「{lines[0][:26]}…」（{size}pt）")
    if total_h > h * ux - 0.02:
        PROBLEMS.append(f"纵向溢出 {total_h:.3f}in > 可用 {h * ux - 0.02:.3f}in："
                        f"「{lines[0][:26]}…」（{size}pt, {len(lines)} 行）")
    ax.add_patch(FancyBboxPatch((x, y), w, h,
                                boxstyle=f"round,pad=0,rounding_size={radius}",
                                facecolor=fc, edgecolor=ec, linewidth=lw, zorder=2))
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", color=tc,
            fontsize=size, zorder=3, fontweight="bold" if bold else "normal",
            linespacing=1.35)


def arrow(ax, p1, p2, color=LINE, lw=1.1, style="-|>", ls="-"):
    ax.add_patch(FancyArrowPatch(p1, p2, arrowstyle=style, mutation_scale=9,
                                 color=color, linewidth=lw, linestyle=ls,
                                 shrinkA=1.2, shrinkB=1.2, zorder=1))


def new_fig(h_in):
    global _renderer
    fig, ax = plt.subplots(figsize=(FIG_W_IN, h_in), dpi=400)
    fig.canvas.draw()
    _renderer = fig.canvas.get_renderer()
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")
    fig.subplots_adjust(left=0, right=1, top=1, bottom=0)   # 画布=设计宽度，无额外边距
    return fig, ax


# ══════════════════════════ 图 1：业务流程图 ══════════════════════════
fig, ax = new_fig(5.4)

box(ax, fig, 2, 89.5, 30, 8.5, "用户提问\n（中文自然语言）",
    fc=PRIMARY, ec=PRIMARY, tc="white", bold=True, size=8.5)
box(ax, fig, 35, 89.5, 30, 8.5, "选择数据域 / 上传数据\n（金融·医疗·通信·自定义）",
    fc=PRIMARY_LT, ec=PRIMARY_MD, size=7.8)
box(ax, fig, 68, 89.5, 30, 8.5, "网页版 / 桌面悬浮球\n（React 19 · Electron）",
    fc="white", ec=PRIMARY, size=7.8)
arrow(ax, (32, 93.7), (35, 93.7))
arrow(ax, (65, 93.7), (68, 93.7))

box(ax, fig, 12, 77, 76, 8.5,
    "意图路由与元问题门控\n数据域守卫 → 是否数据分析类问题 → SQL / 表格 / 报告建模 分流",
    fc=ACCENT_LT, ec=ACCENT, bold=True, size=7.8)
arrow(ax, (83, 89.5), (83, 85.5))
arrow(ax, (83, 85.5), (50, 85.5))

box(ax, fig, 2, 60, 30, 12,
    "① 结构化查询（Text2SQL）\n表结构语义增强 → 值域注入\n→ 27 条提示规则 → 生成 SQL",
    fc="white", ec=PRIMARY_MD, size=7.6)
box(ax, fig, 35, 60, 30, 12,
    "② 非结构化表格问答\n表格路由 → 多步检索 / 领域运算\n→ 混合 RAG 召回相似题",
    fc="white", ec=PRIMARY_MD, size=7.6)
box(ax, fig, 68, 60, 30, 12,
    "③ 元问题与报告建模\n能力说明 / FAQ → 决策报告编排\n→ 异常检测与趋势预测",
    fc="white", ec=PRIMARY_MD, size=7.6)
arrow(ax, (20, 77), (17, 72))
arrow(ax, (50, 77), (50, 72))
arrow(ax, (80, 77), (83, 72))

box(ax, fig, 2, 46, 96, 10,
    "安全护栏：S1 正则预检 → S2 sqlparse 语法校验 → S3 EXPLAIN dry-run\n"
    "执行预算 30s / 90s ｜ 确定性 SQL 等价改写 ｜ 回答层四条不变量",
    fc="#F3F4F6", ec=GRAY, bold=True, size=7.6)
for x0 in (17, 50, 83):
    arrow(ax, (x0, 60), (x0, 56))

box(ax, fig, 2, 33, 58, 8.5, "SQLite 多域库执行\n24 张表 / 133.7 万行 · 只读连接",
    fc="white", ec=PRIMARY, size=7.6)
box(ax, fig, 64, 33, 34, 8.5, "结果校验\n行数 / 列数 / 空结果判定", fc="white", ec=PRIMARY, size=7.6)
arrow(ax, (60, 37.2), (64, 37.2))
arrow(ax, (44, 46), (36, 41.5))

box(ax, fig, 2, 16.5, 96, 10,
    "结果呈现：结果表格 ｜ 自动图表 ｜ SQL 原文可核对\n"
    "通俗化文字解读 ｜ AI 推理链路（4 步可追溯）",
    fc=ACCENT_LT, ec=ACCENT, bold=True, size=8.2)
arrow(ax, (81, 33), (81, 26.5))

box(ax, fig, 2, 3.5, 96, 8,
    "回答层不变量：① 结果被截断必告知  ② 有结果必有解读\n"
    "③ 字段口径模糊必提醒  ④ 单值结果直接作答",
    fc="white", ec=LINE, size=7.6)
arrow(ax, (50, 16.5), (50, 11.5))

fig.savefig(OUT / "fig1_business_flow.png", facecolor="white")
plt.close(fig)
print("已生成 fig1_business_flow.png")

# ══════════════════════════ 图 2：技术架构图 ══════════════════════════
fig, ax = new_fig(4.8)

layers = [
    ("交互层", ["Web 网页版\n(React 19)", "桌面悬浮球\n(Electron)"], PRIMARY_LT, GRAY, 87),
    ("服务层", ["FastAPI 网关", "SSE 流式输出", "会话与权限", "双通道 LLM\n自动降级"], "white", PRIMARY_MD, 74),
    ("能力层", ["Text2SQL\n引擎", "混合 RAG\n检索", "决策报告\n生成", "自动数据\n建模", "表格智能\n问答"], "white", PRIMARY_MD, 61),
    ("护栏层", ["安全校验链\nS1→S2→S3", "执行预算\n30s / 90s", "确定性 SQL\n等价改写", "回答层\n四条不变量"], "#F3F4F6", GRAY, 48),
    ("数据层", ["SQLite 多域库\n24 表 / 133.7 万行", "向量索引 + BM25\n（本地）", "Excel / CSV /\nMySQL / PostgreSQL"], "white", PRIMARY_MD, 35),
    ("模型层", ["DeepSeek 主通道", "平台推理备用通道\n（故障自动降级）"], ACCENT_LT, ACCENT, 22),
]
LH = 8.0
for i, (name, chips, fc, ec, y) in enumerate(layers):
    box(ax, fig, 1.5, y, 14, LH, name, fc=PRIMARY, ec=PRIMARY, tc="white", bold=True, size=8.5)
    n = len(chips)
    cw = (97 - 16.5) / n
    for j, c in enumerate(chips):
        cx = 16.5 + j * cw
        box(ax, fig, cx, y, cw - 1.0, LH, c, fc=fc, ec=ec, size=7.6)
    if i < len(layers) - 1:
        ny = layers[i + 1][4] + LH
        arrow(ax, (8.5, y), (8.5, ny), color=PRIMARY_MD, lw=1.0)
        arrow(ax, (55, y), (55, ny), color=LINE, lw=0.8, ls=(0, (3, 3)))

ax.text(1.5, 18, "单机即可完整运行：SQLite + 本地向量索引，无需额外数据库或中间件；\n"
                 "接口密钥只存 .env，不入库、不进提交包。",
        fontsize=7.0, color=GRAY, va="top", linespacing=1.4)

fig.savefig(OUT / "fig2_architecture.png", facecolor="white")
plt.close(fig)
print("已生成 fig2_architecture.png")

# ══════════════════════════ 校验 ══════════════════════════
from PIL import Image

for f in ("fig1_business_flow.png", "fig2_architecture.png"):
    im = Image.open(OUT / f)
    w_in = im.size[0] / 400
    print(f"  {f} {im.size} → 画布宽 {w_in:.2f}in，放入 15.5cm 时 {im.size[0] / (15.5 / 2.54):.0f} dpi"
          + ("  ⚠ 超出设计宽度（有内容溢出画布）" if w_in > FIG_W_IN + 0.05 else ""))

if PROBLEMS:
    print("\n❌ 文字溢出问题：")
    for p in PROBLEMS:
        print("  -", p)
    raise SystemExit(1)
print("\n✅ 所有文字均装进方框，无溢出")
