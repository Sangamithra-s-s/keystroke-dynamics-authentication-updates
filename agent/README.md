# KD Agent: typing monitor for all applications

The website only sees typing inside its own page. The agent watches typing in **every application**
(all browser tabs and websites, editors, chat apps, documents) and sends the typing rhythm to the same server,
so the same profile, risk engine and admin dashboard work across the whole computer.

## Privacy: what leaves your computer
| Sent to the server | Never sent |
|---|---|
| For each key: a **class** (`space`, `bs` = Backspace, `L` = left-hand letter, `R` = right-hand letter, `other`, `mod` = Shift/Ctrl/Alt) | The characters you type, words, sentences, passwords |
| Press and release time in milliseconds | Window titles, URLs, screenshots, clipboard, files |

- A key is looked at for an instant, on your computer, only to decide its class, then discarded.
- Shortcuts (any key pressed while Ctrl, Alt or Cmd is held) are ignored.
- A class sequence such as `L R L space` cannot be turned back into text.
- No hidden mode, no autostart, no background service. It runs in a visible terminal or control panel and can be paused or stopped by the user.
- The agent cannot reliably detect password fields in other applications. Pause collection before entering passwords or other sensitive information; while paused, no keyboard events are collected or uploaded.
- You must confirm consent before it starts, and the server refuses an agent login without consent.
- The admin dashboard shows agent sessions with an **Agent** tag, and an alert "System-wide agent started".
- Run it only on your own computer, for your own account.

## Install and run (Windows first)
```
cd agent
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python kd_agent.py --server http://localhost:8000
```
Type `YES`, enter your username and password (a normal **user** account, not the admin). Leave the window open.

Options: `--no-lock` shows the password prompt but does not lock the computer (use this while testing),
`--username NAME`, `--yes` (skip the typed YES).

## How to use it
1. **Enrollment:** run the agent and work normally for a few days (writing, browsing, chatting). The website's
   profile card counts the windows. You can click **Train my profile** after collecting 250 valid enrollment
   windows. From 100 windows, the model automatically uses all 21 features once the 250-window requirement is met.
2. **Monitoring:** keep the agent running. Risk is scored for every window, as in the website.
3. **High risk:** the agent locks the computer (Windows: `LockWorkStation`). When you are back, a password box
   appears: enter your account password to resume. Three wrong answers lock again. Five failed rounds stop the
   agent. The same happens if an administrator presses **Lock** for your session.
4. While the agent runs, the website typing box does not record the same typing a second time.

Re-authentication is limited to five password attempts per verification event. The workstation is locked once at the start of that verification flow, not repeatedly for every retry. Cancelling or exhausting the attempts stops the agent session.

## Things to know
- **Not verified on a real keyboard by me.** The agent's logic (classification, shortcuts, uploads, lock and
  re-authentication) is tested with simulated key events (`pytest tests`). The real keyboard hook (`pynput`) and the
  OS lock need a quick try on your machine: type, watch the status line, and use `--no-lock` first.
- **Windows elevated windows:** keys typed into a window running as administrator are invisible to a normal agent.
- **macOS:** grant the terminal *Input Monitoring* (and *Accessibility*) permission. Locking uses `pmset displaysleepnow`,
  which locks only if "require password after sleep" is on.
- **Linux:** works on X11. Wayland blocks global key listening. Locking uses `loginctl lock-session`.
- **Antivirus** may flag any global keyboard listener. That is expected; this one only sends key classes and timings.
- **One agent session per user.** Starting the agent again ends the previous agent session. It does not affect the
  website session.
- A remote desktop or a very busy machine can delay key events and distort timings.
- Timings come from a different clock than the browser's, so train and monitor with the same source where possible
  (mixing both in one profile works but is less clean).


## Connection recovery and offline privacy

The agent checks the server through its normal upload and heartbeat requests. If the
server becomes unreachable, the agent reports the connection problem and continues
without writing keystroke timing events to disk or retaining outage batches for later
replay. When connectivity returns, monitoring starts a fresh segment so timings from
before and after the interruption are not joined together. If the server reports that
the session is closed or revoked, the agent stops and requires a new sign-in.

## One-click launchers

**Windows:** double-click `install_windows.bat` once, then use `start_windows.bat` each time you want system-wide monitoring. The launcher asks for the backend URL and keeps the agent visible. Use the HTTPS Render backend URL for a deployed server.

**macOS / Linux:** run `./start_unix.sh` from this folder. macOS requires Input Monitoring and Accessibility permissions. Linux global capture requires X11; Wayland normally blocks it.

The agent checks the backend `/health` endpoint before asking for your username and password. Remote HTTP URLs are rejected to protect credentials; HTTP is allowed only for localhost development. The project website does not need to remain open while the desktop agent is running, but the backend must be reachable for live scoring.

## Desktop control panel (Phase 13)

On Windows, run `install_windows.bat` once, then double-click `start_windows.bat`.
The visible control panel lets the user enter the HTTPS backend URL, username and
password, review the privacy notice, explicitly consent, start, pause, resume and stop
the agent. Pausing clears pending timing events and starts a fresh segment after resume;
heartbeats continue so the server can distinguish a paused live agent from a disconnected one. The password is passed to the child process through stdin, not command-line
arguments or the activity log.

To create a Windows GUI executable on a Windows machine, run
`build_windows_exe.bat`. It uses PyInstaller and creates
`dist\\KD-Continuous-Authentication.exe`. Build the executable on Windows.
The agent is not installed as a hidden service and does not auto-start.


## Desktop agent health (Phase 14)

The admin dashboard's **Devices** section lists each desktop-agent session separately from browser sessions. It displays the coarse platform label, last heartbeat, event/window counts, latest risk result, and session controls. The agent sends a heartbeat every 20 seconds; the dashboard considers it online for 60 seconds after the last heartbeat. If heartbeats stop while the session remains open, it is marked disconnected. Admin re-authentication is delivered through the existing heartbeat response; ending the session causes the agent to stop when it next contacts the backend.

The platform label is not a unique device identifier. No hardware fingerprint or application/window metadata is collected. The dashboard is refreshed with the admin dashboard's normal polling cycle.


## Reliability updates (Phase 26)

- Pause and Resume now share a synchronized capture gate with the keyboard callbacks. Events already queued at the pause boundary are discarded, and callbacks cannot add events while paused.
- Resume clears stale key state and begins a new timing segment. Heartbeats continue during a user pause.
- Re-authentication uses one password prompt per attempt, with a maximum of five attempts. The workstation is locked once per verification flow rather than once per retry.
- The desktop Stop button sends an explicit stop command to the agent before falling back to process termination.
- These are code-level reliability improvements; the real Windows keyboard hook, GUI process-control behavior, and workstation lock still require validation on the target computer.


## Windows setup improvements (Phase 27)

- The installer checks that the Python Launcher and Python 3.10+ are available,
  creates an isolated `.venv`, installs the agent requirements, and verifies
  that `requests` and `pynput` import successfully.
- The launcher performs a local prerequisite check before opening the control
  panel. Backend reachability is still checked by the agent before credentials
  are requested.
- The executable build now produces a companion engine executable and GUI
  executable. Both must remain together in the same folder; this avoids a GUI
  executable that starts without its agent engine.
- Connectivity recovery remains privacy-preserving: outage keystroke batches
  are discarded rather than written to disk or replayed. A fresh segment is
  started after the server responds again.
- No Windows installer, service, scheduled task, or automatic startup entry is
  created. The user starts the visible panel manually.
