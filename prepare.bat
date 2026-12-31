@echo off
rem Run by the nightly scheduled task. Prepares applications; never submits anything.
cd /d "%~dp0"
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m jobagent prepare
