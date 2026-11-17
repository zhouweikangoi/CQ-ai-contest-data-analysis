# -*- coding: utf-8 -*-
"""生成赛题展示 PPT（15 页）。

【11-17 重设计 v2】本脚本是线上 pptx 的唯一真源：
    python scripts/build_ppt.py                 # 生成到 docs/展示PPT_智能数据分析系统.pptx
    python scripts/build_ppt.py out.pptx        # 生成到指定路径

v2 相对 v1 的改动（依据用户反馈「字太多、数据图太少、没有过渡、缺动态演示」）：
1. 文案减半：正文由 20~40 字压到 10~18 字，每页只保留一个论点 + 一个视觉主体；
2. 数据图翻倍：金标准难度堆叠柱、题库路由堆叠条、并发 P95 隔离柱、真实月度异常折线；
3. 过渡动画：每页写入 <p:transition>（淡入，0.5s），放映时翻页不再硬切；
4. 动态演示：两张 GIF（端到端动线、六层架构穿透），由 scripts/make_ppt_motion.py 生成，
   放映时自动循环播放；
5. 每页写演讲备注（slide.notes），与 docs/答辩口播稿.md 一一对应。

所有数字均取自仓库实测，来源：
- backend/data/benchmark_results.json（金标准 45 题）
- backend/data/table_qa_results.json（非结构化 787 题）
- docs/并发与性能.md（压测原始表）
- backend/data/finance.db（月度成交额，用于异常检测图）
- docs/作品运行结果.md / docs/技术文档_详细版.md
"""
from __future__ import annotations

import pathlib
import sys

from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml import parse_xml
from pptx.oxml.ns import nsdecls, qn
from pptx.util import Emu, Inches, Pt

ROOT = pathlib.Path(__file__).resolve().parent.parent
ASSETS = ROOT / "ppt_assets"
OUT = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "展示PPT_智能数据分析系统.pptx"

# ── 画布与调色板 ──
W, H, M = 13.333, 7.5, 0.62
CW = W - 2 * M                       # 内容宽 12.093
INK = "0A1020"
INK_SOFT = "16233A"
BG = "F7F8FB"
CARD = "FFFFFF"
PRIMARY = "2E2A78"
PRIMARY_MD = "4F46E5"
PRIMARY_LT = "E7E7FB"
ACCENT = "A9691F"
ACCENT_LT = "FBF2E4"
ACCENT_ON_DARK = "D9A75C"
TEXT = "111827"
MUTED = "6B7280"
RULE = "E3E6EC"
WHITE = "FFFFFF"
CJK = "微软雅黑"

PAGE = {"n": 0}
TOTAL = 20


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
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = wrap
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
    items = runs if isinstance(runs, list) else [(runs, {})]
    items = [(it, {}) if isinstance(it, str) else it for it in items]
    for i, (text, ov) in enumerate(items):
        p = tf.paragraphs[0] if (i == 0 or inline) else tf.add_paragraph()
        p.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT,
                       "j": PP_ALIGN.JUSTIFY}[ov.get("align", align)]
        p.line_spacing = ov.get("spacing", spacing)
        if ov.get("space_after", space_after):
            p.space_after = Pt(ov.get("space_after", space_after))
        elif (not inline) and i < len(items) - 1:
            p.space_after = Pt(space_after)
        r = p.add_run()
        r.text = text
        _font(r, ov.get("size", size), ov.get("color", color), ov.get("bold", bold),
              ov.get("italic"), ov.get("name", name))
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
            '<a:outerShdw blurRad="101600" dist="20320" dir="5400000" rotWithShape="0">'
            '<a:srgbClr val="0A1020"><a:alpha val="12000"/></a:srgbClr></a:outerShdw></a:effectLst>'
        ))
    s.text_frame.word_wrap = True
    return s


def code_block(slide, x, y, w, h, lines, *, size=8.0, pad=0.18):
    """深色代码块。lines = [(文本, 颜色[, 字体[, 字号]])]，逐行照录，不做任何改写。

    中文行单独给字号：等宽英文 7.4pt 在投影上尚可，同样点数的雅黑会明显偏小，
    注释又是整页唯一的「模型自己写的理由」，不能读不清。
    """
    rect(slide, x, y, w, h, fill=INK_SOFT, radius=0.04)
    runs = []
    for item in lines:
        t, c = item[0], item[1]
        f = item[2] if len(item) > 2 else "Consolas"
        sz = item[3] if len(item) > 3 else size
        runs.append((t, {"size": sz, "color": c, "name": f}))
    tb(slide, x + pad, y + 0.12, w - 2 * pad, h - 0.24, runs,
       spacing=1.30, space_after=1.0)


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


def dot(slide, x, y, d=0.085, color=ACCENT):
    o = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    o.fill.solid()
    o.fill.fore_color.rgb = RGBColor.from_string(color)
    o.line.fill.background()
    o.shadow.inherit = False
    return o


def pic(slide, path, x, y, w=None, h=None, *, border=False, caption=None, cap_color=MUTED,
        crop_bottom=0.0):
    iw, ih = Image.open(path).size
    ratio = iw / ih
    if crop_bottom:
        # 录屏 GIF 底部常带大片空白，裁掉后同宽下内容更大
        ratio = iw / (ih * (1 - crop_bottom))
    if w and h:
        if w / h > ratio:
            h2, w2 = h, h * ratio
        else:
            w2, h2 = w, w / ratio
    elif w:
        w2, h2 = w, w / ratio
    else:
        w2, h2 = h * ratio, h
    ox, oy = (x + (w - w2) / 2 if w else x), (y + (h - h2) / 2 if h else y)
    p = slide.shapes.add_picture(str(path), Inches(ox), Inches(oy), Inches(w2), Inches(h2))
    if crop_bottom:
        p.crop_bottom = crop_bottom
    if border:
        p.line.color.rgb = RGBColor.from_string(RULE)
        p.line.width = Pt(0.75)
    if caption:
        tb(slide, x, oy + h2 + 0.12, w, 0.28, caption, size=11, color=cap_color, align="c")
    return p


def page_base(slide, title, kicker=None):
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = RGBColor.from_string(BG)
    n = len(prs.slides._sldIdLst)   # 按物理页码编号，封面算第 1 页
    # 顶部进度条：细到几乎注意不到，但翻页时能感到在推进
    hline(slide, 0, 0, W, RULE, lw=1.6)
    hline(slide, 0, 0, W * n / TOTAL, PRIMARY_MD, lw=1.6)
    y = 0.46
    if kicker:
        tb(slide, M, y, 9.0, 0.26, kicker, size=11, color=ACCENT, bold=True)
        y += 0.30
    tb(slide, M, y, CW - 0.4, 0.58, title, size=30, color=PRIMARY, bold=True)
    tb(slide, W - M - 3.1, 7.02, 3.1, 0.24,
       f"2026 重庆人工智能竞赛 · 赛题一　　{n:02d} / {TOTAL}", size=9, color=MUTED, align="r")
    return n


def set_transition(slide, kind="fade", speed="med"):
    """写入幻灯片切换动画（淡入）。CT_Slide 顺序：cSld → clrMapOvr → transition → timing。"""
    sld = slide._element
    for e in sld.findall(qn("p:transition")):
        sld.remove(e)
    el = parse_xml(f'<p:transition {nsdecls("p")} spd="{speed}" advClick="1"><p:{kind}/></p:transition>')
    anchor = sld.find(qn("p:clrMapOvr"))
    if anchor is None:
        anchor = sld.find(qn("p:cSld"))
    anchor.addnext(el)


def notes(slide, text):
    slide.notes_slide.notes_text_frame.text = text.strip()


# ── 常用版式件 ──

def kpi_row(slide, y, items, *, num_size=40, x=M, w=None, num_color=ACCENT,
            label_color=MUTED, rule=True, h=1.05):
    w = w if w is not None else CW
    cell = w / len(items)
    for i, (num, unit, label) in enumerate(items):
        cx = x + i * cell
        runs = [(num, {"size": num_size, "color": num_color, "bold": True})]
        if unit:
            runs.append((unit, {"size": num_size * 0.38, "color": num_color, "bold": True}))
        tb(slide, cx, y, cell - 0.20, num_size / 60.0, runs, inline=True, anchor="b")
        tb(slide, cx, y + num_size / 60.0 + 0.06, cell - 0.24, h - num_size / 60.0,
           label, size=11.5, color=label_color, spacing=1.2)
        if rule and i:
            vline(slide, cx - 0.18, y + 0.06, h - 0.2)


def num_card(slide, x, y, w, h, idx, title, body, *, body_size=11.5, fill=CARD):
    rect(slide, x, y, w, h, fill=fill, line=RULE, radius=0.055, shadow=False)
    tb(slide, x + 0.26, y + 0.20, 0.6, 0.3, idx, size=11, color=ACCENT, bold=True)
    tb(slide, x + 0.26, y + 0.50, w - 0.52, 0.34, title, size=15.5, color=PRIMARY, bold=True)
    tb(slide, x + 0.26, y + 0.94, w - 0.52, h - 1.10, body, size=body_size, color=TEXT, spacing=1.32)


