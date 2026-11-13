"""
提交压缩包打构建脚本（按官方命名规则 + 交付物完整性校验）

命名规则：赛道简称_赛题编号_团队名称.zip（例：梧桐_1_XX队.zip）

包含：作品技术文档 / 演示视频 / 可运行程序（源码 + 启动脚本 + 部署说明）/ 展示 PPT / 作品运行结果
默认同时**带上三个赛题域数据库**（评审解压即可运行、免导入），可用 --no-db 走精简包
（此时评审需按《部署环境配置说明》1.5 节用赛题数据重建库）。

用法：
  python scripts/pack_submission.py --team 队伍名
  python scripts/pack_submission.py --team 队伍名 --track-abbr 梧桐 --no-db
  python scripts/pack_submission.py --team 队伍名 --with-exe      # 额外打包 Windows 安装包（约 +215MB）
  python scripts/pack_submission.py --team 队伍名 --dry-run       # 只校验与列清单，不生成 zip
"""
import argparse
import fnmatch
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.stdout.reconfigure(encoding="utf-8")

# 运行必需：非结构化表格题库要读这些 md；数据库按 --no-db 决定是否包含
NONSTRUCTURED = ROOT / "赛题1：智能数据分析系统" / "非结构化数据"
STRUCTURED_RAW = ROOT / "赛题1：智能数据分析系统" / "结构化数据"

DB_WHITELIST = ["finance.db", "healthcare.db", "telecom.db",
                "bank_marketing.db", "lmcc.db", "成绩.db"]
DB_EXCLUDE = ["sample.db", "dirty_test.db", "ghost_test.db", "ghost_api.db"]

# 目录级排除（含子目录）
EXCLUDE_DIRS = [
    ".git", ".idea", ".zcode", ".pytest_cache", "__pycache__", ".agents",
    "node_modules", "archive", "datasets", "output/_measure",
    "frontend/test-results", "frontend/playwright-report",
    "frontend_tmp", "smart-data-assistant", ".trae-html-share-packages",
    "venv", ".venv",                   # 虚拟环境（几 GB 且含本机绝对路径，脚本会在评审机重建）
    "backend/data/uploads",
    "dist_submit",                     # 打包产物目录（含成品 zip 与逐页渲染图）
    "ppt_assets",                      # PPT 截图素材
]
# 注 1：backend/data/rag_index 故意不排除（22MB）——随包可让评审端免下载 GB 级模型
# 注 2：frontend/release 故意不排除——是否入包由 --no-exe 在 collect() 里控制
#       （若列进 EXCLUDE_DIRS，排除判断会先短路，--no-exe 开关永远失效）
# 注 3：赛题1：智能数据分析系统/结构化数据 同理，由 --with-raw 控制
EXCLUDE_GLOBS = [
    "*.log", "*.pyc", "*.bak", "*.bak-*",      # *.bak-* = 带时间戳的时点备份（PPT 改造前留的）
    ".env", ".env.*", "~$*",
    "backend/.env.bak*", "*.tmp",
    "_probe_*.py",                              # 一次性数据探测脚本，评审无价值
    "作品封面_匿名.png",                        # 初赛盲评用的派生封面，决赛不匿名后无意义
]
# 交付物必需项（缺失即 FAIL）
REQUIRED_ITEMS = {
    "作品技术文档（官方模板 docx）": ["docs/技术文档.docx"],
    "作品技术文档（详细版）": ["docs/技术文档_详细版.md"],
    "作品运行结果": ["docs/作品运行结果.md"],
    "部署环境配置说明": ["docs/部署环境配置说明.md"],
    "可运行程序（一键启动脚本）": ["一键启动_网页版.bat", "一键启动_悬浮球.bat"],
    "可运行程序（源码入口）": ["backend/main.py", "启动项目.bat"],
    "前端产物（网页版）": ["frontend/dist/index.html"],
    "桌面悬浮球（免安装版）": ["frontend/release/win-unpacked/智能数据分析助手.exe"],
    "桌面悬浮球（安装包）": ["frontend/release/智能数据分析助手 Setup *.exe"],
    "评审专用配置模板": ["backend/.env.review"],
    "结构化提交文件": ["output/submission/finance.json",
                       "output/submission/healthcare.json",
                       "output/submission/telecom.json"],
    "非结构化提交文件": ["output/题一_非结构化/table_query_result.json",
                         "output/题一_非结构化/multi_step_result.json",
                         "output/题一_非结构化/domain_ops_result.json"],
    "全量运行结果（按 id 对应 1467 题）": ["output/作品运行结果/00_说明.md",
                                          "output/作品运行结果/作品运行结果.xlsx",
                                          "output/作品运行结果/作品运行结果.html"],
    "展示 PPT": ["docs/展示PPT_智能数据分析系统.pptx"],
    "技术文档插图": ["docs/figures/fig1_business_flow.png",
                     "docs/figures/fig2_architecture.png"],
    "第三方声明": ["docs/THIRD_PARTY.md"],
    "演示回放（断网兜底）": ["一键启动_演示模式.bat",
                            "scripts/demo_questions.json",
                            "backend/data/demo_replay.json"],
}
# 人为提供（脚本不生成，缺失只 WARN）
SOFT_ITEMS: dict[str, list[str]] = {}

