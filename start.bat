@echo off
title AI Data Analysis System
echo ============================================
echo   AI Data Analysis System - Start
echo ============================================
echo.

cd /d "%~dp0"

echo [1/3] Cleaning up stale processes (port 8000 / 5173)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0cleanup.ps1"
echo.

echo [2/3] Starting Backend (port 8000)...
start "Backend" cmd /c "cd backend && python main.py"

echo [3/3] Starting Frontend (port 5173)...
start "Frontend" cmd /c "cd frontend && npx vite --port 5173"

echo.
echo Starting... waiting 8s...
timeout /t 8 /nobreak >nul

echo.
echo ============================================
echo   Frontend: http://localhost:5173
echo   Backend : http://127.0.0.1:8000/docs
echo ============================================
echo.

start http://localhost:5173

echo Press any key to close this window...
pause >nul
