@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ====== 智能数据分析系统 - 演示模式（离线回放）======
echo   现场答辩专用：只回放已录制的问题，不联网、不调模型。
echo.

REM ---------- 0. 环境检查（演示模式不装依赖、不联网） ----------
if not exist "backend\main.py" (
  echo [错误] 未找到 backend\main.py
  echo        请把本脚本放在与 backend、frontend 同一级的目录中。
  echo.
  pause
  exit /b 1
)
if not exist "backend\venv\Scripts\python.exe" (
  echo [错误] 未找到 backend\venv
  echo        演示模式不会联网安装依赖。请先在有网环境双击「一键启动_网页版.bat」把环境建好。
  echo.
  pause
  exit /b 1
)
if not exist "backend\data\demo_replay.json" (
  echo [错误] 未找到演示录制文件 backend\data\demo_replay.json
  echo        请先在有网环境录制：
  echo          backend\venv\Scripts\python.exe backend\main.py   另开窗口
  echo          backend\venv\Scripts\python.exe scripts\record_demo.py
  echo.
  pause
  exit /b 1
)

REM ---------- 1. 录制条数检查 ----------
for /f %%c in ('backend\venv\Scripts\python.exe -c "import json;print(len(json.load(open(r'backend\\data\\demo_replay.json',encoding='utf-8')).get('items',{})))"') do set "COUNT=%%c"
if not defined COUNT set "COUNT=0"
echo [1/3] 演示录制：!COUNT! 条问题
if "!COUNT!"=="0" (
  echo [错误] 录制文件里没有任何问题，请重新运行 scripts\record_demo.py
  echo.
  pause
  exit /b 1
)

REM ---------- 2. 端口检查（8000 必须空闲，避免连到旧的非回放后端） ----------
netstat -ano | findstr ":8000 " | findstr LISTENING >nul 2>&1
if not errorlevel 1 (
  echo [错误] 8000 端口已被占用。
  echo        可能已有一个后端在跑，那样打开的是正常模式，断网照样卡。
  echo        请先关闭「智能数据分析系统-后端」窗口，或执行：
  echo          netstat -ano ^| findstr :8000
  echo          taskkill /F /PID PID
  echo.
  pause
  exit /b 1
)

REM ---------- 3. 以 replay 模式启动 + 打开浏览器 ----------
echo [2/3] 启动后端（DEMO_MODE=replay）...
start "智能数据分析系统-演示模式" cmd /k "set DEMO_MODE=replay&& backend\venv\Scripts\python.exe backend\main.py"

set "UP="
for /l %%i in (1,1,45) do (
  if not defined UP (
    netstat -ano | findstr ":8000 " | findstr LISTENING >nul 2>&1
    if not errorlevel 1 (
      set "UP=1"
    ) else (
      "%SystemRoot%\System32\ping.exe" -n 2 127.0.0.1 >nul
    )
  )
)
if not defined UP (
  echo [错误] 后端 45 秒内未起来，请查看「智能数据分析系统-演示模式」窗口的报错。
  echo.
  pause
  exit /b 1
)

echo [3/3] 打开网页版...
start "" http://127.0.0.1:8000
echo.
echo ====== 演示模式已就绪 ======
echo   地址: http://127.0.0.1:8000
echo   提示: 请用「游客模式」进入，不要登录（回放不落库，登录后会话列表是空的）
echo   提示: 只能问录制清单里的问题；问到清单外会明确提示"未收录"，不会联网
echo   停止: 关闭「智能数据分析系统-演示模式」窗口
echo.
pause
exit /b 0
