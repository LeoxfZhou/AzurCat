@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Missing project Python environment. See README.md.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m automation.launcher
if errorlevel 1 pause
