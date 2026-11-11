# -*- coding: utf-8 -*-
"""把交付物从仓库同步到「提交版」文件夹，并校验内容一致。

背景：提交夹里的附件是手工复制的，很容易出现"改了源文件、忘了重拷"导致交到旧版
（实际发生过：PPT/部署说明在提交夹里是旧版本）。本脚本把这一步自动化：
以仓库为准单向复制，复制后逐字节比对，不一致会报错退出。

提交夹默认 dist_submit/智能数据分析系统提交版/，可用 --dir 指定。
赛题组要求所有附件放一个压缩包，因此这里只做"同步"，不生成压缩包。

用法：
  python scripts/sync_submission_folder.py                # 同步
  python scripts/sync_submission_folder.py --check        # 只检查是否一致，不改文件
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_SUB = ROOT / "dist_submit" / "智能数据分析系统提交版"

# 源文件 → 提交夹内的文件名
# 只放赛题要求的五件交付物（技术文档 / 演示视频 / 可运行程序+部署说明 / 运行结果 / 展示PPT）；
# 内部文档（技术文档详细版、演示视频分镜脚本）已在 zip 的 docs/ 内，不再单独摆在顶层。
ITEMS = [
    ("docs/技术文档.docx", "技术文档.docx"),                     # 一、作品技术文档
    ("docs/展示PPT_智能数据分析系统.pptx", "展示PPT_智能数据分析系统.pptx"),   # 五、展示 PPT
    ("docs/作品运行结果.md", "作品运行结果.md"),                  # 四、作品运行结果
    ("docs/部署环境配置说明.md", "部署环境配置说明.md"),           # 三、部署环境配置说明
    ("dist_submit/梧桐_1_匿名.zip", "梧桐_1_匿名.zip"),           # 三、可运行程序（含源码+数据+文档）
    # 二、作品演示视频（演示视频.mp4）由人工提供，脚本不动
]
# 手工提供、脚本不动（复制进来后应保持在提交夹里；缺了只提示，不算错误）
KEEP = ["演示视频.mp4", "作品封面.png"]


def md5(p: pathlib.Path) -> str:
    h = hashlib.md5()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(DEFAULT_SUB), help="提交版文件夹")
    ap.add_argument("--check", action="store_true", help="只检查一致性，不复制")
    args = ap.parse_args()

    sub = pathlib.Path(args.dir)
    if not sub.is_dir():
        print(f"❌ 提交夹不存在：{sub}")
        return 1
    print(f"提交夹：{sub}\n")

    missing_src, stale, ok = [], [], []
    for src_rel, name in ITEMS:
        src, dst = ROOT / src_rel, sub / name
        if not src.exists():
            missing_src.append(src_rel)
            print(f"  ❌ 源文件缺失 {src_rel}")
            continue
        if not dst.exists():
            stale.append(name)
            print(f"  ⬆ 提交夹缺少 {name}")
            continue
        if md5(src) == md5(dst):
            ok.append(name)
            print(f"  ✅ 一致 {name}")
        else:
            stale.append(name)
            print(f"  ⚠ 内容过期 {name}")

    if not args.check and stale:
        print("\n开始同步 …")
        for src_rel, name in ITEMS:
            src, dst = ROOT / src_rel, sub / name
            if src.exists() and name in stale:
                shutil.copy2(src, dst)
                print(f"  已刷新 {name}  ({src.stat().st_size/1024:.0f} KB)")

    print("\n手工提供的附件（脚本不动）：")
    for k in KEEP:
        p = sub / k
        if p.exists():
            print(f"  ✅ {k}  {p.stat().st_size/1024/1024:.1f} MB")
        else:
            print(f"  － {k}（提交夹中没有；若不需要可忽略）")

    if missing_src:
        print(f"\n❌ 有 {len(missing_src)} 个源文件缺失，请先补齐：{missing_src}")
        return 1
    if stale and args.check:
        print(f"\n⚠ 有 {len(stale)} 个附件与源文件不一致（用不带 --check 的方式同步）")
        return 1
    if stale:
        # 同步后复检
        bad = [n for s, n in ITEMS if (ROOT / s).exists()
               and (sub / n).exists() and md5(ROOT / s) != md5(sub / n)]
        if bad:
            print(f"\n❌ 同步后仍不一致：{bad}")
            return 1
    print("\n✅ 提交夹与仓库一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
