# -*- coding: utf-8 -*-
"""生成四个启动脚本（两个评审用 + 两个开发用）。

评审用（包根目录，中文，GBK 编码）：
  一键启动_网页版.bat    起后端 + 打开浏览器（免 Node / 免 npm / 免 Electron）
  一键启动_悬浮球.bat    同上，再拉起 Electron 桌面悬浮球
开发用（包根目录，需要 Node.js）：
  启动项目.bat           后端 + vite dev(5173) + 悬浮球 dev
  清理并启动.bat         释放端口 + 清缓存 + 后端 + vite dev

为什么不直接写 .bat，而用生成器 —— 下面每条都是本项目真实踩过的坑：
1. 中文 .bat 必须以 GBK 保存并在脚本内 chcp 936，否则中文 Windows 上会乱码。
2. 路径里的 \\t / \\v / \\a 极易被当成转义而变成控制字符：旧的 启动项目.bat 里
   backend\\venv\\Scripts\\activate.bat 就变成了 backend<VT>env\\Scripts<BEL>ctivate.bat，
   导致 venv 探测恒为假、一律回退系统 Python（照文档建了 venv 的人必然启动失败）。
   本生成器在写出前逐字节扫描控制字符（含 TAB）并拒绝写入。
3. 延时不用 timeout.exe：它在 stdin 被重定向时直接报错，且裸 timeout 会被
   Git/WSL 的 coreutils 同名命令抢走（评审若是开发者就会踩到）。统一用绝对路径 ping。
4. 顺带规避其它 cmd 陷阱：命令用相对路径以避免 cmd /k 的嵌套引号问题；
   echo 里不出现 | 与 ^|；.bat 必须 CRLF 换行（LF 会让 cmd 按字节偏移错位执行）。

用法：python scripts/gen_launchers.py
"""
from __future__ import annotations

import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent

# 关键依赖的导入名，用于判断「系统 Python 是否已具备完整依赖」
DEPS_IMPORTS = ("fastapi,uvicorn,sqlparse,dotenv,openpyxl,pandas,numpy,"
                "jieba,rank_bm25,chromadb,sentence_transformers,httpx,anthropic")

# 延时命令：绝对路径 ping，n 秒 ≈ "ping -n (n+1)"
SLEEP_TEMPLATE = '"%SystemRoot%\\System32\\ping.exe" -n {n} 127.0.0.1 >nul'


def sleep(seconds: int) -> str:
    return SLEEP_TEMPLATE.format(n=seconds + 1)


