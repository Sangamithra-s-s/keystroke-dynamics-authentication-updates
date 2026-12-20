#!/usr/bin/env python3
"""
KD Agent - system-wide typing-rhythm agent for the Continuous Authentication project.

WHAT IT DOES
    Watches typing in ALL applications (every browser tab, editor, chat app, ...) and sends the typing RHYTHM to the
    authentication server, which scores it against your behavioral profile.

WHAT IT SENDS
    For every key: a class (space, bs, L, R, other, mod) plus press and release times in milliseconds.
    It NEVER sends the characters you type. A key is looked at for a moment, on this computer, only to decide its
    class (for example "left-hand letter"), and is then discarded. Keyboard shortcuts (Ctrl/Alt/Cmd held) are ignored.

WHAT IT DOES NOT DO
    No hidden mode, no autostart, no screenshots, no clipboard, no file access, and no network traffic except to the
    server you name. It runs in a visible window and you stop it any time with Ctrl+C.

ON HIGH RISK
    It locks the workstation (unless --no-lock) and, once you are back, asks for your account password to resume.

Run:  python kd_agent.py --server http://localhost:8000
"""
import argparse
import getpass
import json
import os
import platform
import queue
import threading
import subprocess
import sys
import time
from urllib.parse import urlparse

CHUNK = 15            # keys per upload (same as the website)
PAUSE_S = 5.0         # a pause this long ends a typing segment
HEARTBEAT_S = 20.0    # sign of life; also picks up an administrator locking the session
REPORT_S = 30.0       # how often to print a status line
STATUS_FILE = os.environ.get("KD_AGENT_STATUS_FILE", "").strip()

def publish_status(state, **fields):
    """Publish non-sensitive agent health to the local desktop shell; never write key events."""
    if not STATUS_FILE:
        return
    payload = {"state": state, "updated_at": time.time(), **fields}
    try:
        os.makedirs(os.path.dirname(STATUS_FILE), exist_ok=True)
        temporary = STATUS_FILE + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle)
        os.replace(temporary, STATUS_FILE)
    except OSError:
        pass
LEFT = set("qwertasdfgzxcvb")                      # QWERTY left-hand letters
MOD_NAMES = {"shift", "shift_l", "shift_r", "ctrl", "ctrl_l", "ctrl_r", "alt", "alt_l", "alt_r", "alt_gr",
             "cmd", "cmd_l", "cmd_r", "caps_lock"}
SHORTCUT_MODS = {"ctrl", "ctrl_l", "ctrl_r", "alt", "alt_l", "alt_r", "alt_gr", "cmd", "cmd_l", "cmd_r"}

CONSENT_TEXT = """
==================== KD Agent: system-wide typing monitor ====================
This program watches your typing in ALL applications, not just one web page.

  Sent to the server : for each key, only its CLASS (space, backspace, left-hand
                       letter, right-hand letter, other) and press/release times.
  Never sent         : the characters you type, passwords, words or sentences.
  Shortcuts          : keys pressed while Ctrl/Alt/Cmd is held are ignored.
  If risk is High    : your computer is locked (disable with --no-lock), and you must
                       enter your account password to continue.
  To stop            : press Ctrl+C in this window. It never hides and never restarts itself.

Only run this on your own computer, for your own account, and only if you agree.
==============================================================================
"""


# ------------------------------------------------------------------------ key classification (local only)
def classify(key):
    """Class of a key from a pynput key object: space | bs | mod | L | R | other.
    The character is read only here, to decide the class, and is never stored or sent."""
    name = getattr(key, "name", None)
    if name == "space":
        return "space"
    if name == "backspace":
        return "bs"
    if name in MOD_NAMES:
        return "mod"
    if name is not None:               # enter, tab, arrows, delete, function keys, ...
        return "other"
    ch = getattr(key, "char", None)
    if ch and len(ch) == 1 and ch.isascii() and ch.isalpha():
        return "L" if ch.lower() in LEFT else "R"
    return "other"


def key_id(key):
    name = getattr(key, "name", None)
    if name:
        return name
    vk = getattr(key, "vk", None)
    if vk is not None:
        return vk
    ch = getattr(key, "char", None)
    return ch.lower() if ch else repr(key)


