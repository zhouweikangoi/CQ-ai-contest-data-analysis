# -*- coding: utf-8 -*-
"""生成赛题展示 PPT（15 页）。

【11-13 重设计】本脚本已与线上 15 页版本逐页对齐（文本集合一致），并作为
唯一真源使用：`python scripts/build_ppt.py` 可直接重生成线上文件。

改版依据 docs/答辩叙事_赛题对齐.md：
- 换掉两页"自嗨项"（混合 RAG → 并发与横向扩展；慢 SQL 治理 → 数据边界与安全）
- P4 首行证据并入 1467 题（赛题唯一客观分）
- P10 把"1467 题全量交付"从脚注提到台面，补左下空档
- 修正陈旧数字：单测 309/562 → 569；提示规则 27 条 → 17 条

改 PPT 的流程：改本脚本 → 重生成 → `scripts/check_ppt_layout.py` 自检 → 抽页核看。

所有数字均取自仓库实测，来源：
- backend/data/benchmark_results.json（金标准 45 题）
- backend/data/table_qa_results.json（非结构化 787 题）
- output/submission/*.json（结构化 680 题）
- backend/data/rag_index/chroma.sqlite3（索引条数）
- docs/作品运行结果.md / docs/技术文档_详细版.md

用法：python scripts/build_ppt.py [输出路径]
"""
from __future__ import annotations

import pathlib
import sys

from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Emu, Inches, Pt

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "ppt_assets"
OUT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "展示PPT_智能数据分析系统.pptx"

# ── 画布与调色板（BACKGROUND / PRIMARY / ACCENT 三角色，全篇复用）──
W, H, M = 13.333, 7.5, 0.6
INK = "0A1020"          # 深色底（封面/封底）
INK_SOFT = "16233A"
BG = "F7F8FB"           # 内容页底
CARD = "FFFFFF"
PRIMARY = "2E2A78"      # 深靛：标题与结构
PRIMARY_MD = "4F46E5"   # 靛：图形主体
PRIMARY_LT = "E7E7FB"   # 靛浅底
ACCENT = "A9691F"       # 琥珀金：每页唯一重点（大数字/关键值）
ACCENT_LT = "FBF2E4"
ACCENT_ON_DARK = "D9A75C"
TEXT = "111827"
MUTED = "6B7280"
RULE = "E3E6EC"
WHITE = "FFFFFF"
CJK = "微软雅黑"

PAGE = {"n": 0}


# ══════════════════════ 基础工具 ══════════════════════

def _font(run, size=None, color=None, bold=None, italic=None, name=CJK):
    f = run.font
    if size is not None:
        f.size = Pt(size)
    if color is not None:
        f.color.rgb = RGBColor.from_string(color)
    if bold is not None:
        f.bold = bold
    if italic is not None:
        f.italic = italic
    f.name = name
    # 中文字形走 ea 属性，否则 PowerPoint 会回落到默认宋体
    rPr = f._element
    ea = rPr.find(qn("a:ea"))
    if ea is None:
        ea = rPr.makeelement(qn("a:ea"), {})
        latin = rPr.find(qn("a:latin"))
        if latin is not None:
            latin.addnext(ea)
        else:
            rPr.append(ea)
    ea.set("typeface", name)


def tb(slide, x, y, w, h, runs, *, size=14, color=TEXT, bold=False, align="l",
       anchor="t", spacing=1.0, space_after=0, wrap=True, name=CJK, inline=False):
    """加文本框。runs 可为 str 或 [(文本, {覆盖属性}), ...]。

    inline=False：列表中每一项 = 一个段落（默认，多行文本）
    inline=True ：列表中每一项 = 同一段落内的一个 run（同行混排，如 大数字 + 单位）
    """
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = wrap
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
    items = runs if isinstance(runs, list) else [(runs, {})]
    items = [(it, {}) if isinstance(it, str) else it for it in items]
    for i, (text, ov) in enumerate(items):
        p = tf.paragraphs[0] if (i == 0 or inline) else tf.add_paragraph()
        p.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT, "j": PP_ALIGN.JUSTIFY}[
            ov.get("align", align)
        ]
        p.line_spacing = ov.get("spacing", spacing)
        if ov.get("space_after", space_after):
            p.space_after = Pt(ov.get("space_after", space_after))
        elif (not inline) and i < len(items) - 1:
            p.space_after = Pt(space_after)
        r = p.add_run()
        r.text = text
        _font(r, ov.get("size", size), ov.get("color", color), ov.get("bold", bold), ov.get("italic"), name)
    return box


def rect(slide, x, y, w, h, *, fill=CARD, line=None, lw=1.0, radius=None, shadow=False):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    s = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    if radius:
        s.adjustments[0] = radius
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = RGBColor.from_string(fill)
    else:
        s.fill.background()
    if line:
        s.line.color.rgb = RGBColor.from_string(line)
        s.line.width = Pt(lw)
    else:
        s.line.fill.background()
    if shadow:
        spPr = s._element.spPr
        old = spPr.find(qn("a:effectLst"))
        if old is not None:
            spPr.remove(old)
        spPr.append(parse_xml(
            '<a:effectLst xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<a:outerShdw blurRad="101600" dist="25400" dir="5400000" rotWithShape="0">'
            '<a:srgbClr val="0A1020"><a:alpha val="14000"/></a:srgbClr></a:outerShdw></a:effectLst>'
        ))
    s.text_frame.word_wrap = True
    return s


def hline(slide, x, y, w, color=RULE, lw=0.75):
    ln = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Emu(int(Pt(lw))))
    ln.fill.solid()
    ln.fill.fore_color.rgb = RGBColor.from_string(color)
    ln.line.fill.background()
    ln.shadow.inherit = False
    return ln


