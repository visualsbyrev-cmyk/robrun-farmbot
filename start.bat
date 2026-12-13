@echo off
title ROB RUN Farm Bot
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Setup hasn't run yet: double-click install.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" run.py %*
echo.
echo The bot has stopped.
pause