class KeyCapture:
    """Turns raw press/release callbacks into (class, press_ms, release_ms) events."""

    def __init__(self, emit, clock=time.perf_counter):
        self.emit, self.clock = emit, clock
        self.down = {}            # key id -> (class or None, press_ms)
        self.shortcut = set()     # Ctrl/Alt/Cmd keys currently held

    def reset(self):
        self.down.clear()
        self.shortcut.clear()

    def on_press(self, key):
        kid = key_id(key)
        if kid in self.down:      # OS auto-repeat of a held key
            return
        name = getattr(key, "name", None)
        if name in SHORTCUT_MODS:
            self.shortcut.add(kid)
        ignored = bool(self.shortcut) and name not in SHORTCUT_MODS     # a shortcut such as Ctrl+C
        self.down[kid] = (None if ignored else classify(key), self.clock() * 1000.0)

    def on_release(self, key):
        kid = key_id(key)
        self.shortcut.discard(kid)
        item = self.down.pop(kid, None)
        if item is not None and item[0] is not None:
            self.emit(item[0], round(item[1], 2), round(self.clock() * 1000.0, 2))


# ------------------------------------------------------------------------ server connection
class ApiClient:
    def __init__(self, base, token=None):
        import requests
        self.base, self.token, self.s = base.rstrip("/"), token, requests.Session()

    def request(self, method, path, json=None):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        r = self.s.request(method, self.base + path, json=json, headers=headers, timeout=8)
        try:
            data = r.json()
        except ValueError:
            data = None
        return r.status_code, data


class SessionEnded(Exception):
    pass


class CaptureController:
    """Serialize keyboard callbacks with pause/resume so no event crosses a pause boundary."""

    def __init__(self, capture, events):
        self.capture, self.events = capture, events
        self.enabled = True
        self.lock = threading.RLock()

    def on_press(self, key):
        with self.lock:
            if self.enabled:
                self.capture.on_press(key)

    def on_release(self, key):
        with self.lock:
            if self.enabled:
                self.capture.on_release(key)

    def _discard_pending(self):
        while True:
            try:
                self.events.get_nowait()
            except queue.Empty:
                break

    def pause(self):
        with self.lock:
            self.enabled = False
            self.capture.reset()
            self._discard_pending()

    def resume(self):
        with self.lock:
            self.capture.reset()
            self._discard_pending()
            self.enabled = True


