@echo off
title Job agent - redo prepared applications
cd /d "%~dp0"
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m jobagent redo
echo.
echo Done. You can close this window.
timeout /t 600 >nul