# 评审专用 .env：以 backend/.env.review 为源，打包时改名成包内 backend/.env
ENV_SRC = "backend/.env.review"
ENV_DST = "backend/.env"


def _exists(rel_pattern: str) -> bool:
    """必需项是否存在；含 * 的按通配匹配（例如带版本号的安装包文件名）。"""
    if "*" in rel_pattern:
        return any(ROOT.glob(rel_pattern))
    return (ROOT / rel_pattern).exists()


def _match_excluded(rel: Path) -> bool:
    posix = rel.as_posix()
    # 密钥模板必须随包提交（部署说明要求评审据此填写 .env），优先放行
    if rel.name in (".env.example", ".env.template", ".env.sample"):
        return False
    # 评审专用 .env：源文件放行（打包时改名），其真实内容不入 git
    if posix == ENV_SRC:
        return False
    parts = rel.parts[:-1]          # 只看目录部分
    for d in EXCLUDE_DIRS:
        if "/" in d:                # 形如 output/_measure、backend/data/rag_index
            if posix == d or posix.startswith(d + "/"):
                return True
        elif d in parts:            # 简单目录名：出现在任意层级即排除（node_modules 等）
            return True
    for g in EXCLUDE_GLOBS:
        if fnmatch.fnmatch(rel.name, g):
            return True
    # 数据库白名单 + 同目录的 -shm/-wal 边车文件（否则会混进无主残留）
    if posix.startswith("backend/data/"):
        stem = rel.name
        for side in ("-shm", "-wal", "-journal"):
            if stem.endswith(side) and Path(stem[: -len(side)]).suffix == ".db":
                return True
        if rel.suffix == ".db" and rel.name in DB_EXCLUDE:
            return True
    if rel.suffix in (".mp4", ".pptx", ".zip"):
        return False          # 交付物本体永不排除
    return False


