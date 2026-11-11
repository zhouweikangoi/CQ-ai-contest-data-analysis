# -*- coding: utf-8 -*-
"""用本机 PowerPoint 把 pptx 导出为逐页 PNG（视觉验收用）。

用法：python scripts/pptx_to_png.py <pptx> [out_dir] [width]
"""
from __future__ import annotations

import pathlib
import sys

import win32com.client

pptx = pathlib.Path(sys.argv[1]).resolve()
out = pathlib.Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else pptx.parent / "render"
width = int(sys.argv[3]) if len(sys.argv) > 3 else 1600
out.mkdir(parents=True, exist_ok=True)

app = win32com.client.Dispatch("PowerPoint.Application")
pres = None
try:
    pres = app.Presentations.Open(str(pptx), ReadOnly=True, WithWindow=False)
    pres.Export(str(out), "PNG", width, int(width * pres.PageSetup.SlideHeight / pres.PageSetup.SlideWidth))
    n = pres.Slides.Count
finally:
    if pres is not None:
        pres.Close()
    app.Quit()

files = sorted(out.glob("*.PNG")) + sorted(out.glob("*.png"))
print(f"导出 {n} 页 → {out}")
for f in files:
    print(" ", f.name)
