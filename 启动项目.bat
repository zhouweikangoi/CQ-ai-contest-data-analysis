@echo off
chcp 65001
echo ==============================================
echo 【步骤1】清理上一次残留的项目服务窗口
echo ==============================================
taskkill /f /fi "WINDOWTITLE eq 后端服务8000*" >nul 2>&1
taskkill /f /fi "WINDOWTITLE eq 前端服务5173*" >nul 2>&1
echo 等待2秒释放端口...
timeout /t 2 /nobreak >nul

echo.
echo ==============================================
echo 【步骤2】启动后端服务 端口8000
echo ==============================================
start "后端服务8000" cmd /k "cd backend && call venv\Scripts\activate.bat && uvicorn main:app --reload"

echo 等待3秒，待后端初始化
timeout /t 3 /nobreak >nul

echo.
echo ==============================================
echo 【步骤3】启动前端服务 端口5173
echo ==============================================
start "前端服务5173" cmd /k "cd frontend && npm run dev"

echo.
echo ✅ 启动流程执行完毕！
echo 🌐 访问地址：http://localhost:5173
echo ⚠️两个黑色控制台窗口请勿关闭，最小化即可
pause