def vline(slide, x, y, h, color=RULE, lw=0.75):
    ln = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Emu(int(Pt(lw))), Inches(h))
    ln.fill.solid()
    ln.fill.fore_color.rgb = RGBColor.from_string(color)
    ln.line.fill.background()
    ln.shadow.inherit = False
    return ln


def arrow(slide, x, y, w, h, color=PRIMARY_LT):
    a = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(x), Inches(y), Inches(w), Inches(h))
    a.fill.solid()
    a.fill.fore_color.rgb = RGBColor.from_string(color)
    a.line.fill.background()
    a.shadow.inherit = False
    return a


def dot(slide, x, y, d=0.085, color=ACCENT):
    o = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    o.fill.solid()
    o.fill.fore_color.rgb = RGBColor.from_string(color)
    o.line.fill.background()
    o.shadow.inherit = False
    return o


def hide_label(series, idx):
    """关掉某个数据点的标签（段太薄时标签会压到相邻段上）。"""
    el = series.points[idx].data_label._get_or_add_dLbl()
    for child in list(el):
        if child.tag != qn("c:idx"):
            el.remove(child)
    el.append(parse_xml(f'<c:delete {nsdecls("c")} val="1"/>'))


def pic(slide, path, x, y, w=None, h=None, *, border=True, caption=None):
    """按原始比例放入 (x,y,w,h) 框内，居中；可选细边框与图注。"""
    iw, ih = Image.open(path).size
    ratio = iw / ih
    if w and h:
        if w / h > ratio:
            h2, w2 = h, h * ratio
        else:
            w2, h2 = w, w / ratio
    elif w:
        w2, h2 = w, w / ratio
    else:
        w2, h2 = h * ratio, h
    ox, oy = x + (w - w2) / 2 if w else x, y + (h - h2) / 2 if h else y
    p = slide.shapes.add_picture(str(path), Inches(ox), Inches(oy), Inches(w2), Inches(h2))
    if border:
        p.line.color.rgb = RGBColor.from_string(RULE)
        p.line.width = Pt(0.75)
    if caption:
        tb(slide, x, oy + h2 + 0.11, w, 0.28, caption, size=11, color=MUTED, align="c")
    return p


def page_base(slide, title, kicker=None):
    """内容页统一底：浅底、标题、叶脚、页码。"""
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(BG)
    y = 0.44
    if kicker:
        tb(slide, M, y, 10, 0.26, kicker, size=11.5, color=ACCENT, bold=True)
        y += 0.30
    tb(slide, M, y, 11.5, 0.55, title, size=27, color=PRIMARY, bold=True)
    PAGE["n"] += 1
    tb(slide, W - M - 2.6, 6.98, 2.6, 0.25,
       f"2026 重庆人工智能竞赛 · 赛题一　　 {PAGE['n']:02d}", size=9.5, color=MUTED, align="r")


def stat_row(slide, y, items, *, num_size=34, gap_rule=True, x=M, w=None, h=0.95,
             num_color=ACCENT, label_color=MUTED):
    """一排大数字 + 说明，用极细分隔线分栏（不用色条）。

    封面色底是深色，需传 num_color/label_color，否则默认的深色文字看不见。
    """
    w = w if w is not None else (W - 2 * M)
    n = len(items)
    cell = w / n
    for i, (num, unit, label) in enumerate(items):
        cx = x + i * cell
        runs = [(num, {"size": num_size, "color": num_color, "bold": True})]
        if unit:
            runs.append((unit, {"size": 13, "color": num_color, "bold": True}))
        tb(slide, cx, y, cell - 0.25, 0.66, runs, align="l", anchor="b", inline=True)
        tb(slide, cx, y + 0.62, cell - 0.25, 0.50, label, size=12.5, color=label_color,
           spacing=1.15)
        if gap_rule and i:
            vline(slide, cx - 0.16, y + 0.05, 0.95)


def kv_rows(slide, y, rows, *, x=M, w=None, label_w=2.5, row_h=None, gap=0.30,
            label_size=15, body_size=13):
    """容器化列表：左侧加粗小标题 + 右侧说明，行间用极细分隔线。"""
    w = w if w is not None else (W - 2 * M)
    cy = y
    for i, (k, v) in enumerate(rows):
        if i:
            hline(slide, x, cy - gap / 2 - 0.02, w)
        tb(slide, x, cy + 0.02, label_w, 0.32, k, size=label_size, color=PRIMARY, bold=True)
        tb(slide, x + label_w, cy, w - label_w, 0.62, v, size=body_size, color=TEXT, spacing=1.25)
        cy += (row_h or 0.92) + gap
    return cy


# ══════════════════════ 幻灯片 ══════════════════════

prs = Presentation()
prs.slide_width = Inches(W)
prs.slide_height = Inches(H)
prs.core_properties.title = "智能数据分析系统 · 展示 PPT"
prs.core_properties.author = "计科追梦人 · 周伟康 曹然军 陈亭宇 阳思宇"

# ── 1. 封面 ──────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
s.background.fill.solid()
s.background.fill.fore_color.rgb = RGBColor.from_string(INK)
rect(s, 8.4, 0, W - 8.4, H, fill=INK_SOFT)
tb(s, M, 1.30, 11.0, 0.3,
   "2026 重庆人工智能竞赛　·　中国移动「九天·梧桐」AI+数据创新赛道　·　赛题一",
   size=13.5, color=ACCENT_ON_DARK, bold=True)
