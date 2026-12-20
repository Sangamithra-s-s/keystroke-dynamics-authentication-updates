@echo off
setlocal EnableExtensions
cd /d "%~dp0\.."
echo ==================================================
echo KD Continuous Authentication - Reproducible Windows Build
echo ==================================================

where py >nul 2>nul
if errorlevel 1 (
  echo Python Launcher not found. Install Python 3.10+ and enable the launcher.
  goto failed
)
py -3 -c "import sys; print('Python:', sys.version.split()[0]); raise SystemExit(0 if sys.version_info >= (3,10) else 1)"
if errorlevel 1 goto failed

if not exist "agent\.venv\Scripts\python.exe" (
  echo Creating isolated agent build environment...
  py -3 -m venv agent\.venv
  if errorlevel 1 goto failed
)
set "PY=agent\.venv\Scripts\python.exe"
%PY% -m pip install --upgrade pip
if errorlevel 1 goto failed
%PY% -m pip install -r agent\requirements.txt pyinstaller
if errorlevel 1 goto failed
%PY% -c "import requests, pynput; print('Agent dependencies: OK')"
if errorlevel 1 goto failed

if exist "agent\dist" rmdir /s /q "agent\dist"
if exist "agent\build" rmdir /s /q "agent\build"
mkdir "agent\dist"
%PY% -m PyInstaller --noconfirm --clean --onefile --console --name KD-Agent-Engine --distpath agent\dist --workpath agent\build\engine --collect-all pynput --collect-all requests agent\kd_agent.py
if errorlevel 1 goto failed
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed --name KD-Continuous-Authentication --distpath agent\dist --workpath agent\build\gui agent\kd_agent_gui.py
if errorlevel 1 goto failed

cd /d "%~dp0"
echo Checking the package inputs before Electron Builder...
call npm install
if errorlevel 1 goto failed
call npm run check
if errorlevel 1 goto failed

echo Building the Windows NSIS installer...
call npm run dist
if errorlevel 1 goto failed

echo.
echo BUILD COMPLETE.
echo Installer output: desktop\release\
echo Confirm the installer exists before distributing it.
pause
exit /b 0

:failed
echo.
echo BUILD FAILED. No successful installer is claimed.
echo Review the first error above and correct the missing dependency or source file.
pause
exit /b 1