class AgentCore:
    """Buffers events, uploads them in chunks, sends heartbeats and reacts to a High-risk or admin lock.
    Single-threaded: the keyboard thread only puts events on a queue."""

    def __init__(self, api, lock_and_reauth, on_resume=lambda: None, log=print, clock=time.monotonic):
        self.api, self.lock_and_reauth, self.on_resume, self.log, self.clock = api, lock_and_reauth, on_resume, log, clock
        self.buffer, self.new_segment, self.locked = [], True, False
        self.last_event, self.last_beat, self.last_report = None, clock(), clock()
        self.sent, self.windows, self.mode, self.level = 0, 0, "enrollment", None
        self.connection_state, self.consecutive_failures = "online", 0
        self.session_id = None
        self.paused = False
        self.publish()

    def publish(self):
        publish_status("paused" if self.paused else ("offline" if self.connection_state == "offline" else "running"),
                       session_id=self.session_id, risk_level=self.level, mode=self.mode,
                       windows=self.windows, sent_keys=self.sent, connection=self.connection_state)

    def add_event(self, cls, press, release):
        if self.locked:
            return
        self.buffer.append({"key_code": cls, "press_time": press, "release_time": release})
        self.last_event = self.clock()
        if len(self.buffer) >= CHUNK:
            self.flush()

    def flush(self):
        if not self.buffer or self.locked:
            return
        chunk, self.buffer = self.buffer, []
        try:
            status, data = self.api.request("POST", "/keystrokes", {"new_segment": self.new_segment, "events": chunk})
        except Exception as ex:          # never persist or queue raw timing events while offline
            self._connection_failed(type(ex).__name__)
            self.new_segment = True
            return
        if status == 200:
            self._connection_restored()
            self.new_segment = False
            self.sent += len(chunk)
            self.windows += data.get("new_windows", 0)
            self.mode = data.get("mode", self.mode)
            self.level = (data.get("risk") or {}).get("level", self.level)
            self.publish()
            if data.get("session_status") == "reauth_required":
                self.lock_flow()
        elif status == 423:
            self._connection_restored()
            self.lock_flow()
        elif status in (401, 403, 404):
            raise SessionEnded("The server no longer accepts this session. Sign in again to restart monitoring.")
        else:
            self._connection_failed(f"HTTP {status}")

    def _connection_failed(self, reason):
        self.consecutive_failures += 1
        if self.connection_state != "offline":
            self.log(f"Server connection unavailable ({reason}). Live typing events will not be stored locally; reconnecting automatically.")
        self.connection_state = "offline"
        self.publish()

    def _connection_restored(self):
        if self.connection_state == "offline":
            self.log("Server connection restored. Starting a fresh typing segment; events from the outage were not retained.")
        self.connection_state = "online"
        self.consecutive_failures = 0
        self.publish()

    def heartbeat(self):
        self.last_beat = self.clock()
        try:
            status, data = self.api.request("POST", "/agent/heartbeat")
        except Exception as ex:
            self._connection_failed(type(ex).__name__)
            return
        if status == 200:
            self._connection_restored()
            self.publish()  # refresh the local desktop status heartbeat even when risk is unchanged
            server_state = (data or {}).get("status")
            if server_state == "reauth_required":
                self.lock_flow()
            elif server_state == "closed":
                raise SessionEnded("The server closed this session. Sign in again to restart monitoring.")
        elif status == 423:
            self._connection_restored()
            self.lock_flow()
        elif status in (401, 403, 404):
            raise SessionEnded("The server closed or revoked this session. Sign in again to restart monitoring.")
        else:
            self._connection_failed(f"HTTP {status}")

    def lock_flow(self):
        self.locked, self.buffer = True, []
        publish_status("reauth_required", session_id=self.session_id, risk_level=self.level, mode=self.mode,
                       windows=self.windows, sent_keys=self.sent, connection=self.connection_state)
        self.log("Typing looks different from your profile (or an admin locked the session): locking and asking for your password.")
        for _ in range(5):
            if self.lock_and_reauth(self.api):
                break
        else:
            raise SessionEnded("Verification failed several times; monitoring stopped.")
        self.locked, self.new_segment, self.last_event = False, True, None
        self._connection_restored()
        self.on_resume()
        self.publish()
        self.log("Verified. Monitoring resumed.")

    def tick(self):
        now = self.clock()
        if self.last_event is not None and now - self.last_event >= PAUSE_S:
            self.flush()
            self.new_segment = True
        if now - self.last_beat >= HEARTBEAT_S:
            self.heartbeat()
        if now - self.last_report >= REPORT_S:
            self.last_report = now
            if self.sent:
                self.log(f"[{time.strftime('%H:%M:%S')}] sent {self.sent} keys, {self.windows} windows, mode: {self.mode}"
                         + (f", risk: {self.level}" if self.mode == "monitoring" and self.level else ""))


# ------------------------------------------------------------------------ operating system helpers
def lock_workstation():
    system = platform.system()
    try:
        if system == "Windows":
            import ctypes
            ctypes.windll.user32.LockWorkStation()
        elif system == "Darwin":
            subprocess.run(["pmset", "displaysleepnow"], check=False)       # locks if "require password" is on
        else:
            subprocess.run(["loginctl", "lock-session"], check=False)
    except Exception as ex:
        print(f"Could not lock the workstation automatically: {ex}")


def ask_password(prompt):
    try:
        import tkinter as tk
        from tkinter import simpledialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        pw = simpledialog.askstring("Verify it's you", prompt, show="*", parent=root)
        root.destroy()
        return pw or ""
    except Exception:
        return getpass.getpass(prompt + " ")


def make_lock_and_reauth(session_id, do_lock):
    """Perform one password attempt; AgentCore owns the bounded retry policy."""
    workstation_locked = False
    def run(api):
        nonlocal workstation_locked
        if do_lock and not workstation_locked:
            lock_workstation()
            workstation_locked = True
            time.sleep(3)
        pw = ask_password("Your typing looks different from usual.\nEnter your account password to resume:")
        if not pw:
            print("Verification cancelled.")
            return False
        status, _data = api.request("POST", f"/sessions/{session_id}/reauth", {"password": pw})
        if status != 200:
            print("Wrong password or verification rejected.")
            return False
        return True
    return run


# ------------------------------------------------------------------------ main
def validate_server_url(value):
    """Require HTTPS for remote servers so account credentials are not sent in clear text."""
    parsed = urlparse(value)
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Enter a complete server URL, including https://")
    if parsed.scheme != "https" and parsed.hostname not in local_hosts:
        raise ValueError("Remote servers must use HTTPS. Use your Render https:// URL.")
    return value.rstrip("/")