def collect(include_db: bool, with_exe: bool, with_raw: bool) -> list[Path]:
    files: list[Path] = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if _match_excluded(rel):
            continue
        rels = rel.as_posix()
        if rels.startswith("backend/data/") and p.suffix == ".db":
            if not include_db or p.name not in DB_WHITELIST:
                continue
        if rels.startswith("frontend/release") and not with_exe:
            continue
        if rels.startswith("赛题1：智能数据分析系统/结构化数据/") and not with_raw:
            continue
        files.append(rel)
    return sorted(files)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--team", default="匿名", help="团队名称（用于 zip 命名；赛事要求匿名时保持默认）")
    ap.add_argument("--track-abbr", default="梧桐", help="赛道简称（默认 梧桐，按官方简称为准）")
    ap.add_argument("--prob-no", default="1", help="赛题编号（默认 1）")
    ap.add_argument("--out", default=str(ROOT / "dist_submit"), help="输出目录")
    ap.add_argument("--no-db", action="store_true", help="精简包：不带数据库（评审需自行导入）")
    ap.add_argument("--no-exe", action="store_true",
                    help="不含桌面安装包（默认包含，约 +150MB；去掉后评审只能用网页版）")
    ap.add_argument("--with-raw", action="store_true", help="额外打包赛题原始 xlsx（约 85MB）")
    ap.add_argument("--dry-run", action="store_true", help="只校验与列清单")
    args = ap.parse_args()

    print("=" * 70)
    print("提交包完整性校验")
    print("=" * 70)
    fail = 0
    for label, paths in REQUIRED_ITEMS.items():
        miss = [p for p in paths if not _exists(p)]
        print(f"  {'✅' if not miss else '❌'} {label}" + (f"  缺失: {miss}" if miss else ""))
        fail += len(miss)
    for label, paths in SOFT_ITEMS.items():
        hint = "、".join(paths)
        print(f"  ⚠️  {label}（可选，放这里: {hint}）")

    # 评审专用 key 校验：缺失或仍是占位值则阻止打包
    env_ok = False
    env_path = ROOT / ENV_SRC
    if not env_path.exists():
        print(f"  ❌ 评审专用配置 {ENV_SRC} 不存在：评审将拿不到可用的接口 Key")
        fail += 1
    else:
        txt = env_path.read_text(encoding="utf-8", errors="ignore")
        key_line = next((l for l in txt.splitlines()
                         if l.strip().startswith("DEEPSEEK_API_KEY=")), "")
        key_val = key_line.split("=", 1)[1].strip() if "=" in key_line else ""
        if not key_val or "your" in key_val.lower() or "xxx" in key_val.lower():
            print(f"  ❌ {ENV_SRC} 里的 DEEPSEEK_API_KEY 仍是占位值")
            fail += 1
        else:
            env_ok = True
            print(f"  ✅ 评审专用 Key 已配置（将在包内以 {ENV_DST} 出现）")

    with_exe = not args.no_exe
    files = collect(include_db=not args.no_db, with_exe=with_exe, with_raw=args.with_raw)
    total = sum((ROOT / f).stat().st_size for f in files)
    mode = "精简（无数据库）" if args.no_db else "含数据库"
    mode += " + 桌面安装包" if with_exe else "（不含桌面安装包）"
    print(f"\n  待打包: {len(files)} 个文件，未压缩 {total/1e6:.0f} MB（模式：{mode}）")
    top: dict[str, int] = {}
    for f in files:
        top[f.parts[0]] = top.get(f.parts[0], 0) + 1
    print("  顶层构成:", ", ".join(f"{k}({v})" for k, v in sorted(top.items())))

    if args.dry_run:
        print("\n[dry-run] 未生成 zip")
        return
    if fail:
        print(f"\n❌ 有 {fail} 项必需交付物缺失，仍会打包（请补齐后重打）")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    zip_name = f"{args.track_abbr}_{args.prob_no}_{args.team}.zip"
    zip_path = out_dir / zip_name
    root_in_zip = f"{args.track_abbr}_{args.prob_no}_{args.team}"
    t0 = time.time()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for i, rel in enumerate(files, 1):
            # 评审专用配置以 backend/.env 的形式落包（评审解压即用，无需再改配置）
            archive = f"{root_in_zip}/{ENV_DST}" if rel.as_posix() == ENV_SRC \
                else f"{root_in_zip}/{rel.as_posix()}"
            z.write(ROOT / rel, arcname=archive)
            if i % 200 == 0:
                print(f"    … {i}/{len(files)}")
    print(f"\n✅ 已生成: {zip_path}")
    print(f"   压缩后 {zip_path.stat().st_size/1e6:.0f} MB（耗时 {time.time()-t0:.0f}s）")
    print(f"   命名规则: {zip_name}（赛道简称_赛题编号_团队名称.zip）")
    if env_ok:
        print(f"   ⚠ 包内含 API Key（{ENV_SRC} → 包内 {ENV_DST}，按设计随包提供；"
              f"赛后在模型平台作废该 Key）")


if __name__ == "__main__":
    main()
