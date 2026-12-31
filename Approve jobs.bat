@echo off
title Job agent - approval page (keep this window open)
cd /d "%~dp0"
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m jobagent web
echo.
pause
