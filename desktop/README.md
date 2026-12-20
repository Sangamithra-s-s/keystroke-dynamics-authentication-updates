# KD Continuous Authentication — Desktop Application

This is the first desktop wrapper around the existing React dashboard. It deliberately reuses the already deployed web application rather than copying or rebuilding its authentication and API logic. The FastAPI backend and Supabase database remain hosted as they are today.

## Architecture

- Electron provides the installable Windows application window.
- The existing deployed React website is loaded inside that window.
- The native **Desktop Agent** application menu launches the existing visible Python/Tkinter agent control panel.
- The agent control panel launches its companion keyboard-capture engine. Both executables are bundled into the Windows installer.
- The agent continues to authenticate directly with the existing FastAPI backend. It is not silently started when the desktop app opens.

This is an integrated installer and launch experience, not yet a single-process native agent. The dashboard and agent remain separate processes so the user can pause or stop monitoring independently.

## Build on Windows

The build script now creates a clean isolated Python environment, packages the engine with its `pynput` and `requests` dependencies, packages the visible control panel separately, and runs a packaging preflight before Electron Builder. The preflight refuses to create an installer if either companion executable or a required Electron entry point is missing. The installer is configured for a standard-user install (`asInvoker`), and uninstall does not request deletion of application user data.

Requirements:

- Windows 10 or 11, 64-bit.
- Python 3.10 or newer with the Python Launcher (`py`).
- Node.js LTS and npm.
- Internet access for installing build dependencies.

Steps:

1. Extract the complete project folder.
2. Open `desktop` and double-click `build_windows_desktop.bat`.
3. Wait for PyInstaller to build the two agent executables and Electron Builder to create the installer.
4. Find the installer in `desktop/release/`.
5. Install it and open **KD Continuous Authentication** from the Start menu or desktop shortcut.
6. Sign in to the existing dashboard. To start system-wide monitoring, choose **Desktop Agent → Open system-wide agent…** from the application menu, then enter the same account credentials in the agent's visible control panel and explicitly consent.

The installer build must be performed on Windows. A Windows `.exe` installer cannot be validated by building it on Linux.

## Development mode

Build the Python agent executables first, then run:

```powershell
cd desktop
npm install
npm start
```

In development mode, the menu launches `agent/kd_agent_gui.py` using `py -3`; install the agent dependencies first with `agent/install_windows.bat`.

## Web application URL

By default, the app loads:

`https://keystroke-dynamics-authentication-one.vercel.app`

For testing against another trusted deployment, set `KD_DESKTOP_WEB_URL` before launching the Electron process. Navigation inside the application is restricted to that configured origin; other HTTPS links open in the system browser.

## Privacy and limitations

- The app does not start the agent automatically, install a background service, or create an autostart entry.
- The agent remains visible and requires explicit user consent.
- The agent cannot detect password fields in other desktop applications. Pause monitoring before entering passwords or other sensitive information.
- The existing agent uses global keyboard hooks and therefore depends on OS permissions and security software policy.
- Closing the dashboard window does not silently stop an already launched agent. Stop monitoring from the agent control panel.
- This wrapper does not make the backend or database local; an internet connection is required for sign-in and server-side risk scoring.

## Validation status

The JavaScript entry points can be syntax-checked on any platform. The actual installer, Windows keyboard hook, GUI launch, permissions, and workstation-lock flow must be tested on a Windows machine before distribution. Do not treat a successful source build as proof of Windows runtime compatibility. The build preflight checks package inputs; it does not replace a Windows installation test.

## Phase 29 integration notes

The agent control panel is prefilled with the current deployed backend URL. The Electron shell passes this through `KD_BACKEND_URL`; setting that environment variable before launching the desktop application overrides the default. The dashboard URL can still be overridden with `KD_DESKTOP_WEB_URL`.

The dashboard enforces a single application instance. Use **Desktop Agent → Open system-wide agent…** or `Ctrl+Shift+K` to open the visible agent. The desktop application does not silently start monitoring.

Before distribution, follow [`BUILD_CHECKLIST.md`](BUILD_CHECKLIST.md) on a clean Windows 10/11 x64 machine. This Linux-side source validation is not a substitute for building and testing the Windows installer.


## Phase 30 — desktop status synchronization

The Electron shell now includes **Desktop Agent → Agent status and controls…** (also `Ctrl+Shift+K`). It opens a local status panel that refreshes every two seconds and shows the agent state, backend connectivity, session identifier, current risk label, mode, and scored-window count. The panel can open the existing visible agent control window.

The Python engine publishes a small local JSON status file in the Electron application's user-data directory. It contains operational metadata only; it never contains key classes, timestamps for individual keys, typed text, or passwords. The status heartbeat is refreshed when the backend heartbeat succeeds. A status older than 65 seconds is marked stale. The dashboard and agent still authenticate directly with the existing hosted backend; no database schema or hosted API changes are required.

The status panel is an operational companion window, not yet an embedded React dashboard component. The agent still requires explicit consent and user-controlled Start/Pause/Resume/Stop actions.


## Phase 31 — dashboard and desktop-agent status integration

When the dashboard is opened inside the Electron desktop application, the shared top bar displays a small live agent indicator. It refreshes operational status every three seconds and opens the local agent status/control panel. In a normal browser, this indicator is not rendered. The dashboard preload exposes only two narrow IPC methods: read sanitized agent status and open the local status panel. It does not expose filesystem, process, shell, or raw keyboard-event access.

The Windows Electron package includes `dashboard-preload.cjs`. Rebuild the desktop installer after building the agent executables as described in `desktop/BUILD_CHECKLIST.md`. This integration has not been tested on a real Windows machine in this environment.

## Phase 32 — reproducible packaging preflight

- Updated the desktop package version to 1.0.4.
- Added `verify-package.cjs` to verify required Electron files, both generated agent executables, and the Electron Builder resource mapping before distribution.
- The Windows build script now creates/uses the isolated agent virtual environment, installs PyInstaller and agent dependencies, collects `pynput` and `requests` for the engine bundle, builds both executables from clean build folders, then runs the preflight before creating the NSIS installer.
- Set the installer execution level to `asInvoker` and explicitly disabled deletion of application user data during uninstall. Hosted accounts and Supabase records remain outside the desktop installer.
- This phase improves build correctness but does not claim that a Windows installer was built or tested in this Linux environment.
