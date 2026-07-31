@echo off
chcp 65001 >nul
echo ============================================
echo   智能数据分析系统 - 一键启动
echo ============================================
echo.

cd /d "%~dp0"

echo [1/2] 启动后端 FastAPI (端口 8000)...
start "后端" cmd /c "cd backend && python main.py"

echo [2/2] 启动前端 React (端口 5173)...
start "前端" cmd /c "cd frontend && npx vite --port 5173"

echo.
echo ✅ 启动中，等待 8 秒...
timeout /t 8 /nobreak >nul

echo.
echo ============================================
echo   前端: http://127.0.0.1:5173
echo   后端: http://127.0.0.1:8000/docs
echo ============================================
echo.

start http://127.0.0.1:5173

echo 按任意键关闭本窗口（服务会继续运行）...
pause >nul
