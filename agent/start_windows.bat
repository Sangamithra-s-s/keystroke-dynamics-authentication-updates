@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Agent is not installed yet. Run install_windows.bat first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe -c "import tkinter, requests, pynput; print('Local prerequisites: OK')"
if errorlevel 1 (
  echo A required component is unavailable. Run install_windows.bat again.
  pause
  exit /b 1
)
.venv\Scripts\python.exe kd_agent_gui.py
if errorlevel 1 (
  echo The control panel exited with an error. Review the message above.
  pause
)
