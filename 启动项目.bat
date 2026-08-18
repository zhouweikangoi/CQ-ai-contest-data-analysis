@echo off
echo ==============================================
echo [Step 0] Auto update code from git (best effort)
echo ==============================================
git branch --set-upstream-to=origin/main main 2>nul
git pull
echo.

echo ==============================================
echo [Step 1] Clean up previous service windows
echo ==============================================
taskkill /f /fi "WINDOWTITLE eq Backend8000*" >nul 2>&1
taskkill /f /fi "WINDOWTITLE eq Frontend5173*" >nul 2>&1
taskkill /f /fi "WINDOWTITLE eq DesktopAssistant*" >nul 2>&1
echo Waiting 2s for ports to release...
timeout /t 2 /nobreak >nul

echo.
echo ==============================================
echo [Step 2] Starting Backend on port 8000
echo ==============================================
REM Use venv if exists (backendenv or root venv), otherwise system Python
if exist "backendenv\Scriptsctivate.bat" (
    start "Backend8000" cmd /k "cd backend && call venv\Scriptsctivate.bat && uvicorn main:app --reload"
) else if exist "venv\Scriptsctivate.bat" (
    start "Backend8000" cmd /k "call venv\Scriptsctivate.bat && cd backend && uvicorn main:app --reload"
) else (
    echo [Info] No venv found, using system Python
    start "Backend8000" cmd /k "cd backend && python main.py"
)

echo Waiting 3s for backend init...
timeout /t 3 /nobreak >nul

echo.
echo ==============================================
echo [Step 3] Starting Frontend on port 5173
echo ==============================================
start "Frontend5173" cmd /k "cd frontend && npm run dev"

echo Waiting 8s for frontend to be ready...
timeout /t 8 /nobreak >nul

echo.
echo ==============================================
echo [Step 4] Starting Desktop Assistant (floating ball)
echo ==============================================
start "DesktopAssistant" cmd /k "cd frontend && npm run desktop"

echo.
echo All services started!
echo Visit: http://localhost:5173
echo The floating ball appears on the right-middle of your screen.
echo Keep the console windows open (minimize them).
pause