tb(s, M, 1.78, 11.5, 1.15, "智能数据分析系统", size=52, color=WHITE, bold=True)
tb(s, M, 3.00, 11.5, 0.45, "用自然语言与数据对话 —— 提问即分析，秒出 SQL、图表与专业报告",
   size=19, color="C3CDDD")
stat_row(s, 4.05, [
    ("91.1", "%", "45 题金标准人工逐题裁决的逻辑正确率"),
    ("1467", " 题", "赛题 680 + 787 道全部交付"),
    ("133.7", " 万行", "三域 24 张表的真实数据规模"),
], num_size=32, num_color=ACCENT_ON_DARK, label_color="93A6C0")
tb(s, M, 5.95, 11.5, 0.9,
   [("2026 年 11 月", {"size": 14, "color": "DCE3EE", "bold": True}),
    ("参赛队：计科追梦人　｜　周伟康 · 曹然军 · 陈亭宇 · 阳思宇　｜　指导教师：吴勇、蒋春利", {"size": 12.5, "color": "8A9BB0"})],
   space_after=5)

# ── 2. 门槛与答案 ─────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "数据分析的三道门槛，与我们的答案", "问题与目标")
tb(s, M, 1.42, 5.4, 0.3, "现状：想拿一个数，先过三道关", size=13, color=MUTED, bold=True)
tb(s, 7.0, 1.42, 5.4, 0.3, "本系统：一次对话直达结论", size=13, color=ACCENT, bold=True)
vline(s, 6.45, 1.40, 4.55)
pairs = [
    ("门槛一 · 要会写 SQL", "业务同事看得到数据，却拿不到结果；等排期、等取数"),
    ("门槛二 · 要懂数据口径", "同一个「客户数」，存量列与明细求和是两个数，选错结论就反了"),
    ("门槛三 · 要会做分析", "查完数还得自己画图、算趋势、判异常、下结论"),
]
ans = [
    ("说人话就能查", "中文提问直出 SQL 与结果，附执行成功的 SQL 原文可核对"),
    ("口径内置在引擎里", "17 条分层提示规则约束分组粒度、时间锚点与 JOIN 取舍"),
    ("分析与报告自动跟上", "图表、决策报告、异常检测与趋势预测随查询一次给全"),
]
y = 1.85
for (k, v), (k2, v2) in zip(pairs, ans):
    tb(s, M, y, 5.4, 0.3, k, size=15, color=PRIMARY, bold=True)
    tb(s, M, y + 0.33, 5.4, 0.6, v, size=12.5, color=TEXT, spacing=1.3)
    tb(s, 7.0, y, 5.4, 0.3, k2, size=15, color=ACCENT, bold=True)
    tb(s, 7.0, y + 0.33, 5.4, 0.6, v2, size=12.5, color=TEXT, spacing=1.3)
    y += 1.42
rect(s, 0, 6.12, W, 0.62, fill=ACCENT_LT)
tb(s, M, 6.12, 11.5, 0.62, "目标：把「提问 → SQL → 结果 → 结论」整条链路压缩成一次对话。",
   size=14.5, color=ACCENT, bold=True, anchor="m")

# ── 3. 系统架构 ───────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "系统架构：一条提问要穿过六层", "方案总览")
layers = [
    ("交互层", ["Web 网页版（React 19）", "桌面悬浮球（Electron）"]),
    ("服务层", ["FastAPI 网关", "SSE 流式输出", "会话与权限", "双通道 LLM 自动降级"]),
    ("能力层", ["Text2SQL 引擎", "混合 RAG 检索", "决策报告生成", "自动数据建模", "表格智能问答"]),
    ("护栏层", ["安全校验链 S1→S2→S3", "执行预算 30s / 90s", "确定性 SQL 等价改写"]),
    ("数据层", ["SQLite 多域库（24 表 / 133.7 万行）", "本地向量与 BM25 索引", "Excel/CSV/MySQL/PG 接入"]),
    ("模型层", ["DeepSeek 主通道", "九天 / 焕新私有化通道（.env 一行切换）"]),
]
y, rh, gap = 1.45, 0.70, 0.155
for i, (name, chips) in enumerate(layers):
    cy = y + i * (rh + gap)
    lab = rect(s, M, cy, 1.65, rh, fill=PRIMARY_LT, radius=0.16)
    tb(s, M, cy, 1.65, rh, name, size=13, color=PRIMARY, bold=True, align="c", anchor="m")
    cw = (12.13 - 1.85) / len(chips)
    for j, c in enumerate(chips):
        cx = M + 1.85 + j * cw
        rect(s, cx, cy, cw - 0.16, rh, fill=CARD, line=RULE, radius=0.14)
        tb(s, cx, cy, cw - 0.16, rh, c, size=12, color=TEXT, align="c", anchor="m")
    if i < len(layers) - 1:
        arrow(s, M + 0.72, cy + rh + 0.012, 0.21, gap - 0.024, color="CDD3E4")
tb(s, M, 6.68, 12.13, 0.3,
   "单机即可完整运行：SQLite + 本地向量索引，无需额外数据库或中间件。", size=11.5, color=MUTED)