def footer(slide, text, y=6.78, color=MUTED, size=10.5):
    tb(slide, M, y, CW, 0.28, text, size=size, color=color)


# ── 图表通用样式 ──

def _axis_style(ax, *, size=10, grid=False):
    ax.has_major_gridlines = grid
    if grid:
        ax.major_gridlines.format.line.color.rgb = RGBColor.from_string(RULE)
        ax.major_gridlines.format.line.width = Pt(0.5)
    ax.format.line.color.rgb = RGBColor.from_string(RULE)
    ax.tick_labels.font.size = Pt(size)
    ax.tick_labels.font.name = CJK
    ax.tick_labels.font.color.rgb = RGBColor.from_string(MUTED)


def hide_label(series, idx):
    el = series.points[idx].data_label._get_or_add_dLbl()
    for child in list(el):
        if child.tag != qn("c:idx"):
            el.remove(child)
    el.append(parse_xml(f'<c:delete {nsdecls("c")} val="1"/>'))


def chart_title(slide, x, y, w, text, sub=None):
    tb(slide, x, y, w, 0.28, text, size=12.5, color=PRIMARY, bold=True)
    if sub:
        tb(slide, x, y + 0.26, w, 0.24, sub, size=10, color=MUTED)


# ══════════════════════ 幻灯片 ══════════════════════

prs = Presentation()
prs.slide_width = Inches(W)
# ── P1 封面 ───────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
s.background.fill.solid()
s.background.fill.fore_color.rgb = RGBColor.from_string(INK)
rect(s, 8.55, 0, W - 8.55, H, fill=INK_SOFT)
tb(s, M, 1.42, 8.0, 0.3,
   "2026 重庆人工智能竞赛　·　中国移动「九天·梧桐」AI+数据创新赛道　·　赛题一",
   size=12.5, color=ACCENT_ON_DARK, bold=True)
tb(s, M, 1.92, 11.6, 1.05, "智能数据分析系统", size=54, color=WHITE, bold=True)
tb(s, M, 3.12, 11.6, 0.42, "一句话问数据，四秒出结论", size=22, color="C3CDDD")
kpi_row(s, 4.16, [
    ("91.1", "%", "45 题金标准人工裁决的逻辑正确率"),
    ("1467", " 题", "赛题 680 + 787 道全部交付"),
    ("496", " QPS", "单机 50 并发实测吞吐"),
], num_size=38, w=11.3, num_color=ACCENT_ON_DARK, label_color="8FA1BA")
tb(s, M, 6.10, 8.0, 0.32,
   [("2026 年 11 月", {"size": 13.5, "color": "DCE3EE", "bold": True})], space_after=5)
tb(s, M, 6.46, 8.0, 0.3,
   "计科追梦人　｜　周伟康 · 曹然军 · 陈亭宇 · 阳思宇　｜　指导教师：吴勇、蒋春利",
   size=11.5, color="8A9BB0")
notes(s, "开场不念团队名单。一句话：我们把「提问→SQL→结果→结论」压成了一次对话，"
         "今天是拿实跑的数据来说它成立。")
set_transition(s, "fade")

# ── P2 端到端动线（动态图） ───────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "一句中文，四秒，一份结论", "引子 · 端到端演示")
# 真实录屏：1600×900 浏览器实录，未剪辑（scripts/capture-demo.mjs 产出）
gw = 7.52
pic(s, ASSETS / "motion_ask.gif", M, 1.50, w=gw)
tb(s, M, 1.50 + gw / 1.776 + 0.10, gw, 0.26,
   "网页端实录 · 提问 → 生成 SQL → 出图", size=10, color=MUTED, align="c")

pts = [
    ("01", "不用会写 SQL", "中文说就行；生成的 SQL 原文折叠在结果下方，可逐字核对。"),
    ("02", "不用懂数据口径", "17 条规则把分组粒度、时间锚点、JOIN 取舍写死在引擎里。"),
    ("03", "不用再做分析", "表格、图表、结论、报告随一次查询给全。"),
]
x0, cw_s = 8.32, 4.42
yy = 1.56
for idx, t_, d_ in pts:
    tb(s, x0, yy, 0.42, 0.28, idx, size=11, color=ACCENT, bold=True)
    tb(s, x0 + 0.44, yy - 0.02, cw_s - 0.44, 0.30, t_, size=14.5, color=PRIMARY, bold=True)
    tb(s, x0 + 0.44, yy + 0.34, cw_s - 0.44, 0.78, d_, size=11.5, color=TEXT, spacing=1.32)
    yy += 1.62
footer(s, "单次问答 4.0–4.7 秒（5 并发实测），大部分时间花在大模型 API 的网络往返上。", y=6.42)
notes(s, "这段是网页端录屏。指一下左半边，只说三个「不用」。"
         "被问为什么 4 秒：瓶颈在 LLM API 往返，不在本地。")
set_transition(s, "fade")

# ── P3 三个真问题（问题驱动开篇） ───────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "真正难的，是这三个问题", "① 问题 · ② 难点")
problems = [
    ("01", "表太多，找不到", "787 道题散在几百张表里。用户说不清要哪张，"
     "系统得自己认出「这是哪道题、该读哪张表」。", "难在：认错表就全错，且 silent。"),
    ("02", "同一个问题，答案会变", "「最近」「高风险」换个说法、换个日子，SQL 和数就漂了。",
     "难在：口径不锚定，今天对明天错。"),
    ("03", "数据不许出域", "To B 客户要实时查最新数据，又不允许把库搬走；"
     "还要能换成国产模型。", "难在：不能搬、不能慢、不能锁死一家。"),
]
cw3p = (CW - 2 * 0.26) / 3
for i, (idx, title, body, hard) in enumerate(problems):
    x = M + i * (cw3p + 0.26)
    rect(s, x, 1.56, cw3p, 4.36, fill=CARD, line=RULE, radius=0.05)
    tb(s, x + 0.30, 1.80, 0.7, 0.34, idx, size=20, color=ACCENT, bold=True)
    tb(s, x + 0.30, 2.28, cw3p - 0.60, 0.40, title, size=17, color=PRIMARY, bold=True)
    hline(s, x + 0.30, 2.82, cw3p - 0.60, color=RULE)
    tb(s, x + 0.30, 2.98, cw3p - 0.60, 1.90, body, size=11.5, color=TEXT, spacing=1.38)
    rect(s, x + 0.22, 5.12, cw3p - 0.44, 0.62, fill=ACCENT_LT, radius=0.04)
    tb(s, x + 0.38, 5.12, cw3p - 0.76, 0.62, hard, size=10.5, color=ACCENT,
       spacing=1.25, anchor="m")
rect(s, M, 6.10, CW, 0.52, fill=INK_SOFT, radius=0.04)
tb(s, M + 0.28, 6.10, CW - 0.56, 0.52,
   [("我们的做法　", {"size": 11.5, "color": ACCENT_ON_DARK, "bold": True}),
    ("先认题再读表 · 用规则把口径写死 · 只读直连一行不搬 · 模型底座一行可换",
     {"size": 11.5, "color": "DCE3EE"})], anchor="m", spacing=1.25, inline=True)
notes(s, "这页回答「你们到底在解决什么问题」，三个问题也是一个比一个难。\n"
         "第一题认表：787 道题散在几百张表里，认错表后面全错，而且错得静悄悄。\n"
         "第二题口径：同一个问题换个说法、换个日子，答案就漂——这是不可复现。\n"
         "第三题边界：客户不许搬数据，还要能换国产模型。\n"
         "下面深色条是这一路的解法预告，先不讲，后面逐条展开。")
set_transition(s, "fade")

# ── P4 赛题要求对照 ───────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "六项要求，六个可核的数字", "③ 方法 · 逐条对照")
items = [
    ("结构化数据自然语言查询", "680 / 680", "680 条 SQL 零执行失败"),
    ("多数据源适配（≥ 3 类）", "5 类", "MySQL 与 PostgreSQL 真机跑通"),
    ("结果呈现：表格 / 图表 / SQL", "3 形态", "三者同屏，可逐条复核"),
    ("智能决策报告生成", "4 段", "拆 2–4 个子问题，各查一次数"),
    ("自动建模与预测", "4 件套", "统计量全部由 Python 计算"),
    ("非结构化表格问答", "787 / 787", "45 题证据不足时明确拒答"),
]
cw2, ch2 = (CW - 2 * 0.24) / 3, 2.10
for i, (req, num, ev) in enumerate(items):
    col, row = i % 3, i // 3
    x = M + col * (cw2 + 0.24)
    y = 1.56 + row * (ch2 + 0.22)
    rect(s, x, y, cw2, ch2, fill=CARD, line=RULE, radius=0.05)
    tb(s, x + 0.28, y + 0.24, cw2 - 0.56, 0.28, req, size=11.5, color=MUTED)
    tb(s, x + 0.28, y + 0.62, cw2 - 0.56, 0.62, num, size=30, color=ACCENT, bold=True)
    tb(s, x + 0.28, y + 1.34, cw2 - 0.56, 0.52, ev, size=11.5, color=TEXT, spacing=1.3)
footer(s, "结果文件随作品包提交，id 逐条校验：无缺失、无多余、无重复、无空值。")
notes(s, "六格一排念三个就够（结构化 680、多源 5 类、787 全量），其余留给评委自己看。")
set_transition(s, "fade")

