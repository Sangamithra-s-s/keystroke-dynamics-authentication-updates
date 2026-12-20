# Risk-Adaptive Continuous Authentication Using Keystroke Dynamics

A privacy-conscious continuous authentication system that checks whether the person using an active account still types in a way that matches the enrolled user. It combines normal username/password authentication with behavioural analysis of keyboard timing, one-class machine learning, and a risk-based response.

The project contains a React + Vite web application, a FastAPI backend, a feature-extraction and risk engine, an administrator dashboard, and an optional consent-based desktop agent.

## Account deletion

A signed-in standard user can permanently delete their own account from **My Profile → Delete account permanently**. The user must re-enter their current password and type their username to confirm. The API removes the account, its sessions, captured keystroke events, feature vectors, risk scores, alerts, behavioral profiles, and locally stored model files. Administrator accounts cannot use this self-service deletion endpoint. Account deletion is irreversible.

## 1. Project objectives

- Add a continuous identity check after the initial login.
- Learn a user's typing rhythm from their own enrollment samples.
- Detect unusual typing patterns without collecting the actual text being typed.
- Respond proportionally to risk: continue, increase monitoring, or require re-authentication.
- Give administrators visibility into sessions, alerts, and risk evidence.

## 2. How the system works

1. **Account authentication:** a user registers and signs in with a username and password. Passwords are stored as bcrypt hashes.
2. **Keystroke capture:** the browser records key identifiers and press/release timestamps while the user types in the collection area. The optional desktop agent records coarse key classes and timestamps across applications after explicit consent.
3. **Feature extraction:** the backend groups events into 30-key windows with a 15-key step and calculates timing and typing-behaviour features.
4. **Enrollment:** a user contributes 250 valid enrollment windows. The user can collect data over multiple sessions. The model is trained only after the enrollment requirement is met.
5. **Behavioural scoring:** Isolation Forest and One-Class SVM compare each new feature window with the enrolled profile.
6. **Risk decision:** the Risk Engine considers recent model votes and assigns Low, Medium, or High risk.
7. **Security response:** Low risk continues normally; Medium risk increases checking frequency; High risk requires password re-authentication and creates an alert.
8. **Conservative behavioural adaptation:** after a profile is trained, only monitoring windows that both models classify as normal and that leave the aggregate session risk at Low may contribute to baseline adaptation. The system waits for 50 such windows, then makes a small bounded update to the feature means. A batch far outside the current baseline is rejected. The Isolation Forest and One-Class SVM models are not retrained from monitoring data, so suspicious activity is not automatically added to their trusted training set.

**Adaptation scope:** this first implementation adapts the descriptive feature baseline used for deviation explanations. It does not yet update the trained anomaly models. This keeps the change conservative while providing a foundation for later validated model adaptation.

The user profile page also reports the adaptation state: stable, collecting safe samples, or baseline adjusted. It shows progress toward the next 50-window batch and the number of completed baseline updates. This is a transparency indicator, not a claim that the system has independently proven a user's identity.

## 3. Features calculated

Each feature window stores 21 values:

| Feature group | Stored features | Purpose |
|---|---|---|
| Basic timing | `dwell_time`, `dwell_std`, `flight_time`, `flight_std`, `typing_speed`, `backspace_ratio` | Key hold time, gaps between keys, typing speed, and Backspace frequency |
| Digraph timing | `dg_iqr`, `dg_same_hand`, `dg_alt_hand` | Timing variation between two consecutive keys, including same-hand and alternating-hand pairs |
| Trigraph timing | `tg_median`, `tg_iqr`, `tg_asym` | Timing across three consecutive keys and balance between the two intervals |
| Key-specific dwell | `dwell_space`, `dwell_left`, `dwell_right` | Hold duration for Space and left-/right-hand letter classes |
| Typing bursts | `burst_len`, `pause_ratio`, `pause_dur` | Keys per burst and the frequency/duration of pauses |
| Error correction | `bs_run_len`, `bs_delay_before`, `bs_delay_after` | Consecutive Backspace count and timing immediately before/after a correction |

The browser sends `KeyboardEvent.code` values (for example `KeyA`, `Space`, and `Backspace`), not the typed character. The desktop agent classifies keys locally as `space`, `bs`, `L`, `R`, `other`, or `mod` and discards the character. The backend maps both sources to the same feature classes.