# ── 4. 赛题能力对照 ───────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "赛题要求 → 我们的实现 → 可验证证据", "能力对照")
rows = [
    ("结构化数据自然语言查询", "Text2SQL 引擎 ＋ 17 条规则 ＋ S1→S3 校验", "1467 题全量交付（唯一客观分）；680 条 SQL 零执行失败"),
    ("多数据源适配（≥ 3 类）", "SQLite / Excel / CSV / MySQL / PostgreSQL", "5 类 > 要求 3 类；MySQL 与 PostgreSQL 真机跑通"),
    ("结果呈现（表格 / 图表 / SQL）", "结果表 ＋ 自动图表 ＋ SQL 原文折叠展示", "6 组样例，随包提交逐条可核"),
    ("智能决策报告生成", "多维子查询拆解 ＋ 报告结构编排", "报告样例，随包提交可核"),
    ("自动数据建模与预测", "异常检测 / 趋势预测 / 季节性 / 回测", "统计量全部由 Python 计算，模型只做解读"),
    ("非结构化表格问答", "任务路由 ＋ 多步检索 ＋ 领域运算", "787 / 787 全量产出答案，45 题证据不足时明确拒答"),
]
hdr = ["赛题要求", "实现方式", "可验证证据"]
xs = [M, M + 3.30, M + 7.10]
ws = [3.15, 3.65, 5.03]
rect(s, M, 1.42, 12.13, 0.44, fill=PRIMARY)
for h_, x_, w_ in zip(hdr, xs, ws):
    tb(s, x_ + 0.14, 1.42, w_ - 0.2, 0.44, h_, size=12.5, color=WHITE, bold=True, anchor="m")
RH = 0.783
for i, r in enumerate(rows):
    ry = 1.86 + i * RH
    if i % 2 == 0:
        rect(s, M, ry, 12.13, RH, fill=CARD)
    hline(s, M, ry, 12.13)
    for j, (cell, x_, w_) in enumerate(zip(r, xs, ws)):
        tb(s, x_ + 0.14, ry, w_ - 0.22, RH, cell,
           size=12.5 if j == 0 else 12, color=PRIMARY if j == 0 else TEXT,
           bold=(j == 0), anchor="m", spacing=1.2)
hline(s, M, 1.86 + len(rows) * RH, 12.13)
tb(s, M, 6.60, 12.13, 0.3, "全部结果由系统实际运行产生，原始文件随作品包一并提交。", size=11.5, color=MUTED)

# ── 5. Text2SQL 引擎 ──────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "Text2SQL：把一句中文变成可执行、可复现的 SQL", "核心能力一")
steps = [
    ("① 表结构语义增强", "中文表名/字段说明 + 取值样例，让模型看懂业务含义"),
    ("② 值域注入", "枚举列的真实取值随提示词一起下发，避免编造分类值"),
    ("③ 17 条分层规则", "分组粒度、时间锚点、JOIN 取舍、输出列选择逐条约束"),
    ("④ 三层安全校验", "S1 正则预检 → S2 sqlparse → S3 EXPLAIN 试跑"),
    ("⑤ 定向修正重试", "按报错类型（无此列 / 语法错 / 0 行）回灌重生成"),
]
cw, gap = (12.13 - 4 * 0.14) / 5, 0.14
for i, (t, d) in enumerate(steps):
    cx = M + i * (cw + gap)
    rect(s, cx, 1.62, cw, 1.42, fill=CARD if i < 4 else ACCENT_LT, line=RULE, radius=0.10)
    tb(s, cx + 0.16, 1.76, cw - 0.32, 0.3, t, size=12.5, color=PRIMARY, bold=True)
    tb(s, cx + 0.16, 2.12, cw - 0.32, 0.85, d, size=11, color=TEXT, spacing=1.25)
rect(s, M, 3.42, 12.13, 1.02, fill=ACCENT_LT, radius=0.06)
tb(s, M + 0.24, 3.42, 11.6, 1.02,
   [("时间口径硬约束：", {"size": 13.5, "color": ACCENT, "bold": True}),
    ("相对时间一律锚定「数据快照基准日」或字段自身数据范围的最大值，禁止 date('now')。"
     "静态快照下 date('now') 会随运行日期漂移，同一问题换一天问就是另一个答案。",
     {"size": 12.5, "color": TEXT})],
   anchor="m", spacing=1.3, inline=True)
stat_row(s, 4.78, [
    ("0", " 处", "使用 date('now')：680 题全量巡检，时间锚点全部固化"),
    ("25", " 题", "全量重生成后结果与原版不同，逐题执行比对确认新版更准"),
    ("0", " 条", "慢 SQL 巡检复查中的执行超时"),
], num_size=33)

# ── 6. 并发与横向扩展 ─────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "同时用会怎样：压过，也扩过", "工程承载")
stat_row(s, 1.42, [
    ("496", " QPS", "单机 50 并发 /api/health（治理前 59）"),
    ("4.3", " ×", "慢请求对无关请求的 P95 放大（治理前 13.8×）"),
    ("1.42", " ×", "2 worker 对 1 worker 总吞吐（907 → 1285）"),
], num_size=31)
hline(s, M, 2.76, 12.13)

tb(s, M, 2.92, 5.95, 0.3, "多 worker 的难点不是开进程，是四处进程内状态",
   size=13, color=PRIMARY, bold=True)
states = [
    ("①", "上传进度", "POST 落在 A、进度查询落在 B → 进度条停在 waiting"),
    ("②", "表结构缓存", "各 worker 各自失效 → SQL 引用已被删除的列"),
    ("③", "值域缓存", "同上，值域提示过期 → 枚举值幻觉回潮"),
    ("④", "监控落库", "WAL 单写者，逐请求 commit → 加 worker 白加"),
]
yy = 3.34
for num, name, desc in states:
    tb(s, M, yy, 0.34, 0.3, num, size=12.5, color=ACCENT, bold=True)
    tb(s, M + 0.36, yy, 1.58, 0.3, name, size=12.5, color=PRIMARY, bold=True)
    tb(s, M + 1.98, yy, 3.95, 0.46, desc, size=11.5, color=TEXT, spacing=1.2)
    yy += 0.46

