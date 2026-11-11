# -*- coding: utf-8 -*-
"""用本机 Word 把 docx 转成 PDF（用于排版检查与交付预览）。

用法：python scripts/docx_to_pdf.py <docx> [pdf输出路径]
"""
from __future__ import annotations

import pathlib
import sys

import win32com.client

src = pathlib.Path(sys.argv[1]).resolve()
dst = pathlib.Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else src.with_suffix(".pdf")
dst.parent.mkdir(parents=True, exist_ok=True)

app = win32com.client.Dispatch("Word.Application")
app.Visible = False
app.DisplayAlerts = 0
doc = None
try:
    doc = app.Documents.Open(str(src), ReadOnly=True, AddToRecentFiles=False)
    doc.SaveAs(str(dst), FileFormat=17)      # 17 = wdFormatPDF
    pages = doc.ComputeStatistics(2)         # 2 = wdStatisticPages
finally:
    if doc is not None:
        doc.Close(SaveChanges=0)
    app.Quit()

print(f"已导出 PDF：{dst}  共 {pages} 页")