**Privacy boundary:** the application does not store the paragraph content or the words typed into the collection box. It stores key identifiers/classes and timing values needed for behavioural analysis. The desktop agent is optional, visible, requires consent, and can be stopped from its control panel or terminal.

## 4. Risk engine

- Window size: **30 key events**.
- Normal step: **15 events** (50% overlap).
- Medium-risk step: **5 events** for more frequent checks.
- Recent evidence: up to the latest **5 window votes**; at least **3 scored windows** are required before a risk decision.
- Each model contributes to a combined vote: 0 when neither model flags a window, 0.5 when one flags it, and 1 when both flag it.

| Risk level | Decision | System response |
|---|---|---|
| Low | Anomaly ratio below 0.3 | Continue the session |
| Medium | Anomaly ratio from 0.3 through 0.6 | Increase monitoring frequency |
| High | Anomaly ratio above 0.6 | Require re-authentication and create an alert |

The model feature set is controlled by `KD_FEATURE_SET`. `auto` (default) uses the six basic features for smaller profiles and switches to all 21 features after 100 enrollment windows; `basic` and `extended` force a feature set. The application still computes and stores all 21 feature values for each window.

## Phase 9 — Advanced behavioural intelligence

The administrator dashboard includes a cross-session behavioural deviation report. For each enrolled user, it compares up to the latest 30 monitoring feature windows with the descriptive feature baseline stored at enrollment. It reports the average absolute standardized deviation, the most changed feature, the number of sessions represented, and how many represented sessions show elevated deviation.

The report uses a descriptive threshold of 1.5 baseline standard deviations to label elevated deviation. This is an analytics indicator only: it does not change the authentication risk engine, trigger a lock, retrain either one-class model, or claim that a different person is using the account. Changes can arise from normal variation such as fatigue, keyboard/device differences, or environment. The report never returns typed text or raw key events.

The cross-session security summary was also adjusted so risk-score rows and alert rows are aggregated independently. This prevents multi-table joins from multiplying records and overstating re-authentication counts.


## Phase 10 — Adaptive authentication & model reliability diagnostics

The administrator overview now includes an evidence and behavioural-trend diagnostic for each enrolled user. It reports enrollment-window count, recent monitoring-window count, represented sessions, recent scored model votes, and the proportion of votes that were decisive (0 or 1) rather than mixed (0.5). This is a description of recorded vote outputs, not a calibrated probability, identity-confidence score, or measured model accuracy.

For gradual-change visibility, the diagnostic compares the newest 15 monitoring feature windows with the preceding 15 (when at least five windows are available in each group). It calculates the average absolute median shift across available baseline features in units of each feature's enrollment standard deviation, and identifies the feature with the largest shift. Evidence is labelled sufficient only when at least 20 monitoring windows and 10 scored votes are available; otherwise it is labelled limited or insufficient.

These diagnostics are administrator-facing monitoring aids only. They do not alter the live risk engine, change thresholds, automatically adapt the trusted baseline, retrain Isolation Forest or One-Class SVM, or trigger re-authentication. Normal changes in typing conditions can affect the measurements. No typed text or raw key events are returned by this endpoint.

## Phase 14 — Desktop agent health and device-session management

The administrator dashboard now has a separate **Devices** section for system-wide desktop-agent sessions. It shows the username, operating-system label supplied by the agent, session, heartbeat freshness, number of key events sent, scored windows, latest available risk level, and session controls. Administrators can request re-authentication or end a desktop-agent session from this view.

The agent sends a heartbeat every 20 seconds. The dashboard labels a desktop session **Online** when its most recent heartbeat is no more than 60 seconds old, **Disconnected** when the session remains open but the heartbeat is stale, and **Ended** after the session is closed. A stale heartbeat is not treated as proof that the user has stopped typing; it is only an agent-connectivity indicator. Existing session cleanup still closes sessions after the configured stale-session period.

A `device_label` field stores only the coarse platform name (`Windows`, `Darwin`, or `Linux`) supplied by the visible agent. The project does not create a hardware fingerprint, collect a device serial number, or inspect application/window names. The device list represents agent sessions, not a permanent inventory of physical computers.

The new endpoint is `GET /admin/devices`. The schema migration adds the optional `sessions.device_label` field to existing SQLite and PostgreSQL databases without deleting existing users, profiles, sessions, or keystroke data.

## 5. Main application areas

