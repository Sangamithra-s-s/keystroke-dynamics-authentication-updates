# Windows release checklist

Use this checklist on a clean Windows 10/11 x64 build machine before sharing an installer.

## Build

1. Install Node.js LTS, npm, and Python 3.10+ with the Python Launcher (`py`).
2. Extract the complete project folder; do not build from only the `desktop` subfolder.
3. Run `desktop\\build_windows_desktop.bat`.
4. Confirm the packaging preflight passes and the build creates both `agent\\dist\\KD-Continuous-Authentication.exe` and `agent\\dist\\KD-Agent-Engine.exe`.
5. Confirm `desktop\\release\\KD-Continuous-Authentication-Setup-1.0.4.exe` is created.

## Clean-machine acceptance checks

- Install using a standard user account and confirm the installer offers an install-directory choice.
- Launch from the Start menu and desktop shortcut; confirm only one dashboard instance opens.
- Sign in to the existing deployed dashboard; confirm existing accounts and enrolled profiles are visible.
- Use **Desktop Agent → Open system-wide agent…** (or `Ctrl+Shift+K`) and confirm the visible agent control panel opens.
- Confirm the Backend URL is prefilled with the current deployed FastAPI URL.
- Start only after reading the privacy notice and checking the explicit consent box.
- Confirm Pause, Resume, and Stop work; confirm closing the control panel asks before stopping active monitoring.
- Confirm the dashboard can be closed independently and that the agent remains visible if it was left running.
- Test with standard applications first. Test elevated applications separately and only with appropriate OS permissions.
- Confirm uninstall removes the desktop application but does not delete the hosted account, enrollment, or database records.

## Release requirements

- Build and test on Windows; Linux syntax checks do not prove a working Windows installer.
- Sign the installer and executables before broad distribution. Unsigned binaries may trigger SmartScreen or endpoint-security warnings.
- Publish a versioned installer and checksum. Keep backend/database deployment and desktop installer versioning separate.
- Do not advertise the app as production-ready until all clean-machine checks above pass.