# ══════════════ 评审用：一键启动（共用主体）══════════════
COMMON = r"""@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ====== 智能数据分析系统 - {TITLE} ======
echo.

REM ---------- 0. 运行位置检查 ----------
if not exist "backend\main.py" (
  echo [错误] 未找到 backend\main.py
  echo        请将本脚本与 backend、frontend 目录放在同一层后再运行。
  echo.
  pause
  exit /b 1
)
if not exist "frontend\dist\index.html" (
  echo [错误] 未找到前端构建产物 frontend\dist
  echo        请确认压缩包已完整解压。
  echo.
  pause
  exit /b 1
)

REM ---------- 1. 检测 Python ----------
set "PY="
where python >nul 2>&1 && set "PY=python"
if not defined PY (
  where py >nul 2>&1 && set "PY=py"
)
if not defined PY (
  echo [错误] 未检测到 Python。
  echo        本作品需要 Python 3.10 或更高版本。
  echo        下载地址 https://www.python.org/downloads/
  echo        安装时请务必勾选 Add Python to PATH，然后重新运行本脚本。
  echo.
  pause
  exit /b 1
)
for /f "tokens=2" %%v in ('%PY% --version 2^>^&1') do set "PYVER=%%v"
echo [1/5] 已检测到 Python !PYVER!
if not "!PYVER:~0,3!"=="3.1" (
  echo        提示：本作品在 Python 3.10 上开发验证，若运行异常请改用 3.10 及以上版本。
)

REM ---------- 2. 选择 Python 运行环境 ----------
REM 优先级：项目虚拟环境 > 已装齐依赖的系统 Python > 新建虚拟环境
set "VENV_PY=%~dp0backend\venv\Scripts\python.exe"
set "DEPS_MARK=%~dp0backend\venv\.deps_ok"
set "USING_SYS="
if exist "%VENV_PY%" (
  echo [2/5] 使用项目虚拟环境 backend\venv
) else (
  %PY% -c "import {DEPS_IMPORTS}" >nul 2>&1
  if not errorlevel 1 (
    set "USING_SYS=1"
    echo [2/5] 检测到系统 Python 已具备全部依赖，直接使用
  ) else (
    echo [2/5] 首次运行，正在创建虚拟环境 backend\venv ...
    %PY% -m venv "%~dp0backend\venv"
    if errorlevel 1 (
      echo [错误] 创建虚拟环境失败。请确认 Python 安装完整。
      echo.
      pause
      exit /b 1
    )
  )
)

REM ---------- 3. 安装依赖（仅虚拟环境需要）----------
if defined USING_SYS (
  echo [3/5] 依赖已就绪
) else (
  if exist "%DEPS_MARK%" (
    echo [3/5] 依赖已就绪
  ) else (
    echo [3/5] 正在安装依赖...
    echo       注意：首次安装需下载约 300-500 MB（含向量模型运行库 torch），
    echo             安装后占磁盘约 1.4 GB，视网速可能需要 5-20 分钟，请勿关闭本窗口。
    "%VENV_PY%" -m pip install --upgrade pip -q
    "%VENV_PY%" -m pip install -r "%~dp0backend\requirements.txt" -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
      echo [提示] 镜像源安装失败，改用官方源重试...
      "%VENV_PY%" -m pip install -r "%~dp0backend\requirements.txt"
    )
    if errorlevel 1 (
      echo [错误] 依赖安装失败，请检查网络后重新运行本脚本。
      echo.
      pause
      exit /b 1
    )
    type nul > "%DEPS_MARK%"
    echo       依赖安装完成。
  )
)

REM ---------- 4. 准备配置文件 ----------
if not exist "%~dp0backend\.env" (
  if exist "%~dp0backend\.env.review" (
    copy /y "%~dp0backend\.env.review" "%~dp0backend\.env" >nul
    echo [4/5] 已生成 backend\.env（评审专用配置，含可用接口 Key）
  ) else (
    copy /y "%~dp0backend\.env.example" "%~dp0backend\.env" >nul
    echo [4/5] 已从模板生成 backend\.env
    echo       注意：请用记事本打开 backend\.env 填入 DEEPSEEK_API_KEY 后再提问，
    echo             否则问答功能不可用（提交的结果文件仍可离线核对）。
  )
) else (
  echo [4/5] 已存在 backend\.env
)

REM ---------- 5. 启动后端 ----------
set "ALREADY="
netstat -ano | findstr ":8000 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 (
  set "HC=0"
  for /f %%c in ('powershell -NoProfile -Command "try{(Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 http://127.0.0.1:8000/api/health).StatusCode}catch{0}"') do set "HC=%%c"
  if "!HC!"=="200" (
    set "ALREADY=1"
    echo [5/5] 检测到后端已在 8000 端口运行，直接使用。
  ) else (
    echo [错误] 端口 8000 已被其它程序占用，且不是本系统的后端。
    echo        请先释放 8000 端口再重新运行本脚本：
    echo          用 netstat -ano 找到占用 8000 的进程 PID
    echo          再执行 taskkill /F /PID 该PID
    echo.
    pause
    exit /b 1
  )
)
if not defined ALREADY (
  echo [5/5] 正在启动后端服务...
  if defined USING_SYS (
    start "智能数据分析系统-后端" cmd /k "python backend\main.py"
  ) else (
    start "智能数据分析系统-后端" cmd /k "backend\venv\Scripts\python.exe backend\main.py"
  )
  echo       等待后端就绪（最多 45 秒）...
  set "UP="
  for /l %%i in (1,1,45) do (
    if not defined UP (
      call :checkport
      if not defined UP {SLEEP1}
    )
  )
  if not defined UP (
    echo [错误] 后端在 45 秒内未就绪，请查看新打开的「智能数据分析系统-后端」窗口中的报错。
    echo.
    pause
    exit /b 1
  )
)
echo       后端已就绪。
echo.
echo ====== 启动完成 ======
echo   网页版地址: http://127.0.0.1:8000
{EXTRA}echo   停止服务: 关闭「智能数据分析系统-后端」窗口即可。
echo.
pause
exit /b 0

:checkport
netstat -ano | findstr ":8000 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 set "UP=1"
exit /b
"""