### User workspace
- Fixed passage for consistent enrollment collection.
- Enrollment progress toward 250 valid windows.
- Live capture counts and typing timing summaries.
- Profile information and password change.
- Re-authentication prompt when a session is locked.

### Administrator dashboard
- Registered-user and session overview.
- Active, idle, and agent session visibility.
- Separate Devices section with desktop-agent heartbeat health and session controls.
- Session drill-down with risk history and latest feature values.
- Session lock/end actions and security alerts.
- CSV security report export.

### Optional desktop agent
The `agent/` folder contains a separate system-wide keyboard rhythm collector. It requires explicit consent and a normal user account. It sends only coarse key classes and press/release times. The visible desktop control panel can start and stop it. Read [agent/README.md](agent/README.md) before using it. The agent is not a hidden service and should only be used on a device/account where the participant has agreed.

## 6. Technology stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite, JavaScript, CSS |
| Backend API | Python, FastAPI, Uvicorn, Pydantic |
| Data processing | NumPy, Pandas, scikit-learn |
| Machine learning | Isolation Forest, One-Class SVM |
| Model persistence | Joblib |
| Password security | bcrypt |
| Authentication | JWT bearer tokens |
| Database | SQLite locally; PostgreSQL when `DATABASE_URL` is configured |
| Desktop capture | pynput (optional agent) |

## 7. Run locally

### Requirements
- Python 3.10 or later
- Node.js 18 or later and npm
- Git (optional)

### Backend

```bash
cd backend
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

macOS/Linux:

```bash
source .venv/bin/activate
```

Install and start:

```bash
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

The local SQLite database and model files are created under the backend working directory unless `KD_DB` or `KD_MODELS` is set.

### Frontend

Open a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. For a deployed backend, set `VITE_API_URL` to the backend base URL before building the frontend, for example:

```env
VITE_API_URL=https://your-backend-service.example.com
```

Do not add a trailing slash to the URL.

## 8. Configuration

| Variable | Purpose |
|---|---|
| `VITE_API_URL` | Backend base URL used by the frontend build |
| `DATABASE_URL` | PostgreSQL connection string; when absent, SQLite is used |
| `KD_DB` | Optional SQLite database path |
| `KD_MODELS` | Directory used to save/load trained models |
| `KD_JWT_SECRET` | JWT signing secret; use a random value of at least 32 characters in deployment |
| `KD_ADMIN_USER` | Initial administrator username (default: `admin`) |
| `KD_ADMIN_PASSWORD` | Initial administrator password; set a strong value in deployment |
| `KD_FEATURE_SET` | `auto`, `basic`, or `extended` model feature selection |

The local development administrator defaults to `admin` / `admin12345`. Change this immediately for any shared or deployed environment. Production startup requires a strong `KD_ADMIN_PASSWORD` and `KD_JWT_SECRET`.

## 9. Testing

From the backend directory:

```bash
pip install -r requirements-dev.txt
pytest tests
```

The tests cover password policy, account/profile endpoints, the keystroke pipeline, risk handling, admin endpoints, agent consent/flow, and the Backspace/error-correction feature calculations. Simulated typing is used for automated pipeline tests; it is not a substitute for evaluation with real consenting participants.

## 10. Evaluation

`backend/evaluate.py` can evaluate saved sessions and, where a suitable benchmark file is supplied, benchmark typing data. See its command-line help for supported inputs:

```bash
cd backend
python evaluate.py --help
```

Report FAR, FRR, EER, detection rate, and detection latency only after running the evaluation on clearly separated enrollment and test sessions. Do not present simulated-test values as real-user accuracy.

## 11. Deployment notes

The backend can be hosted on a Python web service and the frontend can be built/deployed as a static Vite site. Configure the frontend's `VITE_API_URL` with the deployed backend URL. For PostgreSQL deployment, set `DATABASE_URL`, `KD_JWT_SECRET`, and `KD_ADMIN_PASSWORD` in the backend service environment. See [backend/RENDER_DEPLOY.md](backend/RENDER_DEPLOY.md) for the project's deployment notes.

A free hosting instance may sleep when idle. Its first request after inactivity can take noticeably longer while the service starts. This is a hosting cold-start delay, not necessarily a slow login operation. The sign-in page now sends a lightweight `/health` request as soon as it opens so the backend can begin waking while the user enters credentials. A continuously running paid instance avoids this sleep behaviour.

