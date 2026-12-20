@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run install_windows.bat first.
  pause
  exit /b 1
)
echo Building the desktop agent engine and visible control panel...
.venv\Scripts\python.exe -m pip install --upgrade pyinstaller
if errorlevel 1 goto failed
if exist dist rmdir /s /q dist
if exist build rmdir /s /q build
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --console --name KD-Agent-Engine kd_agent.py
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --windowed --name KD-Continuous-Authentication kd_agent_gui.py
if errorlevel 1 goto failed
echo.
echo Build complete. Keep both files together in the dist folder:
echo   dist\KD-Continuous-Authentication.exe  (visible control panel)
echo   dist\KD-Agent-Engine.exe               (capture and server engine)
echo The agent remains visible and does not install a service or autostart.
pause
exit /b 0
:failed
echo Build failed. Check the messages above.
pause
exit /b 1
