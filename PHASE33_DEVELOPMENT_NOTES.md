# Phase 33 — Desktop runtime and agent lifecycle hardening

## Development changes

- Added bounded shutdown behavior to the visible agent control panel. A Stop request first sends the normal `STOP` command and allows up to 12 seconds for the agent to close its listener and log out. If it does not exit, the control panel requests process termination and then force-exits after a further bounded wait. Closing the control panel while monitoring is active still requires explicit confirmation.
- Hardened the Electron status bridge. IPC calls are accepted only from the hosted dashboard window or the app-owned local agent-status window.
- Normalized the local agent-status payload: known state values only, bounded strings and counters, finite timestamps, and a size limit. Invalid or malformed status data falls back to a safe `not_started` response.
- Kept session tokens and raw keystroke events out of the local status file. The status contract remains operational metadata only.
- Preserved the existing hosted FastAPI backend and Supabase database. No schema, account, profile, or enrollment migration is part of this phase.

## Validation performed in this environment

- Python syntax compilation for `agent/kd_agent.py` and `agent/kd_agent_gui.py`.
- Node syntax checks for Electron main/preload/status scripts.
- Packaging configuration and ZIP integrity checks.

## Not claimed

- No Windows GUI, global keyboard-hook, installer, SmartScreen, or clean-machine test was run here.
- A forced process termination is a last-resort fallback; if used, the backend may retain the session until its normal heartbeat/session timeout expires.
- Users must continue to pause collection before typing passwords or sensitive information in third-party applications; password-field detection is not provided.