## 12. Project limitations and future work

- Browser capture works only while the user types in the collection area; the desktop agent is a separate opt-in option.
- Typing rhythm can change with fatigue, keyboard type, posture, or environment. Larger and diverse genuine-user datasets are needed for reliable calibration.
- A 250-window enrollment target improves the amount of training data but does not by itself prove accuracy or resistance to every attack.
- The desktop agent's global keyboard hook depends on operating-system permissions and platform restrictions; Linux Wayland environments may block global capture.
- The Devices section reports agent-session connectivity, not a guaranteed inventory of physical machines. Real-world capture, heartbeat interruption, and workstation locking still require testing on each target operating system.
- Future work includes broader participant evaluation, threshold calibration with separate validation data, improved deployment monitoring, and accessibility/usability testing.

## 13. Repository structure

```text
project/
├── agent/
│   ├── kd_agent.py
│   ├── requirements.txt
│   └── README.md
├── backend/
│   ├── main.py
│   ├── engine.py
│   ├── evaluate.py
│   ├── requirements.txt
│   └── tests/
└── frontend/
    ├── src/
    │   ├── App.jsx
    │   ├── index.css
    │   └── main.jsx
    ├── package.json
    └── vite.config.js
```

## Admin dashboard live-monitoring updates

The admin dashboard now separates each selected user's information into three tabs:

- **Profile & live risk** — enrollment status and currently active sessions.
- **Session history** — that user's sessions and individual session drill-down.
- **Alerts** — security alerts for the selected user.

The Users page also includes a latest-alert feed across all users. The admin polling refreshes overview, users, sessions, and alerts every eight seconds. When a session is selected, its risk timeline, latest feature vector, and recent keystroke events are refreshed on the same interval without requiring the admin to close and reopen the session. API GET requests use `cache: "no-store"` so the browser does not reuse cached monitoring responses.

## Performance notes

- The PostgreSQL deployment uses a small `psycopg_pool` connection pool so API requests can reuse warm Supabase connections instead of opening a new TLS/database connection for every request.
- The admin session overview now retrieves each session's latest risk value in the main query rather than issuing extra risk/timeline queries for every listed session.
- The admin dashboard refreshes its overview every 8 seconds, and a selected user's detail is refreshed independently; selecting a user no longer triggers a full detail reload every time the global session list refreshes.
- Render free web services can still take a while to wake after a period without traffic. Connection pooling improves warm requests but cannot remove the provider's cold-start delay.


## Explainable anomaly signals

During monitoring, the latest scored window can include feature-level explanations
compared with the enrolled behavioural baseline. The API reports the observed value,
baseline mean, an approximate usual range (mean ± one standard deviation), deviation
in standard-deviation units, direction, and a descriptive severity. These values are
supporting signals for review; they are not proof of identity and do not independently
change the risk decision. Raw typed text is not collected for these explanations.


### Persistent medium-risk session handling

Medium risk increases monitoring frequency. If three consecutive scored windows remain
at medium risk, the session is moved to `reauth_required` and the user must verify their
password before monitoring resumes. A low-risk or high-risk result breaks the medium-risk
streak; high risk continues to trigger the existing immediate re-authentication response.
The desktop agent receives the session status through its existing heartbeat/keystroke
response flow and starts its existing lock-and-reauthentication process.


### Desktop agent connection recovery

The desktop agent now reports connectivity loss and recovery, does not persist keystroke
events during an outage, and starts a fresh typing segment after reconnecting. A server
response indicating a closed or revoked session stops the agent and requires a new sign-in.
This avoids replaying stale timing data after a network interruption.


### Phase 7 – Security analytics

The administrator overview includes daily low/medium/high risk-window counts for the last
14 days and per-user descriptive stability indicators based on up to the latest 30 scored
windows per user across sessions. These indicators are historical summaries only. They do
not change model predictions, risk thresholds, profile adaptation, or authentication actions.
The analytics endpoints return aggregate risk metadata and do not expose typed text.


## Phase 8 — Authentication intelligence

The administrator overview now includes a 30-day cross-session security summary. It reports recorded high-risk sessions, re-authentication alert events, recurring activity indicators, and a recent security-history feed. The summaries are descriptive and do not independently classify an account as compromised or change authentication decisions. The endpoint is administrator-only and returns risk/alert metadata, never typed text or raw key events.


