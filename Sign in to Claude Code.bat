@echo off
title Sign in to Claude Code
cd /d "%~dp0"
set "CLAUDE=%USERPROFILE%\.local\bin\claude.exe"
if not exist "%TEMP%\jobagent-claude-check" mkdir "%TEMP%\jobagent-claude-check"
echo.
echo  SIGN IN TO CLAUDE CODE
echo  ----------------------
echo  1. If it asks for a text style, press Enter.
echo  2. Choose: Claude account with subscription  (not the API key / Console option)
echo  3. A browser page opens: click Authorize.
echo  4. When it says you are logged in, type  /exit  and press Enter.
echo.
pause
pushd "%TEMP%\jobagent-claude-check"
"%CLAUDE%"
popd
echo.
echo Checking that the job agent can use Claude now...
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m jobagent doctor > "%~dp0doctor-log.txt" 2>&1
type "%~dp0doctor-log.txt"
echo.
pause
