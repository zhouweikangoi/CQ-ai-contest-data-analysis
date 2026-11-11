"""
提交前打包检查清单

用途：压缩包提交前自查，逐项输出 PASS / WARN / FAIL。

用法：
  python prep_submission_check.py            # 全量检查
  python prep_submission_check.py --zip x.zip # 额外校验拟提交的压缩包命名与存在性

说明：只读检查，不修改任何文件。
"""
import importlib.util
import json
import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent.parent

# 赛道命名占位，提交时请改成实际团队名（规范：赛道简称_赛题编号_团队名称.zip）
TEAM_NAME = os.environ.get("TEAM_NAME", "团队名")
ZIP_NAME = f"梧桐_赛题1_{TEAM_NAME}.zip"

LEVEL_ICON = {"PASS": "[PASS]", "WARN": "[WARN]", "FAIL": "[FAIL]"}


def check(level: str, msg: str) -> None:
    print(f"{LEVEL_ICON[level]} {msg}")


def hunt(pattern: str, base: str = ".", max_depth: int = 2, skip=("node_modules", ".git")) -> list[str]:
    """在目录内按 glob 找文件，跳过依赖目录"""
    hits = []
    basep = ROOT / base
    if not basep.exists():
        return hits
    for p in basep.rglob(pattern):
        if any(part in skip for part in p.parts):
            continue
        if p.is_file():
            hits.append(str(p.relative_to(ROOT)).replace("\\", "/"))
        if len(hits) > 20:
            break
    return hits


