"""把实机截图裁成 PPT 尺寸的素材。

原图存在 ppt_assets/_capture/shots/，本脚本只做裁剪与缩放，不改内容。
输出到 ppt_assets/，文件名与 build_ppt.py 里的引用一致。
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "ppt_assets/_capture/shots"
DST = ROOT / "ppt_assets"

# 目标名: (源文件, 裁剪框 (l,t,r,b) 或 None, 输出宽)
JOBS = {
    # 决策报告：只留「报告头 + 智能编排 + 核心结论 + 子问题1」，一段完整论述
    "shot-report.png": ("s4-report-type-v2.png", (0, 0, 1540, 985), 1200),
    # 表格题库：题目 + 表格预览 + 答案
    "shot-tqa.png": ("s8-tqa-answer.png", (0, 0, 900, 1330), 820),
    # 多数据源：导入弹窗
    "shot-upload.png": ("s9-upload.png", (960, 285, 2230, 1400), 1200),
    # 整页三张（16:9）
    "shot-home.png": ("s1-home.png", None, 1600),
    "shot-fullscreen.png": ("s2-fullscreen.png", None, 1600),
    "shot-dark.png": ("s10-dark.png", None, 1600),
    # 建模指标卡（AI 解读 + 趋势/回测/预测）
    "shot-model.png": ("s5-model-stats.png", None, 1300),
}


def main():
    for name, (src, box, width) in JOBS.items():
        im = Image.open(SRC / src).convert("RGB")
        if box:
            im = im.crop(box)
        h = round(im.height * width / im.width)
        im = im.resize((width, h), Image.LANCZOS)
        out = DST / name
        # 截图含大片纯色，用 PNG 优化存储；照片类才用 JPEG
        im.save(out, "PNG", optimize=True)
        print(f"{name:22} {im.width}x{im.height}  {out.stat().st_size / 1024:.0f}KB")


if __name__ == "__main__":
    main()