# ── P5 Text2SQL 五步 ──────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "一句中文变 SQL，中间五步", "④ 技术 1/10 · Text2SQL")
steps = [
    ("①", "语义增强", "中文表名 + 真实取值样例"),
    ("②", "值域注入", "枚举实际取值随提示下发"),
    ("③", "17 条规则", "分组粒度 · 时间锚点 · JOIN"),
    ("④", "三层校验", "正则 → 解析 → 试跑"),
    ("⑤", "定向重试", "按报错类型回灌重生成"),
]
cw5, gap5 = (CW - 4 * 0.16) / 5, 0.16
for i, (num, t_, d_) in enumerate(steps):
    x = M + i * (cw5 + gap5)
    rect(s, x, 1.58, cw5, 1.64, fill=CARD, line=RULE, radius=0.06)
    tb(s, x + 0.22, 1.76, 0.5, 0.3, num, size=15, color=ACCENT, bold=True)
    tb(s, x + 0.22, 2.10, cw5 - 0.44, 0.34, t_, size=15, color=PRIMARY, bold=True)
    tb(s, x + 0.22, 2.52, cw5 - 0.44, 0.62, d_, size=10.5, color=TEXT, spacing=1.3)

rect(s, M, 3.44, CW, 1.12, fill=ACCENT_LT, radius=0.05)
tb(s, M + 0.30, 3.44, CW - 0.6, 1.12,
   [("时间口径是硬约束：", {"size": 13.5, "color": ACCENT, "bold": True}),
    ("用户给了日期就用用户的；只说「最近 / 本月」才锚定数据基准日，并在答案上方披露基准，不静默换口径。",
     {"size": 12.5, "color": TEXT})],
   anchor="m", spacing=1.3, inline=True)
kpi_row(s, 5.02, [
    ("17", " 条", "分层提示规则：分组粒度、时间锚点、\nJOIN 取舍、输出列选择"),
    ("3", " 层", "正则预检 → 语法解析 → EXPLAIN 试跑"),
    ("0", " 处", "680 题全量巡检，没有一处残留 date('now')"),
], num_size=38)
footer(s, "同一问题换一天问，答案必须一模一样——这是可复现的底线。", y=6.62)
notes(s, "五步不用逐条念。抓两处：值域注入（防枚举幻觉）、时间口径（防不可复现）。")
set_transition(s, "fade")

# ── 检索底座：四条通道，四把尺子 ────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "检索是底座，不是功能", "④ 技术 2/10 · 检索")
tb(s, M, 1.26, CW, 0.26,
   "四个地方都在回答同一个问题——「有没有人问过差不多的话」。共用一条管道，"
   "阈值却不在同一把尺子上。", size=11.5, color=MUTED)

# 三段管道
bw, gap = 3.60, 0.646
stages = [
    ("① 余弦召回", "bge-m3 · 1024 维 · 多召 5 倍候选"),
    ("② 混合融合", "jieba + BM25 · RRF k=60，只看排名"),
    ("③ 交叉重排", "bge-reranker-base 把问题与候选成对打分"),
]
for i, (name, desc) in enumerate(stages):
    bx = M + i * (bw + gap)
    rect(s, bx, 1.62, bw, 0.86, fill=CARD, line=RULE, radius=0.05)
    tb(s, bx + 0.24, 1.74, bw - 0.48, 0.28, name, size=12, color=PRIMARY, bold=True)
    tb(s, bx + 0.24, 2.06, bw - 0.48, 0.28, desc, size=9.6, color=MUTED)
    if i < 2:
        ar = s.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(bx + bw + 0.153),
                                Inches(1.97), Inches(0.34), Inches(0.16))
        ar.fill.solid()
        ar.fill.fore_color.rgb = RGBColor.from_string("C4CEDD")
        ar.line.fill.background()
        ar.shadow.inherit = False

# 四条通道，四个阈值
chan = [
    ("语义缓存", "0.92", "重排分", "命中就直接返回 SQL，不调模型", "错配＝直接给错答案"),
    ("动态 few-shot", "0.45", "重排分", "从 737 条里挑最相似 3 条做范例", "错配＝把模型教歪"),
    ("题库认题", "0.55", "余弦分", "认成 787 道题干之一，取出那张表", "错配＝取错表，静默出错"),
    ("失败补检", "0", "不设门槛", "第一次答错后放宽阈值再找一次", "错配＝弱相关硬塞"),
]
cwc = (CW - 3 * 0.24) / 4
for i, (name, th, scale, use, cost) in enumerate(chan):
    cx = M + i * (cwc + 0.24)
    rect(s, cx, 2.72, cwc, 1.64, fill=CARD, line=RULE, radius=0.05)
    tb(s, cx + 0.22, 2.84, cwc - 0.44, 0.26, name, size=12, color=PRIMARY, bold=True)
    tb(s, cx + 0.22, 3.10, cwc - 0.44, 0.46,
       [(th, {"size": 24, "color": ACCENT, "bold": True}),
        ("  " + scale, {"size": 9, "color": MUTED})], inline=True, anchor="b")
    tb(s, cx + 0.22, 3.64, cwc - 0.44, 0.40, use, size=9.6, color=TEXT, spacing=1.25)
    hline(s, cx + 0.22, 4.08, cwc - 0.44, color=RULE)
    tb(s, cx + 0.22, 4.13, cwc - 0.44, 0.22, cost, size=9.2, color=MUTED)

# 左下：改写照样认得
chart_title(s, M, 4.52, 5.6, "改写照样认得", "题库通道 · 纯余弦分")
rows = [("原题照抄", "1.0000", True), ("去掉公司名", "0.9135", True),
        ("完全口语化改写", "0.9017", True), ("跨任务无关题", "0.4981", False)]
yy = 5.02
for k, v, hit in rows:
    tb(s, M, yy, 3.60, 0.25, k, size=10.6, color=TEXT)
    tb(s, M + 3.66, yy, 0.90, 0.25, v, size=10.6, color=ACCENT if hit else MUTED,
       bold=hit, align="r")
    hline(s, M, yy + 0.29, 5.20, color=RULE)
    yy += 0.30
tb(s, M, yy - 0.02, 5.30, 0.26, "0.55 这道阈值，正好落在 0.90 与 0.50 中间",
   size=10, color=MUTED)

# 右下：一次真实错配
rect(s, 6.62, 4.52, 6.09, 1.72, fill=ACCENT_LT, radius=0.05)
tb(s, 6.82, 4.64, 5.7, 0.24, "一次真实错配", size=9.2, color=ACCENT, bold=True)
tb(s, 6.82, 4.90, 5.70, 0.80,
   "问「各经理名下客户的组合市值」，召回的却是「客户总资产」条目——"
   "重排给到 0.9997，语义完全不同。", size=10.4, color=TEXT, spacing=1.3)
tb(s, 6.82, 5.72, 5.70, 0.42,
   "没有 0.45 这道阈值，它会被当成权威范例塞进提示词。", size=10.2, color=ACCENT,
   bold=True, spacing=1.3)

footer(s, "检索的收益不在准确率：命中省一次模型调用（4 秒量级），认题决定该读哪张表。",
       y=6.62)
notes(s, "这页讲「检索是底座」：四个地方在用它，但四把尺子不能混着说。\n"
         "先指上面三段管道：向量召回多召 5 倍候选，BM25 用 RRF 融合只看排名，最后 bge-reranker 重排。\n"
         "再指四张卡：0.92 / 0.45 / 0.55 / 0，阈值不同不是因为随手定，是因为错配代价不同——"
         "缓存错配是直接给错答案，示例错配只是教歪一点。\n"
         "左下这四个数是实测：原题 1.0、去掉公司名 0.9135、完全口语化 0.9017，"
         "跨任务无关题 0.4981——用户不会照抄题干，0.55 就卡在这个缝里。\n"
         "右下这条是反例：重排给 0.9997 但语义完全不同，靠 0.45 挡住，没挡住就会教坏模型。\n"
         "如果被问「提了多少分」：直说只做过 few-shot 一条通道的消融，"
         "在「换表换维度」那批题上零增零损，因为那批题本来就没有相似可检；"
         "它的用武之地是同一指标的多种叫法，那需要另设 paraphrase 集才测得出来。")
set_transition(s, "fade")

# ── P6 非结构化 787 ─────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "787 道里，727 道直接读表就够", "④ 技术 3/10 · 表格问答")
tb(s, M, 1.30, 5.2, 0.82, [("787", {"size": 46, "color": ACCENT, "bold": True}),
                            (" 道", {"size": 16, "color": ACCENT, "bold": True})],
   inline=True, anchor="b")
tb(s, M, 2.16, 5.2, 0.30, "全部产出答案，无一条为空", size=12, color=MUTED)
hline(s, M, 2.54, 5.15)
tb(s, M, 2.68, 5.15, 1.30,
   "表格题先判形态：小表直接读表回答（727 道），\n"
   "宽表多跳才写 SQL（35 道），时序走统计预测（19 道），\n"
   "另有 6 道只做跨表定位。路由是策略，不是炫技。",
   size=12, color=TEXT, spacing=1.4)