vline(s, 6.62, 2.92, 2.10)
tb(s, 6.95, 2.92, 5.80, 0.3, "解法：共享库存版本号，不引 Redis", size=13, color=ACCENT, bold=True)
sols = [
    "进程内状态外置到 SQLite（WAL ＋ busy_timeout），同机跨进程可见",
    "命中缓存前比对 epoch 版本号，1 秒节流；进度改存快照，SSE 改轮询",
    "不引 Redis：交付形态是「一个 zip 解压即用」，加 Redis 就破坏零依赖",
]
yy = 3.34
for t_ in sols:
    dot(s, 6.97, yy + 0.09, color=ACCENT)
    tb(s, 7.23, yy, 5.45, 0.42, t_, size=11.5, color=TEXT, spacing=1.2)
    yy += 0.60

rect(s, M, 5.24, 12.13, 0.98, fill=ACCENT_LT, radius=0.06)
tb(s, M + 0.24, 5.24, 11.60, 0.98,
   [("边界：", {"size": 13, "color": ACCENT, "bold": True}),
    ("单机已扩到多进程——WORKERS 默认 1，改一行环境变量即开；跨机器要 Redis ＋ 反向代理与 PostgreSQL，"
     "这层没做，也不声称做了。", {"size": 12, "color": TEXT})],
   anchor="m", spacing=1.28, inline=True)
tb(s, M, 6.44, 12.13, 0.3,
   "压测脚本随包提交可复现；绝对 QPS 随机器状态浮动，故报量级不报精确值。",
   size=11.5, color=MUTED)

# ── 7. 自动建模 ───────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "自动建模：数字全部由 Python 计算，模型只负责解读", "核心能力三")
kv_rows(s, 1.52, [
    ("异常检测", "z-score（2σ）与 IQR（1.0×）双规则，任一命中即标记；每个异常点都带 reason"
                "（偏离几个 σ / 超出哪个 IQR 区间），结论可逐点追溯。"),
    ("趋势与预测", "线性回归 ＋ 指数平滑；留出尾部 3 期做回测，给出 MAE / RMSE / MAPE，"
                 "并与「沿用训练段最后一个值」的朴素基线对比，回答「预测到底准不准」。"),
    ("季节检测", "对周期 [3, 4, 6, 12] 做强度分解（纯 numpy 实现），强度 ≥ 0.3 才判定存在季节性——"
               "阈值是我们的经验值，宁可漏判，也不把噪声说成周期。"),
    ("边界护栏", "横截面数据自动分流为分布分析，不硬套趋势与预测；无时间列时明确标注「趋势基于行序，仅供参考」；"
               "数据点不足时先尝试生成明细行 SQL，仍不足就如实报「数值不足」而不硬建模。"),
], label_w=2.1, row_h=0.80, gap=0.34)
tb(s, M, 6.22, 12.13, 0.55,
   [("这一层的幻觉面接近于零：", {"size": 13, "color": ACCENT, "bold": True}),
    ("所有统计量（含预测值与回测指标）均由 Python 计算，大模型只负责把它们翻译成人话。",
     {"size": 12.5, "color": TEXT})], spacing=1.3, inline=True)

# ── 8. 数据边界与安全 ─────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "数据能出去多少：三道闸门，一行配置", "To B 交付")
gates = [
    ("① 库不出本机", ["SQLite 文件、SQL 执行、聚合与图表", "全在本地完成，全量数据不出本机。"]),
    ("② 出网只带样本", ["问题文本、表结构，与最多 50 行结果样本", "（摘要/报告 30、问答 50、判型 5）。"]),
    ("③ 样本先脱敏", ["姓名 / 电话 / 证件 / 邮箱 / 卡号 / 地址", "掩码为 张*、138****1234；数值列原样"]),
]
cw3 = (12.13 - 2 * 0.30) / 3
for i, (t, d) in enumerate(gates):
    cx = M + i * (cw3 + 0.30)
    rect(s, cx, 1.44, cw3, 1.42, fill=CARD, line=RULE, radius=0.08)
    tb(s, cx + 0.22, 1.60, cw3 - 0.44, 0.3, t, size=13, color=ACCENT, bold=True)
    tb(s, cx + 0.22, 1.96, cw3 - 0.44, 0.80, d, size=11.5, color=TEXT, spacing=1.3, space_after=1)

tb(s, M, 3.06, 5.85, 0.3, "账号与权限：做了的", size=13, color=PRIMARY, bold=True)
done = [
    "注册 / 登录 / 登出，token 7 天，会话按用户隔离",
    "管理接口双控：本机回环放行；远程须带 X-Admin-Token，常量时间比对，未配置一律拒绝",
    "判断来源不信任 X-Forwarded-For，该头可伪造",
]
for t_, yy in zip(done, (3.48, 3.96, 4.68)):
    dot(s, M + 0.02, yy + 0.09, color=PRIMARY_MD)
    tb(s, M + 0.26, yy, 5.50, 0.46, t_, size=11.5, color=TEXT, spacing=1.22)

vline(s, 6.52, 3.06, 1.90)
tb(s, 6.85, 3.06, 5.85, 0.3, "没做的，如实说", size=13, color=MUTED, bold=True)
todo = [
    "RBAC 角色体系与行级数据权限",
    "独立审计流水（现在只能查会话与消息）",
    "SSO / 统一身份对接",
]
for t_, yy in zip(todo, (3.48, 3.96, 4.44)):
    dot(s, 6.87, yy + 0.09, color="B9BEC9")
    tb(s, 7.13, yy, 5.50, 0.3, t_, size=11.5, color=TEXT)

