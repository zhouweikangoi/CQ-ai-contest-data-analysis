@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ====== 智能数据分析系统 - 桌面悬浮球一键启动 ======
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
  %PY% -c "import fastapi,uvicorn,sqlparse,dotenv,openpyxl,pandas,numpy,jieba,rank_bm25,chromadb,sentence_transformers,httpx,anthropic" >nul 2>&1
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
      if not defined UP "%SystemRoot%\System32\ping.exe" -n 2 127.0.0.1 >nul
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
echo.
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
echo   停止服务: 关闭「智能数据分析系统-后端」窗口即可。
echo.
pause
exit /b 0

:checkport
netstat -ano | findstr ":8000 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 set "UP=1"
exit /b
