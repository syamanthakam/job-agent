@echo off
title Restart the approval page
cd /d "%~dp0"
rem Stops only the approval page ("-m jobagent web") and opens it again. Other runs keep going.
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*-m jobagent web*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 3 >nul
start "" "Approve jobs.bat"
