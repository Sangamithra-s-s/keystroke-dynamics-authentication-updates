@echo off
setlocal
cd /d "%~dp0"
echo ==================================================
echo KD Continuous Authentication - Desktop Agent Setup
echo ==================================================
echo This installs dependencies for the visible, consent-based agent.
echo It does not enable autostart or install a background service.
echo.
where py >nul 2>nul
if errorlevel 1 (
  echo Python Launcher was not found.
  echo Install Python 3.10 or newer from python.org and enable the Python Launcher.
  pause
  exit /b 1
)
py -3 -c "import sys; print('Using Python', sys.version.split()[0]); raise SystemExit(0 if sys.version_info >= (3,10) else 1)"
if errorlevel 1 (
  echo Python 3.10 or newer is required.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
  if errorlevel 1 goto failed
)
.venv\Scripts\python.exe -m pip install --upgrade pip
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe -c "import requests, pynput; print('Dependency check: OK')"
if errorlevel 1 goto failed
echo.
echo Installation complete.
echo Next: double-click start_windows.bat and enter the backend URL.
echo The control panel checks backend health before asking for credentials.
pause
exit /b 0
:failed
echo.
echo Installation or dependency verification failed.
echo Check the Python installation and internet connection, then run this file again.
pause
exit /b 1
