@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Setting up Shuffle Sync for the first time...
  where python >nul 2>nul
  if errorlevel 1 (
    echo.
    echo Python 3.10 or newer is required. Install it from https://python.org
    pause
    exit /b 1
  )
  python -m venv .venv
  if errorlevel 1 (
    echo Could not create the virtual environment.
    pause
    exit /b 1
  )
  ".venv\Scripts\python.exe" -m pip install --upgrade pip --quiet
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt --quiet
  if errorlevel 1 (
    echo Dependency install failed. Check your internet connection.
    pause
    exit /b 1
  )
)

".venv\Scripts\python.exe" start.py
if errorlevel 1 pause