rect(s, M, 3.98, 5.15, 1.02, fill=ACCENT_LT, radius=0.05)
tb(s, M + 0.26, 3.98, 4.7, 1.02,
   [("45 题拒答（5.7%）：", {"size": 12.5, "color": ACCENT, "bold": True}),
    ("证据不足就输出「无法确定」，不编一个看起来对的数。", {"size": 11.5, "color": TEXT})],
   anchor="m", spacing=1.3, inline=True)
tb(s, M, 5.22, 5.15, 1.10,
   "拒答：表格查询 10、多步检索 14、领域运算 21 题，原因逐条记录。",
   size=11.5, color=MUTED, spacing=1.35)

chart_title(s, 6.10, 1.38, 6.6, "787 道题的走法", "按题型拆开看路由")
cd = CategoryChartData()
cd.categories = ["多步检索 48", "领域运算 239", "表格查询 500"]
cd.add_series("直接读表回答", (14, 221, 492))
cd.add_series("写 SQL · 统计预测 · 定位", (34, 18, 8))
gf = s.shapes.add_chart(XL_CHART_TYPE.BAR_STACKED, Inches(6.05), Inches(1.86),
                        Inches(6.68), Inches(3.35), cd)
ch = gf.chart
ch.has_title = False
ch.has_legend = True
ch.legend.position = XL_LEGEND_POSITION.BOTTOM
ch.legend.include_in_layout = False
ch.legend.font.size = Pt(10)
ch.legend.font.name = CJK
ch.font.size = Pt(10.5)
ch.font.name = CJK
ch.font.color.rgb = RGBColor.from_string(TEXT)
for i, col in enumerate([PRIMARY_MD, ACCENT]):
    ser = ch.plots[0].series[i]
    ser.format.fill.solid()
    ser.format.fill.fore_color.rgb = RGBColor.from_string(col)
plot = ch.plots[0]
plot.gap_width = 65
plot.overlap = 100
# 不给数据标签：最小一段的面积装不下数字，标签会压到分界线上；
# 数字改由分类名承载（每类后面跟总数），拆分关系由色块长度表达。
_axis_style(ch.value_axis, grid=True)
_axis_style(ch.category_axis, size=11)
tb(s, 6.10, 5.30, 6.6, 0.3, "单位：题。同类题内部按路由拆分。", size=10, color=MUTED)
footer(s, "787 道题由 500 表格查询 + 239 领域运算 + 48 多步检索组成，"
          "覆盖金融、医疗、通信、银行营销四个领域。", y=6.34)
notes(s, "核心一句：大部分题不需要写 SQL，直接读表更稳。写 SQL 只用在宽表多跳。"
         "被问拒答，就说 45 题、5.7%、有清单。")
set_transition(s, "fade")

# ── 表格题库：三层点进去（真实录屏） ────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "787 道题，三层点进去", "④ 技术 4/10 · 题库界面")
tw = 6.88
CROP = 0.0           # 录屏首帧内容本就只占上半屏，裁了反而更空，保持原比例
pic(s, ASSETS / "motion_tqa.gif", M, 1.52, w=tw, crop_bottom=CROP)
tb(s, M, 1.52 + tw / (1.5714 / (1 - CROP)) + 0.10, tw, 0.26,
   "真实录屏 · 点任务卡 → 随机出题 → AI 作答", size=10, color=MUTED, align="c")

x0, cw_t = 7.62, 5.12
tp = [
    ("01", "任务类型 → 题目分组 → 题目详情", "三级导航，任何一层都能横向跳，不用退回首页。"),
    ("02", "先给表格预览，再问要不要答", "前 5 行 + 总行数摆出来，判断这张表能不能答、该不该写 SQL。"),
    ("03", "答案附路线标签", "「直接推理 / SQL 分析」标在答案旁，SQL 可展开核对。"),
]
yy = 1.52
for idx, t_, d_ in tp:
    tb(s, x0, yy, 0.42, 0.28, idx, size=11, color=ACCENT, bold=True)
    tb(s, x0 + 0.44, yy - 0.02, cw_t - 0.44, 0.30, t_, size=14, color=PRIMARY, bold=True)
    tb(s, x0 + 0.44, yy + 0.36, cw_t - 0.44, 0.80, d_, size=11.5, color=TEXT, spacing=1.32)
    yy += 1.30

rect(s, x0, 5.44, cw_t, 1.02, fill=ACCENT_LT, radius=0.05)
tb(s, x0 + 0.26, 5.44, cw_t - 0.52, 1.02,
   [("787 道 = ", {"size": 12, "color": ACCENT, "bold": True}),
    ("表格查询 500 · 领域运算 239 · 多步检索 48；"
     "其中 45 道证据不足，输出「无法确定」并记原因。", {"size": 11.5, "color": TEXT})],
   anchor="m", spacing=1.3, inline=True)
footer(s, "题库不只是聊天框：它把「看表 → 选题 → 作答」拆成三步，每一步都由用户点出来。", y=6.72)
notes(s, "这段也是真录屏。重点说一句：先给表格预览再作答，是为了让用户判断「该不该信」。")
set_transition(s, "fade")

# ── P7 自动建模 ─────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "数字由 Python 算，模型只负责解读", "④ 技术 5/10 · 建模")
chart_title(s, M, 1.42, 7.0, "月度成交额：71 个月，三处异常被自动标记",
            "数据来自 finance.db，真实执行；判定规则：|z| > 2 且超出 1.0×IQR 边界")
N = 71
cats = ["2020-01", "20-07", "21-01", "21-07", "22-01", "22-07", "23-01", "23-07",
        "24-01", "24-07", "25-01", "25-07"]
vals = [310.07, 242.02, 264.51, 273.32, 230.04, 273.58, 301.36, 268.98, 277.09,
        285.42, 253.65, 278.75, 260.46, 234.09, 285.35, 265.49, 263.08, 263.96,
        253.12, 258.78, 275.23, 237.34, 244.93, 293.98, 265.22, 230.37, 270.28,
        229.62, 278.46, 280.45, 251.87, 284.36, 282.59, 255.45, 255.52, 258.39,
        284.65, 238.69, 305.16, 240.30, 267.95, 273.23, 248.56, 277.97, 241.50,
        269.66, 251.03, 261.53, 299.24, 262.41, 251.43, 263.05, 291.87, 252.00,
        288.64, 281.76, 254.29, 264.88, 247.73, 271.50, 263.08, 243.28, 262.01,
        262.44, 275.25, 249.13, 280.13, 231.30, 266.05, 291.35, 224.69]
