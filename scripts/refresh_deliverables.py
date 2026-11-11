# -*- coding: utf-8 -*-
"""重新生成技术文档与展示 PPT，并在目标文件被 Word/PowerPoint 占用时自动重试替换。

痛点：把 docs/技术文档.docx 或 PPT 开着审阅时，生成脚本会因文件锁直接失败。
本脚本先生成到临时文件，再原子替换；替换失败（文件仍被占用）则重试若干次，
最终失败的会明确列出，告诉你关掉哪个程序后再跑一次。

用法：python scripts/refresh_deliverables.py [--retry 6] [--wait 5]
"""
from __future__ import annotations

import argparse
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
TPL = pathlib.Path("E:/吴组/“九天·梧桐”AI+数据创新赛道-技术文档模板 (1).docx")
DOCX = ROOT / "docs" / "技术文档.docx"
PPTX = ROOT / "docs" / "展示PPT_智能数据分析系统.pptx"


def run(cmd: list[str]) -> None:
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True)
    out = (r.stdout or b"").decode("utf-8", "replace")
    err = (r.stderr or b"").decode("utf-8", "replace")
    for line in (out.strip().splitlines() + err.strip().splitlines())[-4:]:
        print("   ", line)
    if r.returncode != 0:
        raise SystemExit(f"❌ 命令失败：{' '.join(cmd)}")


def swap(tmp: pathlib.Path, target: pathlib.Path, retry: int, wait: int) -> bool:
    for i in range(1, retry + 1):
        try:
            os.replace(tmp, target)          # Windows 上目标被占用会抛 PermissionError
            print(f"   ✅ 已更新 {target.relative_to(ROOT)}")
            return True
        except PermissionError:
            print(f"   … 第 {i}/{retry} 次替换失败（文件被占用），{wait}s 后重试")
            time.sleep(wait)
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--retry", type=int, default=6)
    ap.add_argument("--wait", type=int, default=5)
    args = ap.parse_args()

    tmp_docx = DOCX.with_suffix(".tmp.docx")
    tmp_pptx = PPTX.with_suffix(".tmp.pptx")

    print("[1/2] 生成技术文档（含业务流程图与技术架构图）")
    run([sys.executable, "scripts/make_doc_figures.py"])
    run([sys.executable, "scripts/build_tech_doc.py", str(TPL), str(tmp_docx)])

    print("[2/2] 生成展示 PPT")
    run([sys.executable, "scripts/build_ppt.py", str(tmp_pptx)])

    print("\n替换到 docs/（若被 Office 占用会自动重试）")
    ok_docx = swap(tmp_docx, DOCX, args.retry, args.wait)
    ok_pptx = swap(tmp_pptx, PPTX, args.retry, args.wait)

    for tmp in (tmp_docx, tmp_pptx):
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    if ok_docx and ok_pptx:
        print("\n✅ 交付物已刷新")
        return 0
    print("\n⚠ 以下文件仍在被占用，请关闭后重新运行：")
    if not ok_docx:
        print("   - docs/技术文档.docx      （可能在 Word 中打开）")
    if not ok_pptx:
        print("   - docs/展示PPT_智能数据分析系统.pptx（可能在 PowerPoint 中打开）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
