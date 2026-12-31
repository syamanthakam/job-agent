@echo off
title Job agent - reading job pages
cd /d "%~dp0"
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m jobagent read
echo.
pause