rect(s, M, 5.30, 12.13, 1.06, fill=ACCENT_LT, radius=0.06)
tb(s, M + 0.24, 5.42, 11.60, 0.34,
   [("要全程内网：", {"size": 13, "color": ACCENT, "bold": True}),
    ("LLM_PROVIDER 从 deepseek 切到 platform（焕新 / 九天私有化推理），改一行 .env，上层代码零改动。",
     {"size": 12, "color": TEXT})], inline=True)
tb(s, M + 0.24, 5.82, 11.60, 0.32,
   "这也是我们对「国产化」的答法——模型不是硬编码，是一个配置项。", size=11.5, color=TEXT)
tb(s, M, 6.50, 12.13, 0.3,
   "说准一句话：提示词里含表结构与值域样例，这部分会到模型侧——我们说「数据不出本机」，不说「数据不出域」。",
   size=11.5, color=MUTED)

# ── 9. 难点与取舍 ─────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "我们踩过的坑，与刻意做出的取舍", "工程难点")
kv_rows(s, 1.50, [
    ("评测口径互斥", "字面口径与语义口径无法兼得：口径 A 用存量快照列，口径 B 用明细求和，"
                 "同一道题会得到两个不同的数。我们的裁决是锚定题面用词与列名——官方样例 4/4 都是单表字面查询。"),
    ("LLM 方差 > 规则收益", "同一道题多次调用，结果并不稳定。堆补丁的收益会被方差吃掉，"
                        "因此语义回归层每题跑 2 次、两次都失败才判失败，prompt 改动后必须多轮采样对比。"),
    ("宽表多跳：能写难验", "几十列宽表要把列名拆成维度、转置再聚合。SQL 写得出来，但题面条件极端，"
                     "返回 0 行时无法区分「答案确实为空」和「写错了」。这类题整类记入拒答，不拿猜的数字凑满 787 道。"),
    ("相对时间：换了就说", "数据是静态快照，date('now') 随运行日期漂移，答案不可复现。用户给了日期就用用户的；"
                    "只说「最近/本月」才锚定数据基准日，并在答案上方披露基准——不静默换口径。"),
], label_w=2.6, row_h=0.86, gap=0.42)
tb(s, M, 6.28, 12.13, 0.5,
   [("这份清单也想说明：", {"size": 12.5, "color": ACCENT, "bold": True}),
    ("哪些能力是真的做出来了，哪些是明确知道做不到的。", {"size": 12.5, "color": TEXT})], spacing=1.3)

# ── 10. 评测结果 ──────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "评测结果", "实测数据")
tb(s, M, 1.30, 4.55, 0.72,
   [("91.1", {"size": 42, "color": ACCENT, "bold": True}),
    ("%", {"size": 22, "color": ACCENT, "bold": True})],
   anchor="b", inline=True)
tb(s, M, 2.10, 4.55, 0.30, "45 题金标准 · 逻辑正确（41 题，逐题人工裁决）", size=12, color=MUTED)
hline(s, M, 2.56, 4.55)
tb(s, M, 2.66, 1.55, 0.34,
   [("77.8", {"size": 22, "color": TEXT, "bold": True}),
    ("%", {"size": 12, "color": TEXT, "bold": True})], inline=True, anchor="b")
tb(s, M + 1.52, 2.72, 3.00, 0.3, "逐字完全匹配（35 / 45）", size=11.5, color=MUTED)
tb(s, M, 3.08, 1.55, 0.34,
   [("4", {"size": 22, "color": TEXT, "bold": True}),
    (" 题", {"size": 12, "color": TEXT, "bold": True})], inline=True, anchor="b")
tb(s, M + 1.52, 3.14, 3.00, 0.3, "未达一致，已逐题归因", size=11.5, color=MUTED)

# 赛题唯一的客观分项，从脚注提到台面
rect(s, M, 3.78, 4.55, 1.62, fill=ACCENT_LT, radius=0.06)
tb(s, M + 0.22, 3.86, 4.11, 0.44,
   [("1467", {"size": 26, "color": ACCENT, "bold": True}),
    (" 题", {"size": 13, "color": ACCENT, "bold": True})], inline=True, anchor="b")
tb(s, M + 0.22, 4.30, 4.11, 0.28, "全部交付 · 赛题唯一客观分项", size=12, color=ACCENT, bold=True)
tb(s, M + 0.22, 4.66, 4.11, 0.62,
   ["680 条 SQL 零执行失败 ＋ 787 道非结构化全量产出",
    "id 逐条校验：无缺失、无多余、无重复、无空值"],
   size=11, color=TEXT, spacing=1.25, space_after=2)
vline(s, 5.35, 1.40, 4.05)
cd = CategoryChartData()
cd.categories = ["简单（12 题）", "中等（15 题）", "困难（18 题）"]
cd.add_series("逐字完全匹配", (91.7, 80.0, 66.7))
cd.add_series("结果或行数一致", (0.0, 20.0, 16.7))
cd.add_series("未达一致", (8.3, 0.0, 16.7))
gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, Inches(5.60), Inches(1.35),
                        Inches(7.13), Inches(4.10), cd)
ch = gf.chart
ch.has_title = True
ch.chart_title.text_frame.text = "金标准 45 题按难度拆分（%）"
for r in ch.chart_title.text_frame.paragraphs[0].runs:
    _font(r, 12.5, PRIMARY, True)
ch.has_legend = True
ch.legend.position = XL_LEGEND_POSITION.BOTTOM
ch.legend.include_in_layout = False
ch.font.size = Pt(11)
ch.font.color.rgb = RGBColor.from_string(TEXT)
ch.font.name = CJK
for i, c in enumerate([PRIMARY_MD, "A9A4E8", "D8DBE4"]):
    plot = ch.plots[0]
    plot.series[i].format.fill.solid()
    plot.series[i].format.fill.fore_color.rgb = RGBColor.from_string(c)