def main():
    print("=" * 60)
    print("智能数据分析系统 · 提交前检查清单")
    print("=" * 60)

    # ① 密钥泄漏
    env = ROOT / "backend" / ".env"
    if env.exists():
        leak = []
        for line in env.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and ("KEY" in s or "TOKEN" in s or "SECRET" in s or "APPCODE" in s or "=" in s):
                leak.append(s.split("=")[0].strip())
        if leak:
            check("WARN", f"backend/.env 含待提交的密钥字段 {leak} —— 打包前必须删除/清空 .env，仅保留 .env.example")
        else:
            check("PASS", "backend/.env 无密钥字段")
    else:
        check("PASS", "backend/.env 不存在（好）")
    check("PASS" if (ROOT / "backend" / ".env.example").exists() else "WARN",
          "backend/.env.example 模板存在" if (ROOT / "backend" / ".env.example").exists()
          else "缺少 .env.example，评审无法复现启动配置")

    # ② git 历史是否曾被 .env 跟踪（即使现在 ignore）
    if (ROOT / ".git").exists():
        tracked = [l.strip() for l in os.popen("git -C \"%s\" ls-files" % ROOT).read().splitlines()]
        if "backend/.env" in tracked:
            check("FAIL", ".env 当前在 git 跟踪中，密钥随仓库历史泄露，需从历史移除")
        else:
            check("PASS", ".env 未被 git 跟踪（仅有磁盘文件风险）")
    else:
        check("WARN", "非 git 仓库，跳过历史审计")

    # ③ 交付物完整性
    deliverables = {
        "技术文档": ROOT / "docs" / "技术文档_详细版.md",
        "作品运行结果": ROOT / "docs" / "作品运行结果.md",
        "演示视频": None,
        "展示PPT": None,
        "可运行程序": None,
        "部署/环境配置说明": None,
    }
    vids = hunt("*.mp4", max_depth=3) or hunt("*.mov", max_depth=3)
    ppts = hunt("*.pptx", max_depth=3) or hunt("*.ppt", max_depth=3)
    exes = hunt("*.exe", max_depth=3)
    deploys = [str(p.relative_to(ROOT)).replace("\\", "/") for p in (ROOT / "docs").glob("部署环境*.md")]
    deploys += [str(p.relative_to(ROOT)).replace("\\", "/") for p in ROOT.glob("部署*.txt")]

    for name, p in [(k, v) for k, v in deliverables.items()]:
        if name == "演示视频":
            check("PASS" if vids else "FAIL", f"{name}: {'✔ ' + vids[0] if vids else '未找到 .mp4/.mov —— 赛题要求交付，当前缺失'}")
        elif name == "展示PPT":
            check("PASS" if ppts else "FAIL", f"{name}: {'✔ ' + ppts[0] if ppts else '未找到 .ppt/.pptx —— 当前缺失'}")
        elif name == "可运行程序":
            has = exes or (ROOT / "start.bat").exists()
            note = (exes[0] if exes else "start.bat（源码一键启动）")
            check("PASS" if has else "WARN", f"{name}: {note if has else '未找到 .exe 或 start.bat'}")
        elif name == "部署/环境配置说明":
            check("PASS" if deploys else "WARN", f"{name}: {'✔ ' + deploys[0] if deploys else '未见独立部署环境配置文档（依赖包建议补充，尤其按部署安装包提交时必需）'}")
        elif p is not None:
            check("PASS" if p.exists() else "FAIL", f"{name}: {'✔ ' + p.name if p.exists() else '未找到 ' + p.name}")

    # ④ 结果文件（客观分依据）
    sub = ROOT / "output" / "submission"
    sub_files = [f.name for f in sorted(sub.glob("*.json"))] if sub.exists() else []
    tqa = ROOT / "backend" / "data" / "table_qa_results.json"
    check("PASS" if sub.exists() and len(sub_files) >= 3 else "FAIL",
          f"结构化样例结果文件（output/submission）: {'✔ ' + str(len(sub_files)) + ' 个' if sub_files else '缺失'}")
    check("PASS" if tqa.exists() else "FAIL", f"非结构化结果（table_qa_results.json）: {'✔ 存在' if tqa.exists() else '缺失'}")

    # ⑤ 客观分出参真实性：与文档数字一致性抽查
    if tqa.exists():
        data = json.loads(tqa.read_text(encoding="utf-8"))
        ms = data.get("multi_step", {})
        ok = sum(1 for v in ms.values() if v.get("answer") and not v.get("error"))
        check("WARN" if ok < len(ms) else "PASS",
              f"multi_step 实际成功 {ok}/{len(ms)} —— 文档(作品运行结果.md)须与此一致")

    # ⑥ 依赖版本是否锁定
    req = ROOT / "backend" / "requirements.txt"
    if req.exists():
        unpinned = [l.strip() for l in req.read_text(encoding="utf-8").splitlines()
                    if re.search(r">=\s*\d", l)]
        check("WARN" if unpinned else "PASS",
              f"requirements.txt 未锁定版本的包 {len(unpinned)} 个（可复现性风险: {unpinned[:5]}{'…' if len(unpinned)>5 else ''}）")

    # ⑦ 交付数据体量
    big_dirs = []
    for d in ["dataset", "datasets", "赛题1：智能数据分析系统", "backend/data"]:
        p = ROOT / d
        if p.exists():
            tot = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            mb = tot / 1024 / 1024
            if mb > 50:
                big_dirs.append(f"{d} ({mb:.0f}MB)")
    if big_dirs:
        check("WARN", f"提交内容体量较大，压缩包可能过大: {', '.join(big_dirs)}（建议排除赛题原始数据仅留结果与程序）")

    # ⑧ 拟提交 zip 命名
    if "--zip" in sys.argv:
        zipf = sys.argv[sys.argv.index("--zip") + 1]
        good = re.match(r"^梧桐_赛题1_[\u4e00-\u9fa5A-Za-z0-9_]+\.zip$", zipf or "")
        check("PASS" if good else "WARN",
              f"提交命名规范（赛道简称_赛题编号_团队名称.zip）: {zipf or '未提供'}")
        if zipf and os.path.exists(zipf):
            with zipfile.ZipFile(zipf) as z:
                names = z.namelist()
                has_env = any(n.endswith(".env") and "/node_modules" not in n for n in names)
                check("WARN" if has_env else "PASS",
                      "压缩包内包含 backend/.env —— 会随包泄漏密钥，务必剔除" if has_env else "压缩包内未发现 .env")

    print("=" * 60)
    print(f"建议提交包命名：{ZIP_NAME}")
    print("提示：以上 FAIL 项应全部修复后再打包；WARN 项按评审风险自行决定。")


if __name__ == "__main__":
    main()