WEB_EXTRA = r"""echo   正在打开浏览器...
start "" http://127.0.0.1:8000
echo   使用提示: 无需安装 Node.js；若浏览器未自动打开，手动访问上面的地址即可。
"""

DESKTOP_EXTRA = r"""echo.
echo 正在打开桌面悬浮球...
set "BALL=%~dp0frontend\release\win-unpacked\智能数据分析助手.exe"
if exist "%BALL%" (
  start "智能数据分析系统-悬浮球" "%BALL%"
  echo   悬浮球说明:
  echo     出现在屏幕右侧中部，按住小球可拖动位置；
  echo     全局快捷键 Ctrl+Alt+Space 呼出或隐藏；
  echo     托盘图标右键可「在浏览器打开网页版」或「退出项目」。
) else (
  echo [提示] 未找到打包好的悬浮球程序 frontend\release\win-unpacked
  if exist "%~dp0frontend\node_modules\electron" (
    echo        改用开发模式启动（需要 Node.js）...
    start "智能数据分析系统-悬浮球" cmd /k "cd frontend && npm run desktop"
  ) else (
    echo        网页版不受影响，仍可通过 http://127.0.0.1:8000 使用。
  )
)
echo   使用提示: 网页版可随时在浏览器打开 http://127.0.0.1:8000（与悬浮球共用同一后端）。
"""


# ══════════════ 开发用脚本（需要 Node.js）══════════════
DEV_HEADER = r"""@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ====== {TITLE} ======
echo 提示：本脚本为开发模式，需要 Node.js。
echo       评审或普通使用请改运行 一键启动_网页版.bat / 一键启动_悬浮球.bat
echo.

if not exist "backend\main.py" (
  echo [错误] 未找到 backend\main.py，请将本脚本放在项目根目录运行。
  echo.
  pause
  exit /b 1
)

REM ---------- 选择 Python：优先项目虚拟环境，其次系统 Python ----------
set "VENV_PY=%~dp0backend\venv\Scripts\python.exe"
set "USING_SYS="
if not exist "%VENV_PY%" (
  set "USING_SYS=1"
  echo [提示] 未找到 backend\venv，改用系统 Python 运行后端。
  echo        如需虚拟环境，请运行 一键启动_网页版.bat 自动创建。
)
if defined USING_SYS (
  set "RUN_BACKEND=python backend\main.py"
) else (
  set "RUN_BACKEND=backend\venv\Scripts\python.exe backend\main.py"
)

REM ---------- 结束上次残留的服务窗口 ----------
taskkill /f /fi "WINDOWTITLE eq 智能数据分析系统-后端*" >nul 2>&1
taskkill /f /fi "WINDOWTITLE eq 智能数据分析系统-前端*" >nul 2>&1
taskkill /f /fi "WINDOWTITLE eq 智能数据分析系统-悬浮球*" >nul 2>&1
{SLEEP2}
"""

