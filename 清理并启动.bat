@echo off
chcp 936 >nul 2>&1
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ====== 清理并启动（开发模式） ======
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
"%SystemRoot%\System32\ping.exe" -n 3 127.0.0.1 >nul

REM ---------- 1. 按 PID 释放 8000 / 5173 ----------
for %%p in (8000 5173) do (
  for /f "tokens=5" %%a in ('netstat -ano ^| findstr ":%%p " ^| findstr LISTENING') do (
    echo [清理] 结束占用 %%p 端口的进程 PID %%a
    taskkill /F /PID %%a >nul 2>&1
  )
)
"%SystemRoot%\System32\ping.exe" -n 2 127.0.0.1 >nul

REM ---------- 2. 清理缓存 ----------
for /d /r backend %%d in (__pycache__) do @if exist "%%d" rd /s /q "%%d"
if exist "frontend\.vite" rd /s /q "frontend\.vite"
if exist "frontend\node_modules\.vite" rd /s /q "frontend\node_modules\.vite"
if exist "frontend\node_modules\.cache" rd /s /q "frontend\node_modules\.cache"
echo [清理] 缓存已清理

REM ---------- 3. 启动后端 ----------
echo [启动] 后端 8000 ...
start "智能数据分析系统-后端" cmd /k "%RUN_BACKEND%"
"%SystemRoot%\System32\ping.exe" -n 4 127.0.0.1 >nul

REM ---------- 4. 启动前端并打开浏览器 ----------
echo [启动] 前端 5173 ...
start "智能数据分析系统-前端" cmd /k "cd frontend && npx vite --port 5173"
"%SystemRoot%\System32\ping.exe" -n 7 127.0.0.1 >nul
start "" http://localhost:5173
echo.
echo 完成。前端 http://localhost:5173  后端 http://127.0.0.1:8000
echo.
pause