assert len(vals) == N
labels = []
for i in range(N):
    y, m = (2020 + i // 12), (i % 12 + 1)
    labels.append(f"{str(y)[2:]}-{m:02d}" if i % 6 == 0 else "")
anom = [None] * N
for i, v in {0: 310.07, 38: 305.16, 70: 224.69}.items():
    anom[i] = v
cd = CategoryChartData()
cd.categories = labels
cd.add_series("月度成交额", tuple(vals))
cd.add_series("异常（z>2 且超 IQR）", tuple(anom))
gf = s.shapes.add_chart(XL_CHART_TYPE.LINE, Inches(M - 0.05), Inches(1.98),
                        Inches(7.30), Inches(3.70), cd)
ch = gf.chart
ch.has_title = False
ch.has_legend = True
ch.legend.position = XL_LEGEND_POSITION.BOTTOM
ch.legend.include_in_layout = False
ch.legend.font.size = Pt(10)
ch.legend.font.name = CJK
ch.font.size = Pt(9.5)
ch.font.name = CJK
ch.font.color.rgb = RGBColor.from_string(TEXT)
s1, s2 = ch.plots[0].series
s1.format.line.color.rgb = RGBColor.from_string(PRIMARY_MD)
s1.format.line.width = Pt(1.5)
s1.smooth = False
s2.format.line.fill.background()
s2.marker.style = XL_MARKER_STYLE.DIAMOND
s2.marker.size = 9
s2.marker.format.fill.solid()
s2.marker.format.fill.fore_color.rgb = RGBColor.from_string(ACCENT)
s2.marker.format.line.color.rgb = RGBColor.from_string(WHITE)
s2.smooth = False
ch.value_axis.minimum_scale = 200
ch.value_axis.maximum_scale = 340
ch.value_axis.major_unit = 40
_axis_style(ch.value_axis, grid=True)
_axis_style(ch.category_axis, size=9)
tb(s, M + 0.02, 5.70, 7.2, 0.28, "单位：亿元　｜　三处异常：2020-01 +2.35σ、"
                                  "2023-03 +2.09σ、2025-11 −2.04σ", size=10, color=MUTED)

side = [
    ("异常检测", "z-score 2σ 与 IQR 1.0× 双规则，命中即标记并写明依据"),
    ("趋势预测", "线性回归 + 指数平滑，尾部 3 期回测给 MAE / RMSE / MAPE，并对比朴素基线"),
    ("季节检测", "对周期 3 / 4 / 6 / 12 做强度分解，强度 ≥ 0.3 才判定成立"),
    ("护栏", "横截面数据不硬套趋势；数据点不足就如实报「数值不足」"),
]
x0, cw4 = 8.16, 4.55
yy = 1.44
for k, (t_, d_) in enumerate(side):
    tb(s, x0, yy, 0.34, 0.28, f"0{k + 1}", size=10.5, color=ACCENT, bold=True)
    tb(s, x0 + 0.36, yy - 0.02, cw4 - 0.4, 0.30, t_, size=13, color=PRIMARY, bold=True)
    tb(s, x0 + 0.36, yy + 0.30, cw4 - 0.4, 0.70, d_, size=11, color=TEXT, spacing=1.3)
    yy += 1.16
footer(s, "这一层的幻觉面接近于零：含预测值与回测指标在内的所有统计量，都由 Python 计算。")
notes(s, "指图说话：三处异常是系统自己标出来的，每个都带 reason。"
         "要强调「模型不参与算数」，这是可信度的来源。")
set_transition(s, "fade")

# ── 决策报告（真实生成结果） ─────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "四个子问题，一份说人话的报告", "④ 技术 6/10 · 决策报告")
rw = 6.72
pic(s, ASSETS / "shot-report.png", M, 1.50, w=rw, border=True)
tb(s, M, 1.50 + rw / 1.5625 + 0.10, rw, 0.26,
   "示例主题：本月资产结构与风险分布（finance 域）", size=10, color=MUTED, align="c")

x0, cw_r = 7.50, 5.24
rp = [
    ("01", "先拆维度，再各查一次数", "「各类型数量占比」被拆成 4 个子问题：数量、风险分布、状态、资产规模。"),
    ("02", "结论先说人话", "个人客户主导数量（59.79%），机构客户主导资产（83.6%）——一句话说完，数字在后面。"),
    ("03", "数字全部可复跑", "1.14 万亿、83.6%、59.79% 都出自同一次执行，不是模型编的。"),
]
yy = 1.50
for idx, t_, d_ in rp:
    tb(s, x0, yy, 0.42, 0.28, idx, size=11, color=ACCENT, bold=True)
    tb(s, x0 + 0.44, yy - 0.02, cw_r - 0.44, 0.30, t_, size=14, color=PRIMARY, bold=True)
    tb(s, x0 + 0.44, yy + 0.36, cw_r - 0.44, 0.86, d_, size=11.5, color=TEXT, spacing=1.32)
    yy += 1.36

rect(s, x0, 5.62, cw_r, 0.96, fill=ACCENT_LT, radius=0.05)
tb(s, x0 + 0.26, 5.62, cw_r - 0.52, 0.96,
   [("它会自己挑毛病：", {"size": 12, "color": ACCENT, "bold": True}),
    ("子问题之间口径不一致时，报告直接写「需优先核查数据质量」，不硬凑结论。",
     {"size": 11.5, "color": TEXT})],
   anchor="m", spacing=1.3, inline=True)
footer(s, "报告不是把查询结果堆在一起：它先决定「查什么」，再决定「怎么说」。", y=6.72)
notes(s, "这页展示的是真实生成的报告。要强调两点：先拆维度、结论先说人话；"
         "以及它会自己指出口径不一致，不硬凑。")
set_transition(s, "fade")

# ── 换模型：同一句话，两个底座各给一套 SQL ────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "换模型，只改一行", "④ 技术 7/10 · 模型底座")

# 那一行配置（全仓唯一决定处）
rect(s, M, 1.38, CW, 0.62, fill=INK_SOFT, radius=0.06)
tb(s, M + 0.18, 1.38, CW - 0.36, 0.62,
   [("backend/.env", {"size": 10.5, "color": "9CA3AF", "name": "Consolas"}),
    ("    LLM_PROVIDER=", {"size": 13.5, "color": "E5E7EB", "name": "Consolas", "bold": True}),
    ("deepseek", {"size": 13.5, "color": "FCA5A5", "name": "Consolas", "bold": True}),
    ("  →  ", {"size": 13.5, "color": "9CA3AF", "name": "Consolas"}),
    ("platform", {"size": 13.5, "color": "86EFAC", "name": "Consolas", "bold": True}),
    ("        全仓唯一决定处 · 重启 3 秒 · 代码零改动",
     {"size": 9.8, "color": "9CA3AF"})],
   anchor="m", inline=True)

# 两图问的是同一句话——这是整页成立的前提
tb(s, M, 2.06, CW, 0.24,
   [("同一句问题　", {"size": 9.4, "color": MUTED, "bold": True}),
    ("「统计 finance 各行业板块的平均市盈率」　两个底座各跑一遍，下面是界面原始输出",
     {"size": 10, "color": TEXT})], inline=True)

LX, RX, COLW = M, 6.86, 5.82
pic(s, ASSETS / "ev-chip-deepseek.png", LX, 2.38, w=COLW, h=0.51)
tb(s, LX, 2.96, COLW, 0.22,
   [("DeepSeek（默认）", {"size": 9.4, "color": PRIMARY, "bold": True}),
    ("　SQL 1 行 · 单表聚合", {"size": 9.4, "color": MUTED})], inline=True)
code_block(s, LX, 3.20, COLW, 1.12, [
    ("SELECT product_type, AVG(risk_rating) AS avg_risk_rating FROM products "
     "GROUP BY product_type", "E5E7EB"),
    ("-- 说明：数据无「行业板块」及「市盈率」字段，", "9DB1C7", CJK, 8.6),
    ("-- 　　　已改用「产品类型」维度并以「风险评级」均值替代统计", "9DB1C7", CJK, 8.6),
], size=7.4, pad=0.12)

tb(s, LX, 4.36, COLW, 1.14,
   [("它没编一个不存在的列", {"size": 9.2, "color": PRIMARY, "bold": True}),
    ("products 表确实没有「市盈率」字段，所以它按「产品类型 + 风险评级」降级，"
     "并主动写明理由——这是模型的判断，模板拼不出来。",
     {"size": 8.8, "color": TEXT})], spacing=1.32, space_after=3)

pic(s, ASSETS / "ev-chip-qwen.png", RX, 2.38, w=COLW, h=0.56)
tb(s, RX, 2.96, COLW, 0.22,
   [("Qwen3-8B @ 九天", {"size": 9.4, "color": ACCENT, "bold": True}),
    ("　SQL 11 行 · 两表 JOIN", {"size": 9.4, "color": MUTED})], inline=True)
code_block(s, RX, 3.20, COLW, 2.30, [
    ("SELECT", "7DD3FC"),
    ("    p.product_type AS industry,", "E5E7EB"),
    ("    AVG(h.market_price / (h.holding_quantity * 100)) AS pe_ratio", "E5E7EB"),
    ("FROM", "7DD3FC"),
    ("    products p", "E5E7EB"),
    ("JOIN", "7DD3FC"),
    ("    holdings h ON p.product_id = h.product_id", "E5E7EB"),
    ("GROUP BY", "7DD3FC"),
    ("    p.product_type", "E5E7EB"),
    ("ORDER BY", "7DD3FC"),
    ("    pe_ratio DESC", "E5E7EB"),
], size=7.4)

# 结论：为什么这组差异本身就是证据
rect(s, M, 5.62, CW, 0.72, fill=ACCENT_LT, radius=0.05)
tb(s, M + 0.20, 5.62, CW - 0.40, 0.72,
   [("同一句中文，两套完全不同的解法：", {"size": 10.5, "color": ACCENT, "bold": True}),
    ("一个按现有字段降级并写明理由，一个跨表推算真实市盈率。"
     "模型名可以写死，模型的推理路径写不死。", {"size": 10.5, "color": TEXT})],
   anchor="m", spacing=1.30, inline=True)

footer(s, "两个底座的 SQL 均取自界面输出。8B 上下文 8192 token：窄域直接可用、"
          "宽表仍走大模型；九天偶发 403 已配 DeepSeek 兜底。")
notes(s, "这页讲模型底座可替换：换个模型，只改一行配置。\n"
         "先指最上面那行配置：整个仓库决定用哪个模型的地方只有 LLM_PROVIDER 一处，"
         "deepseek 换成 platform，重启三秒，代码一行没动。\n"
         "再让评委看两段 SQL：同一句中文，左边 1 行、右边 11 行；左边单表、右边两表 JOIN；"
         "连算的口径都不一样——一个按「风险评级」代替市盈率，一个用市价乘持仓量真算出 PE。"
         "这种分歧改字符串造不出来，只有两个不同的模型才会给出两套推理路径。这是模型指纹。\n"
         "顺带说一句好话：这次 8B 反而想得更远，它自己想到了去 holdings 表里捞市价。\n"
         "最后说边界，别吹过头：九天部署的是 Qwen3-8B，上下文 8192，窄域直接可用，"
         "宽表域我们仍建议走大模型。可替换不等于都能替换。\n"
         "如果评委追问「稳定性」，答：配了主备，九天 403 会自动落回 DeepSeek。")
set_transition(s, "fade")

# ── 只读直连：同一库两种接法的真实代价 + 行为自证 ──────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "不搬数据，也能问", "④ 技术 8/10 · 只读直连")

# 深色对照条：同一个库，两种接法各跑一次，看代价
rect(s, M, 1.42, CW, 0.92, fill=INK_SOFT, radius=0.06)

tb(s, M + 0.28, 1.46, 5.1, 0.20, "整表导入（快照）", size=9.4, color="9CA3AF", bold=True)
tb(s, M + 0.28, 1.64, 5.5, 0.40,
   [("138.2 MB", {"size": 24, "color": "FCA5A5", "bold": True}),
    ("　8.8 秒", {"size": 12.5, "color": "9CA3AF"})], inline=True, anchor="b")
tb(s, M + 0.28, 2.08, 5.2, 0.20, "数据停在导入那一刻，源库再改也不会知道",
   size=9.2, color="8CA0B8")

rect(s, 6.60, 1.50, 0.014, 0.74, fill="2C3B54")

tb(s, 6.88, 1.46, 5.1, 0.20, "只读直连", size=9.4, color="86EFAC", bold=True)
tb(s, 6.88, 1.64, 5.5, 0.40,
   [("0 字节", {"size": 24, "color": "86EFAC", "bold": True}),
    ("　0.6 秒", {"size": 12.5, "color": "9CA3AF"})], inline=True, anchor="b")
tb(s, 6.88, 2.08, 5.5, 0.20, "源库改一行，下一问就是新的；本地一行没落",
   size=9.2, color="8CA0B8")

tb(s, M, 2.42, CW, 0.20,
   "同一个 demo 库 · 同一台机器 · 7 张表 200 万行 · 两个接口各跑一次（命令见技术文档 §7.6）",
   size=8.8, color=MUTED)

# 左：同一句话连问两次，中间只动源库
pic(s, ASSETS / "ev-live-2q.png", M, 2.70, w=5.50, h=3.46)

# 右：界面自证卡 + 本次实现落点 + 现场演示入口
RX2 = 6.45
pic(s, ASSETS / "ev-live-selfcheck.png", RX2, 2.70, w=6.20, h=1.77, border=True)

tb(s, RX2, 4.64, 6.20, 0.22, "实现方式", size=10.4, color=ACCENT, bold=True)
impl = [
    ("接口", "POST /api/connect-db，登记即测通，返回 7 表 / 200 万行"),
    ("只读", "连接层开服务端只读事务，不靠 SQL 关键字过滤"),
    ("护栏", "5 秒语句超时 · 无 LIMIT 自动封顶 · 连接池 8 条"),
]
yy = 4.96
for mark, body in impl:
    tb(s, RX2, yy, 0.62, 0.28, mark, size=9.4, color=ACCENT, bold=True)
    tb(s, RX2 + 0.66, yy, 5.54, 0.28, body, size=9.4, color=TEXT)
    yy += 0.34

rect(s, RX2, 6.08, 6.20, 0.58, fill=ACCENT_LT, radius=0.05)
tb(s, RX2 + 0.16, 6.08, 5.88, 0.58,
   [("现场演示　", {"size": 9.2, "color": ACCENT, "bold": True}),
    ("往源库改任意一行，下一问就是新值。", {"size": 9.2, "color": TEXT})],
   anchor="m", spacing=1.30, inline=True)

footer(s, "左边是同一句话连问两次：中间只在 PostgreSQL 里 INSERT 一笔 ¥888,888.88，"
          "第二次答案自己变了。")
notes(s, "这页说清只读直连怎么落地：一行数据都不复制，查询实时打到源库。\n"
         "先给代价：同一个 demo 库、同一台机器，走导入接口 8.8 秒、落地 138.2 MB；"
         "走直连接口 0.6 秒、本地 0 字节。想搬这 200 万行，这两笔代价绕不过去。\n"
         "再给行为：左边同一句话问两次，中间我只在源库插了一笔 888,888.88，"
         "数字从 1234667.49 变成 2123556.37——源库变了，答案跟着变。\n"
         "右边是登记时界面直接给出的三项：源库版本 17.10、本地落地 0 字节、写入自检被源库拒绝；"
         "下面三行是这次实现的落点——一个接口、一层服务端只读事务、三条护栏。\n"
         "最后给入口：现在往源库改任意一行，下一问就是新值，可以当场试。\n"
         "纪律：这一页只讲实现了什么，不要主动解释「没有伪造」。评委真问了再答——"
         "要搬 200 万行，138 兆和 8.8 秒这两笔代价绕不过去。")
set_transition(s, "fade")

# ── P10 多源与脏数据 ──────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "5 类数据源，8 道清洗", "④ 技术 9/10 · 多数据源")
tb(s, M, 1.50, 3.4, 0.28, "接入（要求 ≥ 3 类）", size=12.5, color=ACCENT, bold=True)
srcs = [("SQLite", "本地文件，开箱即用"), ("Excel", "多行表头自动合并"),
        ("CSV", "UTF-8 / GB18030 嗅探"), ("MySQL", "快照导入，或只读直连"),
        ("PostgreSQL", "快照导入，或只读直连")]
yy = 1.92
for name, desc in srcs:
    dot(s, M + 0.02, yy + 0.10)
    tb(s, M + 0.28, yy, 1.42, 0.28, name, size=12.5, color=PRIMARY, bold=True)
    tb(s, M + 1.78, yy, 3.5, 0.28, desc, size=11, color=TEXT)
    yy += 0.52
vline(s, 5.44, 1.50, 2.90)
tb(s, 5.74, 1.50, 6.8, 0.28, "清洗：八道，全部来自真实踩坑", size=12.5, color=ACCENT, bold=True)
cln = ["两级表头合并", "重复表头去重", "尾部空列直接报错", "Excel 日期序号识别",
       "合并单元格前向填充", "逐列类型推断", "UTF-8 / GB18030 嗅探", "列名双引号转义"]
for i, t_ in enumerate(cln):
    col, row = i % 2, i // 2
    x = 5.74 + col * 3.55
    yy = 1.92 + row * 0.62
    rect(s, x, yy, 3.35, 0.48, fill=CARD, line=RULE, radius=0.24)
    tb(s, x + 0.26, yy, 3.35 - 0.4, 0.48, t_, size=11.5, color=TEXT, anchor="m")
rect(s, M, 4.62, CW, 1.02, fill=ACCENT_LT, radius=0.05)
tb(s, M + 0.30, 4.62, CW - 0.6, 1.02,
   [("一个真实案例：", {"size": 12.5, "color": ACCENT, "bold": True}),
    ("成绩域里有一列叫「通用学术英语 1」，列名含空格和数字，不加双引号 SQLite 直接报 "
     "near \"1\": syntax error。字段渲染、提示规则、报错提示三处同时修好。",
     {"size": 11.5, "color": TEXT})], anchor="m", spacing=1.3, inline=True)
tb(s, M, 5.86, 5.9, 1.05,
   [("上传即用", {"size": 12.5, "color": PRIMARY, "bold": True}),
    ("上传 Excel / CSV 后自动建库、抽表结构与值域、生成该域问答上下文。",
     {"size": 11, "color": TEXT})], spacing=1.3, space_after=4)
tb(s, 6.55, 5.86, 5.9, 1.05,
   [("自定义域", {"size": 12.5, "color": PRIMARY, "bold": True}),
    ("新域与内置三域走同一套引擎，问答、报告、建模能力全部可复用。",
     {"size": 11, "color": TEXT})], spacing=1.3, space_after=4)
notes(s, "5 类数据源念「5 类」就够。八道清洗不逐条读，讲那个「通用学术英语 1」的例子，"
         "评委一听就知道是真跑过的。")
set_transition(s, "fade")

# ── P17 产品形态（悬浮球主视觉） ──────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "不打开网页，也能问", "④ 技术 10/10 · 产品形态")

# 左：悬浮球（主视觉）
LXW = 4.42
rect(s, M, 1.50, LXW, 4.66, fill=CARD, line=RULE, radius=0.04)
pic(s, ASSETS / "shot-floating-ball.png", M + 0.22, 1.64, h=0.50)
tb(s, M + 0.82, 1.68, LXW - 1.0, 0.30, "桌面悬浮球", size=13.5, color=PRIMARY, bold=True)
pic(s, ASSETS / "shot-floating-panel.png", M + 0.20, 2.26, h=3.82, border=True)
tb(s, M + 2.74, 2.32, 1.56, 1.10,
   "Ctrl+Alt+Space\n随时呼出，不用切窗口", size=9.2, color=TEXT, spacing=1.35)
tb(s, M + 2.74, 3.42, 1.56, 1.10,
   "能力与网页版一致\n数据域、会话同源", size=9.2, color=TEXT, spacing=1.35)
tb(s, M + 2.74, 4.52, 1.56, 1.10,
   "请求转到本机 8000\n同一套前端与后端", size=9.2, color=MUTED, spacing=1.35)

# 右：两张网页截图，交代「同一个后端」
RX3 = M + LXW + 0.24
RW3 = CW - LXW - 0.24
webs = [
    ("shot-home.png", "Web 网页版", "对话式问答 + 数据域概览，输入框支持表名字段名补全"),
    ("shot-dark.png", "暗色结果页", "结论卡、推理链、SQL、图表同屏；一域一色，随行业换主题"),
]
for i, (fn, t_, d_) in enumerate(webs):
    y = 1.50 + i * (2.20 + 0.26)
    rect(s, RX3, y, RW3, 2.20, fill=CARD, line=RULE, radius=0.04)
    pic(s, ASSETS / fn, RX3 + 0.16, y + 0.12, w=3.40, h=1.91)
    tb(s, RX3 + 3.70, y + 0.34, RW3 - 3.92, 0.30, t_, size=12.5, color=PRIMARY, bold=True)
    tb(s, RX3 + 3.70, y + 0.72, RW3 - 3.92, 1.14, d_, size=10, color=MUTED, spacing=1.35)

footer(s, "三种入口，一套前后端：悬浮球把请求转发到本机 8000 端口，"
          "数据域、会话、结果与网页版完全一致。")
notes(s, "这一页只讲一件事：除了网页，还有一个常驻桌面的入口。\n"
         "指左边的球：Ctrl+Alt+Space 随时呼出，问完直接看表，不用切浏览器、不用找标签页。\n"
         "再说一致性：它转发的就是本机 8000 端口，前端后端同一套，"
         "右边两张网页截图不是另一个产品，是同一个后端的另外两个入口。\n"
         "不展开讲实现细节，被问就说「Electron 壳 + 同一个 Web 前端」。")
set_transition(s, "fade")

# ── P9 数据边界 ─────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "数据能出去多少：三道闸门", "⑤ 效果 · 数据边界")
gates = [
    ("闸门一", "库不出本机", "SQLite 文件、SQL 执行、聚合与图表，全在本地完成。"),
    ("闸门二", "出网只带样本", "只发问题文本、表结构与最多 50 行结果样本（报告 30 / 问答 50 / 建模 5）。"),
    ("闸门三", "样本先脱敏", "姓名、电话、证件、邮箱、卡号、地址六类字段掩码，数值列原样。"),
]
cw3 = (CW - 2 * 0.26) / 3
for i, (tag, t_, d_) in enumerate(gates):
    x = M + i * (cw3 + 0.26)
    rect(s, x, 1.52, cw3, 1.66, fill=CARD, line=RULE, radius=0.05)
    tb(s, x + 0.26, 1.68, cw3 - 0.52, 0.26, tag, size=10.5, color=ACCENT, bold=True)
    tb(s, x + 0.26, 1.96, cw3 - 0.52, 0.32, t_, size=15, color=PRIMARY, bold=True)
    tb(s, x + 0.26, 2.36, cw3 - 0.52, 0.70, d_, size=11, color=TEXT, spacing=1.32)

tb(s, M, 3.46, 5.6, 0.28, "账号与权限：做了的", size=12.5, color=PRIMARY, bold=True)
done = ["注册 / 登录 / 登出，token 7 天，会话按用户隔离",
        "管理接口双控：本机回环放行，远程须带 X-Admin-Token",
        "判断来源不信任 X-Forwarded-For（该头可伪造）"]
yy = 3.84
for t_ in done:
    dot(s, M + 0.02, yy + 0.09, color=PRIMARY_MD)
    tb(s, M + 0.26, yy, 5.2, 0.30, t_, size=11.5, color=TEXT)
    yy += 0.40
tb(s, 6.55, 3.46, 5.6, 0.28, "没做的，如实说", size=12.5, color=MUTED, bold=True)
todo = ["RBAC 角色体系与行级数据权限", "独立审计流水", "SSO / 统一身份对接"]
yy = 3.84
for t_ in todo:
    dot(s, 6.57, yy + 0.09, color="B9BEC9")
    tb(s, 6.81, yy, 5.2, 0.30, t_, size=11.5, color=MUTED)
    yy += 0.40
vline(s, 6.22, 3.44, 1.62)
rect(s, M, 5.14, CW, 0.92, fill=ACCENT_LT, radius=0.05)
tb(s, M + 0.30, 5.14, CW - 0.6, 0.92,
   [("要全程内网：", {"size": 13, "color": ACCENT, "bold": True}),
    ("LLM_PROVIDER 从 deepseek 切到 platform（焕新 / 九天私有化推理），改一行 .env，上层零改动。",
     {"size": 12, "color": TEXT})], anchor="m", inline=True)
footer(s, "说准一句话：提示词里含表结构与值域样例，这部分会到模型侧——"
          "我们说「数据不出本机」，不说「数据不出域」。")
notes(s, "三道闸门各一句。重点是被问时的这句话：不出本机，但不说不出域。"
         "「没做的」要主动说，比被问出来强。")
set_transition(s, "fade")

# ── P8 并发与扩展 ────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "一个慢查询，不该拖垮所有人", "⑤ 效果 · 承载")
kpi_row(s, 1.34, [
    ("496", " QPS", "单 worker · 50 并发；改造前 59"),
    ("15.2", " ms", "慢请求干扰下的 P95，改造前 295.7"),
    ("1.42", " ×", "另一组：2 worker 对 1 worker，907→1285"),
], num_size=40)
hline(s, M, 2.58, CW)
tb(s, M, 2.72, 5.3, 0.30, "改了什么：四处，都在主干上", size=12.5, color=PRIMARY, bold=True)
fixes = ["监控落库移出事件循环（异步 + 连接复用）",
         "SQL 执行改线程池，不再阻塞事件循环",
         "表结构与值域加缓存，单飞防击穿",
         "元问题正则补漏：一个「张」字省掉一次 LLM"]
yy = 3.10
for i, t_ in enumerate(fixes):
    tb(s, M, yy, 0.34, 0.30, f"0{i + 1}", size=11, color=ACCENT, bold=True)
    tb(s, M + 0.38, yy, 5.0, 0.32, t_, size=11.5, color=TEXT)
    yy += 0.42
tb(s, M, 4.92, 5.3, 1.30,
   "多 worker 的难点不是开进程，是四处进程内状态：上传进度、表结构缓存、值域缓存、"
   "监控落库。全部外置到 SQLite（WAL）后，2 worker 实测 1.42 倍。",
   size=11, color=MUTED, spacing=1.35)

chart_title(s, 6.02, 2.64, 6.6, "同时有 5 个慢请求时，无关请求的 P95（毫秒）",
            "改造前被放大 13.8 倍；改造后 4.7 倍")
cd = CategoryChartData()
cd.categories = ["改造前", "改造后"]
cd.add_series("无慢请求", (21.4, 3.2))
cd.add_series("同时 5 个慢请求", (295.7, 15.2))
gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(5.98), Inches(3.20),
                        Inches(6.66), Inches(2.92), cd)