## Phase 11 – Intelligent Security Response

The admin overview now includes advisory session-response guidance for the last seven days. It groups recent scored windows and re-authentication events by session and prioritises administrator attention as Review, Verify, Monitor, or Observe. Each recommendation includes the recorded evidence reason.

This is an administrator decision-support feature only. It does not automatically re-authenticate or lock a session, alter risk thresholds, retrain models, or change the existing authentication decision pipeline. It uses risk metadata and session records only; typed text is not collected or displayed by this feature.

## Phase 12 — System-wide desktop agent activation

This phase makes the system-wide keyboard agent easier to install and launch on a participant's own computer. The desktop agent is separate from the website: once the participant explicitly starts it and signs in, it observes typing rhythm in supported desktop applications, including other browser tabs, text editors, and chat applications. It does not require the user to keep the project website open while typing. The backend and internet connection must remain available for live scoring.

### Windows quick start
1. Open the project's `agent` folder.
2. Double-click `install_windows.bat` once. This creates a local Python virtual environment and installs the agent dependencies.
3. Double-click `start_windows.bat` whenever you want to monitor system-wide typing.
4. Enter the deployed backend's HTTPS URL, enter your normal user credentials, review the privacy notice, and explicitly tick the consent checkbox.
5. Keep the visible desktop control panel open while monitoring. Use its Stop button to end monitoring.

### macOS and Linux quick start
Open a terminal in the `agent` folder and run `./start_unix.sh`. On macOS, allow Input Monitoring and Accessibility permissions when prompted. Linux global capture is supported on X11; Wayland generally blocks global keyboard hooks.

### Connection and safety
The agent checks `/health` before requesting account credentials. Remote backend URLs must use HTTPS; plain HTTP is accepted only for localhost development. It requires explicit consent, has no hidden mode or automatic startup, and does not persist offline keystroke batches. If the backend is unreachable, events during the outage are discarded and a fresh timing segment starts after reconnection. The website avoids duplicate capture while an agent heartbeat is active. Global capture still depends on operating-system permissions and must be validated on the actual target computer.

The agent only sends coarse key classes and press/release timing. It does not send typed characters, words, passwords, screenshots, clipboard contents, window titles, URLs, or files. Use it only on a computer and account where the participant has explicitly agreed.

## Phase 13 — Desktop control panel and packaging

The Windows desktop agent now includes a visible Tkinter control panel for backend
configuration, sign-in, explicit consent, monitoring status, activity output, and
stopping the agent. A Windows PyInstaller build script is included. The system-wide
agent remains visible and user-controlled; it is not a hidden service or auto-start
process. The website and desktop agent continue to use the same backend and
authentication/risk engine.

## Deployment layout (important)

This archive is structured with `backend/`, `frontend/`, and `agent/` directly at the repository root. In Render, set the backend service root directory to `backend`; in Vercel, set the project root directory to `frontend`. The frontend uses `VITE_API_URL` when configured and otherwise defaults to the project's Render API URL. The backend CORS defaults include the deployed Vercel origin; if `KD_CORS_ORIGINS` is explicitly set in Render, make sure it includes `https://keystroke-dynamics-authentication-one.vercel.app` (without a trailing slash).


## Phase 15 — Website interface refresh

The website now uses a unified midnight-navy interface with restrained cyan and amber accents. The refresh updates the public landing page, sign-in/register screens, user workspace, profile, and administrator console while retaining the existing React components and API contracts. It also improves contrast for tables, form controls, navigation, session cards, alerts, and responsive layouts. Reduced-motion preferences and visible keyboard focus styling are retained. No authentication, keystroke collection, model, database, or risk-scoring logic was changed in this phase.

## Remaining website work

- Add graphical trend visualizations to complement the current historical analytics tables.
- Complete responsive, accessibility, and end-to-end checks on the deployed website after the remaining development work.
- Validate the system-wide desktop agent on the target operating systems separately; this is not required for the website-only workflow.

## Phase 16 website enhancements

- Added an administrator-only permanent user deletion endpoint: `DELETE /admin/users/{user_id}`. It removes the selected user's sessions, keystroke events, feature vectors, risk scores, alerts, behavioral profiles, model-cache entries, and model files contained within the configured models directory. Administrator accounts cannot be deleted through this endpoint.
- Added a confirmation flow to the Admin user profile before permanent deletion.
- Added a stacked daily risk-trend chart (low / medium / high) to the Admin overview, while retaining the accessible daily-value table.
- Added an in-flight guard to prevent overlapping Admin dashboard refresh cycles from piling up database requests.
- No database reset or schema migration is required for these changes.