plot = ch.plots[0]
plot.gap_width = 70
plot.has_data_labels = True
dl = plot.data_labels
dl.number_format = '0.0"%"'
dl.number_format_is_linked = False
dl.font.size = Pt(9.5)
dl.font.color.rgb = RGBColor.from_string(WHITE)
dl.font.name = CJK
dl.position = XL_LABEL_POSITION.CENTER
# 最浅那段（未达一致）底浅，白字看不清，单独换深灰
for _p in plot.series[2].points:
    _p.data_label.font.size = Pt(9)
    _p.data_label.font.color.rgb = RGBColor.from_string("4B5563")
    _p.data_label.font.name = CJK
# 简单列的「未达一致」只有 8.3%，段太薄；中等列该值为 0，标签会飘在柱顶 → 都隐藏
hide_label(plot.series[2], 0)
hide_label(plot.series[2], 1)
ch.value_axis.maximum_scale = 100.0
ch.value_axis.has_major_gridlines = True
ch.value_axis.major_gridlines.format.line.color.rgb = RGBColor.from_string(RULE)
ch.value_axis.major_gridlines.format.line.width = Pt(0.5)
ch.value_axis.tick_labels.font.size = Pt(10)
ch.category_axis.tick_labels.font.size = Pt(11)
tb(s, M, 6.05, 12.13, 0.80,
   [("口径说明：", {"size": 12, "color": ACCENT, "bold": True}),
    ("（本页为示例库清洗后口径：已停用 11 条含原题的示例）「逐字完全匹配」= 与参考答案 SQL 逐字等价；"
     "「结果或行数一致」= 结果集一致或行数一致，仅写法/个别值不同；"
     "787 题中 45 题在证据不足时输出「无法确定」而非编造答案。", {"size": 11.5, "color": TEXT})],
   spacing=1.3)

# ── 11. 多源接入与鲁棒性 ──────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "多数据源接入与脏数据加固", "工程鲁棒性")
tb(s, M, 1.45, 5.6, 0.3, "支持 5 类数据源（赛题要求 ≥ 3 类）", size=13.5, color=ACCENT, bold=True)
srcs = [("SQLite", "本地文件，开箱即用"), ("Excel", ".xlsx 多行表头自动合并"),
        ("CSV", "GBK / UTF-8 自动嗅探"), ("MySQL", "一次性迁移为本地只读快照"),
        ("PostgreSQL", "同上，避免线上直连风险")]
yy = 1.86
for name, desc in srcs:
    dot(s, M + 0.02, yy + 0.09)
    tb(s, M + 0.28, yy, 1.75, 0.3, name, size=13, color=PRIMARY, bold=True)
    tb(s, M + 2.05, yy + 0.015, 3.5, 0.3, desc, size=12, color=TEXT)
    yy += 0.42
vline(s, 6.30, 1.45, 3.60)
tb(s, 6.85, 1.45, 5.6, 0.3, "脏数据加固（都来自真实踩坑）", size=13.5, color=ACCENT, bold=True)
hard = [
    "两级表头：识别并合并多行表头，避免把标题行当成数据",
    "幽灵列：剔除空列与未命名列，避免 SQL 引用到不存在的字段",
    "编码判定：GBK 与 UTF-8 自动嗅探，中文表名不再乱码",
    "特殊列名：含空格、括号、点号时自动补双引号渲染",
    "超大表：先采样预览再执行，防止一次全表扫把界面拖死",
]
yy = 1.88
for h_ in hard:
    dot(s, 6.87, yy + 0.09, color="B9BEC9")
    tb(s, 7.13, yy, 5.6, 0.3, h_, size=12, color=TEXT)
    yy += 0.42
rect(s, M, 4.02, 12.13, 0.92, fill=ACCENT_LT, radius=0.06)
tb(s, M + 0.24, 4.02, 11.6, 0.92,
   [("一个具体案例：", {"size": 13, "color": ACCENT, "bold": True}),
    ("成绩域里存在名为「通用学术英语 1」的列，列名含空格与数字，未加双引号时 SQLite 直接报 "
     "near \"1\": syntax error。我们在字段渲染、提示规则、语法报错提示三处同时修好。",
     {"size": 12, "color": TEXT})], anchor="m", spacing=1.3, inline=True)
kv_rows(s, 5.18, [
    ("上传即用", "上传 Excel / CSV 后自动建库、抽取表结构与值域、生成该域的问答上下文，无需手工建模。"),
    ("自定义域", "新数据域与内置三域走同一套引擎，问答、报告、建模能力全部可复用。"),
], label_w=1.9, row_h=0.56, gap=0.28, body_size=12)

# ── 12. 工程质量 ──────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "工程质量与可靠性", "交付质量")
stat_row(s, 1.42, [
    ("569", " 个", ["后端单元测试通过（含 7 条多 worker 测试）", "另 26 个需真实 LLM 的用例跳过"]),
    ("11", " 轮", "对话流仿真全部通过：查询 / 追问 / 元问题 / 报告 / 建模 / 异常输入"),
    ("0", " 条", "注入与越权探测成功；只读白名单 + 语法校验 + dry-run 三层拦截"),
], num_size=32)
kv_rows(s, 3.05, [
    ("稳定性", "双通道大模型互备：主通道故障自动降级到备用推理服务，启动时校验备用通道参数是否齐全。"),
    ("可观测", "启动自检输出嵌入维度、索引条数、BM25 与重排模型状态；另有慢 SQL 巡检脚本与结果行列数指标。"),
    ("可复现", "同一问题的时间口径锚定数据快照基准日，不随运行日期漂移；提交 SQL 与答案文件随包提交，可逐条复核。"),
    ("安全与合规", "密钥只存 .env：开发 Key 不入库，包内仅附额度受限的评审 Key；打包排除数据库、上传目录与缓存，"
               "并校验交付物齐全。"),
], label_w=1.9, row_h=0.68, gap=0.30, body_size=12.5)

