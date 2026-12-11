@echo off
setlocal
cd /d "%~dp0"
title DABAN POLICE AI - Launcher
where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher "py" was not found.
  echo Install Python 3.10 or newer and enable Add Python to PATH.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating Python virtual environment...
  py -m venv .venv
  if errorlevel 1 goto failed
)
echo [2/3] Installing or checking required packages...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto failed
echo [3/3] Starting DABAN POLICE AI...
echo Keep this window open while using the application.
echo Open http://127.0.0.1:8000 in your browser.
".venv\Scripts\python.exe" -m uvicorn app:app --host 0.0.0.0 --port 8000
goto end
:failed
echo.
echo Setup failed. Check your Python installation and internet connection.
pause
:end
endlocal
