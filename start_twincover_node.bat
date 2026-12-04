@echo off
title TwinCover Sovereign AI Node (Port 8000)
cd /d "c:\Users\kevin\source\repos\kevingkday\TwinCover-new\backend"

echo ========================================================
echo   TwinCover Sovereign AI Node - Starting on Port 8000
echo   Live Frontend: https://twincover.com
echo   Local API Docs: http://localhost:8000/docs
echo ========================================================
echo.
echo Stopping all existing TwinCover backend processes (including reload workers)...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'uvicorn\s+main:app' -or $_.CommandLine -match 'multiprocessing\.spawn' } | ForEach-Object { taskkill /F /T /PID $_.ProcessId 2>$null | Out-Null }; Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { taskkill /F /T /PID $_.OwningProcess 2>$null | Out-Null }"
timeout /t 1 /nobreak >nul

"..\.venv\Scripts\python.exe" -m uvicorn main:app --host 0.0.0.0 --port 8000
pause
