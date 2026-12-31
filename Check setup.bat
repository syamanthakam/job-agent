@echo off
title Job agent - setup check
cd /d "%~dp0"
set PYTHONUTF8=1
echo Checking the job agent setup...
".venv\Scripts\python.exe" -m jobagent doctor > "%~dp0doctor-log.txt" 2>&1
type "%~dp0doctor-log.txt"
echo.
echo Done. You can close this window.
timeout /t 300 >nul
