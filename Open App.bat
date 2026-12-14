@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Setup hasn't run yet: double-click install.bat first.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" app.py