# ── 13. 系统界面 ──────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "系统界面", "产品形态")
pic(s, ASSETS / "01-home.png", M, 1.45, w=6.15, h=3.66)
tb(s, M, 5.28, 6.15, 1.05,
   [("Web 网页版", {"size": 13, "color": PRIMARY, "bold": True}),
    ("左侧对话式问答与快捷提问，右侧展示当前数据域的表清单与数据量；"
     "输入框支持表名 / 字段名 / 函数自动补全。", {"size": 11.5, "color": TEXT})],
   spacing=1.3, space_after=3)
pic(s, ASSETS / "shot-result-panel.png", 6.98, 1.45, w=5.75, h=4.78)
tb(s, 6.98, 6.29, 5.75, 0.6,
   "查询结果面板：结果行列概览、本域表清单、查询状态指标，以及可核对的 SQL 原文与自动图表。",
   size=11.5, color=MUTED, spacing=1.25)

# ── 14. 桌面悬浮球 ────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "桌面悬浮球：不开浏览器也能随时问数据", "产品形态")
# 左：球体 + 交互方式
rect(s, M, 1.45, 3.35, 2.05, fill=PRIMARY_LT, radius=0.08)
pic(s, ASSETS / "shot-floating-ball.png", M + 0.30, 1.60, w=1.15, h=1.15, border=False)
tb(s, M + 1.58, 1.70, 1.65, 1.7,
   [("收起态", {"size": 13, "color": PRIMARY, "bold": True}),
    ("68px 小球常驻桌面，置顶显示、不占任务栏；点一下即展开面板。",
     {"size": 10.5, "color": TEXT})],
   spacing=1.3, space_after=4)
tb(s, M, 3.66, 3.35, 2.9,
   [("怎么唤起", {"size": 13, "color": ACCENT, "bold": True}),
    ("· 双击 一键启动_悬浮球.bat（自动先起后端）", {"size": 11, "color": TEXT}),
    ("· 全局快捷键 Ctrl+Alt+Space 呼出 / 隐藏", {"size": 11, "color": TEXT}),
    ("· 托盘图标右键：打开网页版 / 退出项目", {"size": 11, "color": TEXT}),
    ("· 按住小球可拖动位置，位置自动记忆", {"size": 11, "color": TEXT})],
   spacing=1.4, space_after=7)
# 中：展开面板截图
pic(s, ASSETS / "shot-floating-panel.png", 4.15, 1.45, w=3.02, h=4.80)
tb(s, 4.15, 6.34, 3.02, 0.55, "展开态：面板内直接问答（真实运行截图）",
   size=11, color=MUTED, align="c", spacing=1.2)
# 右：与网页版的关系
vline(s, 7.48, 1.48, 4.78)
tb(s, 7.78, 1.45, 4.95, 4.85,
   [("面板里有什么", {"size": 13, "color": PRIMARY, "bold": True}),
    ("结果表格 · 自动饼图 · SQL 原文 · 全屏查看 · 导出 —— 与网页版同一套能力。",
     {"size": 11.5, "color": TEXT}),
    ("和网页版什么关系", {"size": 13, "color": PRIMARY, "bold": True}),
    ("两者是同一个前端与同一个后端：悬浮球把 /api 请求转发到本机 8000 端口，"
     "因此数据域、会话与查询结果完全一致，唯一区别是不必打开浏览器。",
     {"size": 11.5, "color": TEXT}),
    ("后端没起来会怎样", {"size": 13, "color": PRIMARY, "bold": True}),
    ("悬浮球等待 25 秒仍连不上后端时，会显示一页启动指引（含命令与重试按钮），"
     "而不是空白界面。", {"size": 11.5, "color": TEXT}),
    ("Windows 桌面形态", {"size": 13, "color": PRIMARY, "bold": True}),
    ("随包提供免安装版（win-unpacked，双击即用）与 NSIS 安装包两种形态。",
     {"size": 11.5, "color": TEXT})],
   spacing=1.32, space_after=5)

# ── 15. 封底 ─────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
s.background.fill.solid()
s.background.fill.fore_color.rgb = RGBColor.from_string(INK)
tb(s, M, 2.05, 11.5, 0.9, "可运行 · 可复现 · 有边界意识", size=42, color=WHITE, bold=True)
tb(s, M, 3.15, 11.5, 0.85,
   "系统在单机上完整可跑；所有指标均来自实际运行并随包提交原始结果；"
   "做不到的部分，我们也写清楚了。", size=16, color="C3CDDD", spacing=1.35)
hline(s, M, 4.35, 4.2, color="2A3B58")
tb(s, M, 4.62, 11.5, 0.9,
   [("2026 年 11 月", {"size": 15, "color": "DCE3EE", "bold": True}),
    ("参赛队：计科追梦人　｜　周伟康 · 曹然军 · 陈亭宇 · 阳思宇　｜　指导教师：吴勇、蒋春利", {"size": 12.5, "color": "8A9BB0"})],
   space_after=6)
tb(s, M, 6.55, 11.5, 0.3, "2026 重庆人工智能竞赛 · 中国移动「九天·梧桐」AI+数据创新赛道 · 赛题一",
   size=11.5, color="6E8098")

OUT.parent.mkdir(parents=True, exist_ok=True)
prs.save(str(OUT))
print(f"已生成：{OUT}  共 {len(prs.slides._sldIdLst)} 页")