DEV_START = DEV_HEADER + r"""
REM ---------- 启动后端 ----------
echo [1/3] 启动后端 8000 ...
start "智能数据分析系统-后端" cmd /k "%RUN_BACKEND%"
{SLEEP3}

REM ---------- 启动前端开发服务器 ----------
echo [2/3] 启动前端 5173 ...
start "智能数据分析系统-前端" cmd /k "cd frontend && npm run dev"
{SLEEP8}

REM ---------- 启动悬浮球（开发模式，连接 5173）----------
echo [3/3] 启动桌面悬浮球 ...
start "智能数据分析系统-悬浮球" cmd /k "cd frontend && npm run desktop"

echo.
echo 前端开发地址: http://localhost:5173
echo 后端接口    : http://127.0.0.1:8000
echo 三个窗口请保持打开（可最小化）。
echo.
pause
"""

DEV_CLEAN = DEV_HEADER + r"""
REM ---------- 1. 按 PID 释放 8000 / 5173 ----------
for %%p in (8000 5173) do (
  for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%%p " ^| findstr LISTENING') do (
    echo [清理] 结束占用 %%p 端口的进程 PID %%a
    taskkill /F /PID %%a >nul 2>&1
  )
)
{SLEEP1}

REM ---------- 2. 清理缓存 ----------
for /d /r backend %%d in (__pycache__) do @if exist "%%d" rd /s /q "%%d"
if exist "frontend\.vite" rd /s /q "frontend\.vite"
if exist "frontend\node_modules\.vite" rd /s /q "frontend\node_modules\.vite"
if exist "frontend\node_modules\.cache" rd /s /q "frontend\node_modules\.cache"
echo [清理] 缓存已清理

REM ---------- 3. 启动后端 ----------
echo [启动] 后端 8000 ...
start "智能数据分析系统-后端" cmd /k "%RUN_BACKEND%"
{SLEEP3}

REM ---------- 4. 启动前端并打开浏览器 ----------
echo [启动] 前端 5173 ...
start "智能数据分析系统-前端" cmd /k "cd frontend && npx vite --port 5173"
{SLEEP6}
start "" http://localhost:5173
echo.
echo 完成。前端 http://localhost:5173  后端 http://127.0.0.1:8000
echo.
pause
"""


def build() -> dict[str, str]:
    def fill(tpl: str, title: str, extra: str = "") -> str:
        out = (tpl.replace("{TITLE}", title)
                  .replace("{DEPS_IMPORTS}", DEPS_IMPORTS)
                  .replace("{EXTRA}", extra))
        for n in (1, 2, 3, 6, 8):
            out = out.replace("{SLEEP%d}" % n, sleep(n))
        return out

    return {
        "一键启动_网页版.bat": fill(COMMON, "网页版一键启动", WEB_EXTRA),
        "一键启动_悬浮球.bat": fill(COMMON, "桌面悬浮球一键启动", DESKTOP_EXTRA),
        "启动项目.bat": fill(DEV_START, "启动项目（开发模式）"),
        "清理并启动.bat": fill(DEV_CLEAN, "清理并启动（开发模式）"),
    }


# 路径里 \t \v \a 之类的组合一旦被当成转义就会变成控制字符，
# 这是本项目历史上真实发生过的故障（venv 探测失效），所以写出前逐字节扫描。
FORBIDDEN = {0x09: "TAB", 0x0B: "VT", 0x07: "BEL", 0x0C: "FF", 0x1A: "SUB", 0x08: "BS"}


def main():
    for name, text in build().items():
        p = ROOT / name
        data = text.replace("\n", "\r\n").encode("gbk")     # cmd 默认代码页 936
        bad = {FORBIDDEN[b]: data.count(bytes([b])) for b in FORBIDDEN if bytes([b]) in data}
        if bad:
            raise SystemExit(f"❌ {name} 含控制字符 {bad}，拒绝写入")
        if "{{" in text or "}}" in text:
            raise SystemExit(f"❌ {name} 残留双花括号")
        if "{SLEEP" in text:
            raise SystemExit(f"❌ {name} 有未替换的延时占位符")
        p.write_bytes(data)
        print(f"已生成 {p.name}  {len(data)} 字节（GBK/CRLF，无控制字符）")


if __name__ == "__main__":
    main()