The system-wide desktop agent remains a separate setup and real-device validation task.

## Phase 17 – Self-service profile editing

Users and administrators can edit their account username and display name from **My profile → Edit profile**. Saving requires the current password. Usernames are validated (3–32 characters: letters, numbers, dot, underscore or hyphen) and checked for case-insensitive uniqueness. The migration adds a `display_name` column with an empty default, preserving existing accounts. The update changes only the account's username/display name; it does not recreate the user or modify enrolled keystroke data, trained models, sessions, events, or risk history.

## Phase 18 — Authentication responsiveness and database connection efficiency

Registration now computes the bcrypt password hash before acquiring a database connection. Login reads the credential record, releases the pooled connection while bcrypt verifies the password, and then opens a short transaction to create the session. This avoids holding one of the limited PostgreSQL pool connections during CPU-intensive password hashing. The bcrypt algorithm and its configured work factor are unchanged; password security has not been weakened for speed.

The registration form now renders the known password-policy checklist immediately while it retrieves the backend policy in the background. The backend remains authoritative and validates every submitted password. This removes an avoidable initial loading delay from the registration screen when the policy endpoint is slow.

These changes reduce avoidable connection-pool occupancy and perceived registration-form wait time. They do not guarantee a particular login duration: bcrypt verification still intentionally consumes CPU, and actual latency depends on the Render instance and database.


## Phase 19 — Admin user directory filters and sorting

The Admin Users directory now supports filtering by online/offline presence and training status, in addition to username search. Administrators can sort the visible list by recent activity, username (A–Z), or session count. The list count reflects the current filtered results, and a clear-filters action restores the full directory. Presence is derived from the same recent-session activity rule already used by the Admin dashboard; this does not introduce background monitoring or change session status. All filtering and sorting are client-side over the existing `/admin/users` and `/admin/sessions` responses, so no database migration or data reset is required.


## Phase 20 – Expanded risk analytics and reporting

- Admin risk history supports 7-, 14-, 30- and 90-day reporting periods.
- The analytics summary reports low, medium and high scored-window totals and the high-risk share for the selected period.
- Administrators can export daily risk totals and a period summary as a CSV file.
- Analytics exports contain aggregate risk counts only; they do not contain typed text or raw keystrokes.
- Existing risk scoring and authentication decisions are unchanged.

## Phase 21 – Authentication and request hardening

- Web and desktop-agent login now apply failed-attempt limits by normalized account name and direct peer IP, reducing repeated password guessing from one account or one network address.
- Registration is limited per direct peer IP to reduce automated account creation.
- Authentication request fields now have explicit username/password length bounds to reject oversized input early.
- The desktop-agent login releases its database connection before bcrypt verification, then confirms the account still exists before creating the session.
- Password hashing strength and the existing consent requirement for desktop-agent monitoring are unchanged.

**Deployment note:** These in-memory attempt counters are process-local. They help protect a single running API process, but they are not a substitute for a shared rate-limit store or edge/WAF protection when running multiple workers or instances. The direct peer IP is used; forwarded headers are intentionally not trusted by this application.

## Phase 22 – Session lifecycle and liveness reliability

- Desktop-agent heartbeats now refresh both `last_heartbeat` and the session activity timestamp, so Admin presence and idle reporting use the actual agent liveness signal.
- Added `GET /sessions/current/status` for the signed-in client to inspect its own session status, session kind, last activity and idle duration. It exposes no other user's session data.
- Stale-session cleanup now compares parsed timestamps in Python instead of relying on the SQL `GREATEST` function, improving compatibility between SQLite development/test databases and PostgreSQL production databases.
- Web sessions retain the existing 30-minute inactivity cleanup rule. Agent sessions are closed after two minutes without a heartbeat. The existing 90-second Admin idle indicator remains a display state, not an automatic lock.
- Existing sessions and historical records are retained; no database migration or reset is required.

## Phase 23 — Complete website UI redesign