ch = gf.chart
ch.has_title = False
ch.has_legend = True
ch.legend.position = XL_LEGEND_POSITION.BOTTOM
ch.legend.include_in_layout = False
ch.legend.font.size = Pt(10.5)
ch.legend.font.name = CJK
ch.font.size = Pt(11)
ch.font.name = CJK
ch.font.color.rgb = RGBColor.from_string(TEXT)
for i, col in enumerate(["C9CCD6", ACCENT]):
    ser = ch.plots[0].series[i]
    ser.format.fill.solid()
    ser.format.fill.fore_color.rgb = RGBColor.from_string(col)
plot = ch.plots[0]
plot.gap_width = 80
plot.has_data_labels = True
dl = plot.data_labels
dl.number_format = '0.0'
dl.number_format_is_linked = False
dl.font.size = Pt(11)
dl.font.bold = True
dl.font.name = CJK
dl.font.color.rgb = RGBColor.from_string(TEXT)
dl.position = XL_LABEL_POSITION.OUTSIDE_END
_axis_style(ch.value_axis, grid=True)
_axis_style(ch.category_axis, size=11.5)
footer(s, "边界：单机已扩到多进程；跨机器的 Redis + 反向代理 + PostgreSQL 这层没做，也不声称做了。")
notes(s, "三个数：496 / 15.2ms / 1.42 倍。重点讲隔离——快不是目的，慢的不拖累别人才是。"
         "最后主动说跨机器没做。")
