@echo off
chcp 65001 >nul 2>&1
title 智能数据分析系统 - 清理并启动
color 0A

echo ============================================================
echo   智能数据分析系统 - 清理缓存 + 启动
echo ============================================================
echo.

cd /d "%~dp0"

:: ────────────────────────────────────────────────────────────
:: Step 1: 终止残留进程
:: ────────────────────────────────────────────────────────────
echo [1/5] 终止残留进程 (端口 8000 / 5173)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0cleanup.ps1"
echo.

:: ────────────────────────────────────────────────────────────
:: Step 2: 清理 Python 缓存
:: ────────────────────────────────────────────────────────────
echo [2/5] 清理 Python 缓存 (__pycache__)...
for /d /r "backend" %%d in (__pycache__) do (
    if exist "%%d" (
        rd /s /q "%%d" 2>nul
        echo   已删除: %%d
    )
)
echo   Python 缓存清理完成.
echo.

:: ────────────────────────────────────────────────────────────
:: Step 3: 清理前端缓存
:: ────────────────────────────────────────────────────────────
echo [3/5] 清理前端缓存 (.vite / node_modules/.cache)...
if exist "frontend\.vite" (
    rd /s /q "frontend\.vite" 2>nul
    echo   已删除: frontend\.vite
)
if exist "frontend\node_modules\.cache" (
    rd /s /q "frontend\node_modules\.cache" 2>nul
    echo   已删除: frontend\node_modules\.cache
)
if exist "frontend\node_modules\.vite" (
    rd /s /q "frontend\node_modules\.vite" 2>nul
    echo   已删除: frontend\node_modules\.vite
)
echo   前端缓存清理完成.
echo.

:: ────────────────────────────────────────────────────────────
:: Step 4: 启动后端
:: ────────────────────────────────────────────────────────────
echo [4/5] 启动后端服务 (port 8000)...
REM 不设置 HF_ENDPOINT：实测 hf-mirror 对 HEAD 请求返回 307 跳转到不可达的
REM huggingface.co，会让 huggingface_hub 下载失败（模型已缓存在本地，启动无需下载；
REM 若确需重新下载模型，走系统代理直连 huggingface.co 即可）
start "Backend-8000" cmd /k "cd /d "%~dp0backend" && echo Backend starting on http://127.0.0.1:8000 && python -m uvicorn main:app --reload --port 8000"
echo   后端已启动.
echo.

:: ────────────────────────────────────────────────────────────
:: Step 5: 启动前端
:: ────────────────────────────────────────────────────────────
echo [5/5] 启动前端服务 (port 5173)...
start "Frontend-5173" cmd /k "cd /d "%~dp0frontend" && echo Frontend starting on http://localhost:5173 && npx vite --port 5173"
echo   前端已启动.
echo.

:: ────────────────────────────────────────────────────────────
:: 等待服务就绪
:: ────────────────────────────────────────────────────────────
echo 等待服务启动中...
timeout /t 6 /nobreak >nul

echo.
echo ============================================================
echo   启动完成!
echo.
echo   前端: http://localhost:5173
echo   后端: http://127.0.0.1:8000/docs
echo ============================================================
echo.

start http://localhost:5173

echo 按任意键关闭此窗口 (服务会继续运行)...
pause >nul