Phase 23 introduces a presentation-only visual refresh across the public landing page, authentication screens, user workspace, profile views, and administrator console. The new visual system uses a deep navy interface, restrained cyan/blue accents, clearer typography and spacing, redesigned cards, tables, controls, risk indicators, and responsive layouts for smaller screens. Reduced-motion preferences and visible keyboard focus styles are retained. No API routes, authentication rules, database schema, model behaviour, or keystroke-capture logic were intentionally changed in this phase.


## Phase 25 — System-wide agent controls

- Added pause/resume controls to the visible Windows desktop control panel.
- Pausing stops keyboard event collection immediately, clears pending in-memory timing events, and keeps the authenticated heartbeat alive.
- Resuming starts a fresh typing segment so timing windows are not joined across a pause.
- Clarified that the agent cannot identify password fields in third-party applications; users should pause collection before entering passwords or other sensitive information.
- Existing website, backend risk engine, enrolled profiles, and database schema are unchanged.


## Phase 26 — Desktop-agent reliability

- Added a synchronized capture controller so keyboard callbacks cannot cross a Pause/Resume boundary; queued events are discarded when pausing or resuming.
- Re-authentication now performs one password check per attempt, with a maximum of five attempts and only one workstation lock per verification flow.
- The desktop control panel sends an explicit Stop command before using process termination as a fallback.
- Added focused tests for pause isolation and bounded re-authentication.
- Website, backend API, database schema, enrolled profiles, and risk-scoring rules are unchanged.
- Real Windows GUI, keyboard-hook, and workstation-lock validation remains pending on the target computer.


## Desktop agent Windows packaging (Phase 27)

The optional system-wide desktop agent now has a validated Windows setup flow
and a two-executable packaging layout. Run `agent/install_windows.bat`, then
`agent/start_windows.bat`. For portable executable packaging, run
`agent/build_windows_exe.bat` on Windows and keep both generated executables
together. The agent remains visible, requires explicit consent, and does not
install a hidden service or autostart entry. Offline typing events are discarded
and are never replayed after reconnection.


## Phase 28 — Windows desktop application wrapper

- Added an Electron desktop shell that opens the existing deployed React dashboard, preserving the current frontend, authentication flow, API, backend deployment, and Supabase database.
- Added a native application menu entry to launch the existing visible Python desktop-agent control panel.
- Added a Windows NSIS installer build that bundles the agent GUI and companion engine executables alongside the Electron application.
- The agent is not auto-started. Users must launch it explicitly, sign in, and provide consent in its visible control panel.
- External HTTPS links open in the system browser; in-app navigation is restricted to the configured dashboard origin. Node.js integration is disabled in the remote renderer.
- This is an integrated desktop installer and launch workflow; the dashboard and agent remain separate processes. Windows installer creation and real-device validation must be completed on Windows.

## Phase 29 — Desktop application integration and release readiness

- The Electron shell now passes the existing deployed FastAPI URL into the visible agent control panel, replacing the generic placeholder backend address.
- Added a single-instance guard so repeated launches focus the existing dashboard rather than opening duplicate desktop windows.
- Added `Ctrl+Shift+K` as a shortcut for opening the visible system-wide agent.
- Hardened agent startup error handling so a failed process launch clears the password field and does not leave the UI in a false running state. Passwords continue to travel through the child process stdin pipe, not command-line arguments.
- Closing the agent control panel now waits for a requested graceful stop rather than destroying the controls immediately.
- Added a Windows clean-machine build and release acceptance checklist.
- No backend routes, risk-scoring rules, database schema, enrolled profiles, or existing user records were changed.
- Windows installer creation, code signing, and real-device acceptance checks remain to be completed on Windows.


## Phase 30 — desktop application synchronization

The Electron desktop shell now has a local Agent Status panel. It reads non-sensitive operational metadata published by the Python engine, including running/paused/offline state, backend connectivity, current risk label, session ID, mode, and scored-window count. The status panel refreshes every two seconds and can open the existing visible agent control panel. No raw keyboard events or typed content are written to the local status file. This is a local desktop status view; it does not alter the deployed website, backend, database, or enrolled profiles.


## Desktop packaging (Phase 32)

For a Windows release, use `desktop\build_windows_desktop.bat` from the extracted project root on Windows 10/11 x64. The script builds the visible agent control panel and its engine, verifies both executables and Electron resources, then creates the NSIS installer. See `desktop/README.md` and `desktop/BUILD_CHECKLIST.md`. A successful packaging preflight is not a substitute for clean-machine Windows acceptance testing.