set_transition(s, "fade")

# ── P13 实测数据 ────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "45 题人工裁决，41 题逻辑正确", "⑤ 效果 · 准确率")
tb(s, M, 1.30, 4.6, 1.12,
   [("91.1", {"size": 62, "color": ACCENT, "bold": True}),
    ("%", {"size": 30, "color": ACCENT, "bold": True})], anchor="b", inline=True)
tb(s, M, 2.46, 4.6, 0.30, "逻辑正确（41 / 45，逐题人工裁决）", size=12.5, color=MUTED)
hline(s, M, 2.82, 4.55)
rows = [("35", " 题", "与参考答案 SQL 逐字等价"),
        ("6", " 题", "结果或行数一致，仅写法不同"),
        ("4", " 题", "未达一致，已逐题归因")]
yy = 2.96
for num, unit, lab in rows:
    tb(s, M, yy, 0.9, 0.36, [(num, {"size": 20, "color": TEXT, "bold": True}),
                             (unit, {"size": 11, "color": TEXT, "bold": True})],
       inline=True, anchor="b")
    tb(s, M + 0.95, yy + 0.04, 3.7, 0.3, lab, size=11.5, color=MUTED)
    yy += 0.44
rect(s, M, 4.36, 4.55, 1.40, fill=ACCENT_LT, radius=0.05)
tb(s, M + 0.26, 4.48, 4.0, 0.5, [("1467", {"size": 30, "color": ACCENT, "bold": True}),
                                 (" 题", {"size": 13, "color": ACCENT, "bold": True})],
   inline=True, anchor="b")