def main():
    ap = argparse.ArgumentParser(description="System-wide typing-rhythm agent (see the header of this file).")
    ap.add_argument("--server", default="http://localhost:8000")
    ap.add_argument("--username")
    ap.add_argument("--no-lock", action="store_true", help="show the password prompt but do not lock the computer")
    ap.add_argument("--yes", action="store_true", help="skip the typed confirmation (the GUI requires explicit consent)")
    ap.add_argument("--password-stdin", action="store_true", help="read password from stdin for the visible desktop GUI")
    ap.add_argument("--control-stdin", action="store_true", help="accept PAUSE/RESUME commands from the visible desktop control panel")
    args = ap.parse_args()

    try:
        args.server = validate_server_url(args.server)
    except ValueError as ex:
        sys.exit(str(ex))

    print(CONSENT_TEXT)
    if not args.yes and input("Type YES to start monitoring: ").strip().lower() != "yes":
        sys.exit("Not started.")
    # Check the configured backend before asking for account credentials.
    try:
        health_status, health_data = ApiClient(args.server).request("GET", "/health")
    except Exception as ex:
        sys.exit(f"Cannot reach backend at {args.server}: {type(ex).__name__}. Check the Render service and URL.")
    if health_status != 200:
        sys.exit(f"Backend health check failed (HTTP {health_status}). Check that the API is running.")
    print("Backend connection: OK")

    username = args.username or input("Username: ").strip()
    password = sys.stdin.readline().rstrip("\r\n") if args.password_stdin else getpass.getpass("Password: ")
    if not password:
        sys.exit("Password was empty; agent was not started.")

    status, data = ApiClient(args.server).request("POST", "/agent/login", {
        "username": username, "password": password, "consent": True, "device": platform.system()})
    if status != 200:
        sys.exit(f"Could not start: {(data or {}).get('detail', status)}")
    api = ApiClient(args.server, data["token"])
    publish_status("starting", session_id=data.get("session_id"), risk_level=None, mode="enrollment", windows=0, sent_keys=0, connection="online")
    print(f"Signed in as {data['username']} (agent session). Monitoring all applications. Press Ctrl+C to stop.\n")

    from pynput import keyboard          # imported here so the rest of the file can be tested without a display
    events = queue.Queue(maxsize=5000)

    def emit(cls, press, release):
        try:
            events.put_nowait((cls, press, release))
        except queue.Full:
            pass

    capture = KeyCapture(emit)
    controller = CaptureController(capture, events)

    def on_resume():
        controller.resume()

    core = AgentCore(api, make_lock_and_reauth(data["session_id"], not args.no_lock), on_resume)
    core.session_id = data.get("session_id")
    core.publish()
    listener = keyboard.Listener(on_press=controller.on_press, on_release=controller.on_release)
    commands = queue.Queue()
    if args.control_stdin:
        def read_commands():
            for line in sys.stdin:
                command = line.strip().upper()
                if command in {"PAUSE", "RESUME", "STOP"}:
                    commands.put(command)
        threading.Thread(target=read_commands, daemon=True).start()
    try:
        listener.start()
    except Exception as ex:
        publish_status("stopped", session_id=data.get("session_id"), connection="offline", error="keyboard_capture_unavailable")
        try:
            api.request("POST", "/auth/logout")
        except Exception:
            pass
        sys.exit(f"Could not start system-wide keyboard capture: {ex}. Check OS Input Monitoring/accessibility permissions.")
    try:
        while True:
            try:
                core.add_event(*events.get(timeout=0.25))
            except queue.Empty:
                pass
            while not commands.empty():
                command = commands.get_nowait()
                if command == "PAUSE" and controller.enabled:
                    controller.pause()
                    core.buffer.clear()
                    core.paused = True
                    core.publish()
                    core.new_segment = True
                    core.last_event = None
                    print("Monitoring paused. No keyboard events are being collected.")
                elif command == "RESUME" and not controller.enabled:
                    controller.resume()
                    core.paused = False
                    core.publish()
                    core.new_segment = True
                    core.last_event = None
                    print("Monitoring resumed. A fresh typing segment has started.")
                elif command == "STOP":
                    raise KeyboardInterrupt
            core.tick()
    except KeyboardInterrupt:
        print("\nStopping...")
    except SessionEnded as ex:
        print(f"\n{ex}")
    finally:
        listener.stop()
        try:
            core.flush()
            api.request("POST", "/auth/logout")
        except Exception:
            pass
        publish_status("stopped", session_id=data.get("session_id"), connection="offline")
        print("Agent stopped. Nothing is running in the background.")


if __name__ == "__main__":
    main()

# write test