tb(s, M + 0.26, 5.00, 4.05, 0.28, "全部交付 · 赛题唯一客观分项", size=11.5, color=ACCENT, bold=True)
tb(s, M + 0.26, 5.30, 4.05, 0.32, "680 条 SQL ＋ 787 道非结构化", size=11, color=TEXT)

chart_title(s, 5.62, 1.38, 7.0, "金标准 45 题按难度拆分",
            "柱内为逐字等价题数 / 该档题数；浅色为结果一致，灰为未达")
cd = CategoryChartData()
cd.categories = ["简单 12 题", "中等 15 题", "困难 18 题"]
cd.add_series("逐字完全匹配", (91.7, 80.0, 66.7))
cd.add_series("结果或行数一致", (0.0, 20.0, 16.7))
cd.add_series("未达一致", (8.3, 0.0, 16.7))
gf = s.shapes.add_chart(XL_CHART_TYPE.COLUMN_STACKED, Inches(5.55), Inches(1.92),
                        Inches(7.15), Inches(4.05), cd)
ch = gf.chart
ch.has_title = False
ch.has_legend = True
ch.legend.position = XL_LEGEND_POSITION.BOTTOM
ch.legend.include_in_layout = False
ch.legend.font.size = Pt(10.5)
ch.legend.font.name = CJK
ch.font.size = Pt(11)
ch.font.name = CJK
ch.font.color.rgb = RGBColor.from_string(TEXT)
for i, col in enumerate([PRIMARY_MD, "A9A4E8", "D8DBE4"]):
    ser = ch.plots[0].series[i]
    ser.format.fill.solid()
    ser.format.fill.fore_color.rgb = RGBColor.from_string(col)
plot = ch.plots[0]
plot.gap_width = 90

# 逐点写题数而不是百分比：百分比标在色段中央会被读成「该档正确率」，
# 而中等 15 题实际全对（80% + 20%），一读就与 91.1% 打架。
plot.has_data_labels = False


def _seg_label(series, idx, text, color, size=10.5, bold=True):
    dl_ = series.points[idx].data_label
    dl_.has_text_frame = True
    tf_ = dl_.text_frame
    tf_.text = text
    r_ = tf_.paragraphs[0].runs[0]
    r_.font.size = Pt(size)
    r_.font.bold = bold
    r_.font.name = CJK
    r_.font.color.rgb = RGBColor.from_string(color)
    dl_.position = XL_LABEL_POSITION.CENTER


for _i, _t in enumerate(["11/12", "12/15", "12/18"]):
    _seg_label(plot.series[0], _i, _t, WHITE)
for _i, _t in enumerate(["", "3", "3"]):      # 简单档没有「结果一致」
    if _t:
        _seg_label(plot.series[1], _i, _t, "2E2A6B", 9.5)
for _i, _t in enumerate(["1", "", "3"]):      # 中等档没有「未达一致」
    if _t:
        _seg_label(plot.series[2], _i, _t, "4B5563", 9.5, False)
ch.value_axis.maximum_scale = 100.0
_axis_style(ch.value_axis, grid=True)
_axis_style(ch.category_axis, size=11)
footer(s, "口径：库内已停用 11 条含原题的示例后再测；45 题里 4 题未达一致，原因逐条记录在文档中。",
       y=6.34)
notes(s, "先给结论 91.1%，再说 1467 全交付。不要解释三项拆分，评委看柱子就懂。")
set_transition(s, "fade")

# ── P12 工程质量 ────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "569 个测试，0 条越权", "⑤ 效果 · 交付质量")
kpi_row(s, 1.42, [
    ("569", " 个", "后端单元测试通过，含 7 条多 worker 测试"),
    ("11", " 轮", "对话流仿真全部通过：查询 / 追问 / 报告 / 建模 / 异常输入"),
    ("0", " 条", "注入与越权探测成功"),
    ("26", " 个", "需真实 LLM 的用例跳过，不计入通过"),
], num_size=38)
hline(s, M, 2.72, CW)
qual = [("稳定性", "双通道互备：主通道故障自动降级，启动时校验备用参数齐全"),
        ("可观测", "启动自检输出嵌入维度、索引条数、BM25 与重排状态；另有慢 SQL 巡检"),
        ("可复现", "时间口径锚定数据基准日；提交的 SQL 与答案文件随包附带"),
        ("合规", "密钥只存 .env；打包排除数据库与缓存，并校验交付物齐全")]
cw4 = (CW - 0.24) / 2
for i, (t_, d_) in enumerate(qual):
    col, row = i % 2, i // 2
    x = M + col * (cw4 + 0.24)
    y = 3.02 + row * 1.56
    rect(s, x, y, cw4, 1.38, fill=CARD, line=RULE, radius=0.05)
    tb(s, x + 0.28, y + 0.20, cw4 - 0.56, 0.30, t_, size=13.5, color=PRIMARY, bold=True)
    tb(s, x + 0.28, y + 0.52, cw4 - 0.56, 0.78, d_, size=11.5, color=TEXT,
       spacing=1.35, anchor="m")
footer(s, "测试、压测、评测三类脚本都随包提交，任一条结论都能现场重跑。")
notes(s, "四个数字快速过。如果被问「怎么证明不是 PPT 工程」，答：脚本随包，现场可跑。")
set_transition(s, "fade")

# ── P19 踩坑：四个取舍 ────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
page_base(s, "踩过的四个坑，和我们的取舍", "⑥ 踩坑 · 四个取舍")
turns = [
    ("评测口径互斥", "字面口径与语义口径不可兼得。我们锚定题面用词与列名——官方样例 4/4 都是单表字面查询。"),
    ("模型方差 > 规则收益", "同一题多次调用结果不稳定。语义回归每题跑 2 次，两次都失败才判失败。"),
    ("宽表多跳：能写难验", "SQL 写得出来，但返回 0 行时无法区分「答案确实为空」和「写错了」。整类记入拒答。"),
    ("相对时间：换了就说", "用户给了日期就用用户的；只说「最近」才锚定基准日并披露——不静默换口径。"),
]
cw2, ch2 = (CW - 0.26) / 2, 1.96
for i, (t_, d_) in enumerate(turns):
    col, row = i % 2, i // 2
    x = M + col * (cw2 + 0.26)
    y = 1.56 + row * (ch2 + 0.22)
    rect(s, x, y, cw2, ch2, fill=CARD, line=RULE, radius=0.05)
    tb(s, x + 0.30, y + 0.24, 0.4, 0.28, f"0{i + 1}", size=11, color=ACCENT, bold=True)
    tb(s, x + 0.72, y + 0.22, cw2 - 1.02, 0.32, t_, size=15.5, color=PRIMARY, bold=True)
    tb(s, x + 0.30, y + 0.72, cw2 - 0.60, 1.05, d_, size=11.5, color=TEXT, spacing=1.35)
footer(s, "四个取舍一字排开：哪些是真做出来了，哪些是权衡后知道做不到——边界我们主动说清。")
notes(s, "最后一页讲踩过的坑，四个各一句，不展开。\n"
         "第一，评测口径互斥：字面和语义不能兼得，我们锚定题面用词——官方样例 4/4 都是单表字面查询。\n"
         "第二，模型方差：同一题多跑几次结果会变，所以我们每题跑两次，两次都失败才判失败。\n"
         "第三，宽表多跳：SQL 写得出来，但返回 0 行时分不清是真空还是写错了，整类记入拒答。\n"
         "第四，相对时间：用户给了日期就用他的，只说「最近」才锚定基准日并披露。\n"
         "这四条想说的就一句：做不到的地方，我们写清楚，而不是编个答案凑满。")
set_transition(s, "fade")

# ── P15 封底 ──────────────────────────────────────────
s = prs.slides.add_slide(prs.slide_layouts[6])
s.background.fill.solid()
s.background.fill.fore_color.rgb = RGBColor.from_string(INK)
tb(s, M, 2.10, 11.6, 0.92, "可运行 · 可复现 · 有边界意识", size=44, color=WHITE, bold=True)
tb(s, M, 3.24, 11.0, 0.86,
   "系统在单机上完整可跑；所有指标都来自实际运行，原始结果随包提交；"
   "做不到的部分，我们也写清楚了。", size=16, color="C3CDDD", spacing=1.4)
hline(s, M, 4.48, 4.2, color="2A3B58")
tb(s, M, 4.74, 11.0, 0.32,
   [("2026 年 11 月", {"size": 14, "color": "DCE3EE", "bold": True})], space_after=6)
tb(s, M, 5.14, 11.0, 0.30,
   "计科追梦人　｜　周伟康 · 曹然军 · 陈亭宇 · 阳思宇　｜　指导教师：吴勇、蒋春利",
   size=11.5, color="8A9BB0")
tb(s, M, 6.60, 11.6, 0.30,
   "2026 重庆人工智能竞赛 · 中国移动「九天·梧桐」AI+数据创新赛道 · 赛题一",
   size=11, color="6E8098")
notes(s, "谢谢，请提问。")
set_transition(s, "fade")

OUT.parent.mkdir(parents=True, exist_ok=True)
prs.save(str(OUT))
print(f"已生成：{OUT}  共 {len(prs.slides._sldIdLst)} 页")
