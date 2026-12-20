/*
 * Continuous Authentication - frontend (self-contained, one file)
 *  - Landing page (public home) -> Auth screen (login / register); role decides the app: user workspace or admin dashboard
 *  - User workspace: typing collector, enrollment + training, live risk gauge, timeline, alerts, re-auth modal
 *  - Admin dashboard: KPIs, live sessions (auto-refresh), session drill-down, lock / end session, alerts feed, users
 *  - useKeystrokeCapture records ONLY key_code + press/release time; typed text is never read
 */
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import Landing from "./Landing.jsx";

const API = (import.meta.env.VITE_API_URL || "https://keystroke-dynamics-authentication-wfuu.onrender.com").replace(/\/+$/, "");
const WINDOW_SIZE = 30;
const STEP = 15;
const PAUSE_MS = 2000;
const POLL_MS = 8000;
const FEATURE_GROUPS = [
  ["Basic", [["dwell_time", "Median dwell (ms)"], ["dwell_std", "Dwell spread (ms)"], ["flight_time", "Median flight (ms)"], ["flight_std", "Flight spread (ms)"], ["typing_speed", "Typing speed (keys/min)"], ["backspace_ratio", "Backspace share"]]],
  ["Digraph timing (2 keys)", [["dg_iqr", "Digraph spread (ms)"], ["dg_same_hand", "Same-hand digraph (ms)"], ["dg_alt_hand", "Alternate-hand digraph (ms)"]]],
  ["Trigraph timing (3 keys)", [["tg_median", "Trigraph median (ms)"], ["tg_iqr", "Trigraph spread (ms)"], ["tg_asym", "Rhythm balance (0.5 = even)"]]],
  ["Key-specific dwell", [["dwell_space", "Space key hold (ms)"], ["dwell_left", "Left-hand letters hold (ms)"], ["dwell_right", "Right-hand letters hold (ms)"]]],
  ["Typing bursts", [["burst_len", "Keys per burst"], ["pause_ratio", "Pause share"], ["pause_dur", "Median pause (ms)"]]],
  ["Error correction", [["bs_run_len", "Backspace run length"], ["bs_delay_before", "Delay before correcting (ms)"], ["bs_delay_after", "Delay after correcting (ms)"]]],
];
const IDLE_SECONDS = 90; /* no typing for this long: the risk shown is the last known one, not live */

/* Fixed typing passage retained for consistent participant data collection. */
const PARAGRAPH =
  "The quiet harbour woke slowly as the first fishing boats slipped out past the lighthouse. Gulls circled above the market stalls, where vendors stacked crates of ice and silver fish while the smell of salt and diesel drifted over the water. By noon the sun was high, the streets were busy, and children raced along the pier, laughing as the waves crashed against the old stone wall. In the evening, the lamps flickered on one by one, and the whole town settled into a calm and peaceful night by the sea.";
/* Each participant must contribute 250 valid enrollment feature windows. */
const TARGET_WINDOWS = 250;

const LEVELS = {
  collecting: { name: "Collecting", note: "Needs 3 scored windows before judging" },
  low: { name: "Low risk", note: "Session continues normally" },
  medium: { name: "Medium risk", note: "Monitoring increased; 3 consecutive medium-risk windows require re-authentication" },
  high: { name: "High risk", note: "Re-authentication required" },
};
const ACTION_TEXT = {
  reauthenticate: "Locked: re-authentication required",
  increase_monitoring: "Monitoring increased",
  reauthenticated: "User re-authenticated",
  forced_reauth: "Re-auth forced (test)",
  admin_forced_reauth: "Admin forced re-authentication",
  admin_ended_session: "Admin ended the session",
  password_changed: "Password changed",
  agent_started: "System-wide agent started",
  continue: "Continue",
};

/* ------------------------------------------------------------------ helpers */
async function api(path, { method = "GET", body, token } = {}) {
  const res = await fetch(API + path, {
    cache: "no-store",
    method,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    /* empty body */
  }
  if (!res.ok) {
    const err = new Error(typeof data?.detail === "string" ? data.detail : "Please check your input");
    err.status = res.status;
    throw err;
  }
  return data;
}
const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString() : "-");
const avg = (a) => (a.length ? a.reduce((s, x) => s + x, 0) / a.length : 0);
const netError = (m) => (m === "Failed to fetch" ? `Cannot reach the backend at ${API}. Check that the Render service is live and that VITE_API_URL points to this backend.` : m);

/* ------------------------------------------------- keystroke capture hook */
/* Records key_code (e.code), press_time, release_time (ms, performance.now()). Held-key repeats ignored.
   Events arrive on keyup (release order); the Feature Module sorts by press_time. Chunks of STEP events are
   emitted; a pause > PAUSE_MS flushes the partial chunk and starts a new segment. */
function useKeystrokeCapture({ onChunk, onEvent }) {
  const pressed = useRef(new Map());
  const buffer = useRef([]);
  const newSegment = useRef(true);
  const timer = useRef(null);
  const cb = useRef({ onChunk, onEvent });
  cb.current = { onChunk, onEvent };

  const flush = useCallback(() => {
    if (buffer.current.length === 0) return;
    const events = buffer.current;
    buffer.current = [];
    cb.current.onChunk({ new_segment: newSegment.current, events });
    newSegment.current = false;
  }, []);

  const captureCode = (e) => e.key === "Backspace" ? "Backspace" : (e.code || e.key || "Unidentified");

  const onKeyDown = useCallback((e) => {
    if (e.repeat || e.isComposing) return;
    clearTimeout(timer.current);
    const code = captureCode(e);
    if (!pressed.current.has(code)) pressed.current.set(code, performance.now());
  }, []);

  const onKeyUp = useCallback(
    (e) => {
      const code = captureCode(e);
      const p = pressed.current.get(code);
      if (p === undefined) return;
      pressed.current.delete(code);
      const ev = {
        key_code: code,
        press_time: Math.round(p * 100) / 100,
        release_time: Math.round(performance.now() * 100) / 100,
      };
      buffer.current.push(ev);
      cb.current.onEvent(ev);
      if (buffer.current.length >= STEP) flush();
      clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        flush();
        newSegment.current = true;
      }, PAUSE_MS);
    },
    [flush]
  );

  const onBlur = useCallback(() => pressed.current.clear(), []);
  useEffect(() => () => clearTimeout(timer.current), []);
  return { onKeyDown, onKeyUp, onBlur, flush };
}

/* ------------------------------------------------------------ small UI bits */
function Badge({ kind = "idle", children }) {
  return <span className={`badge b-${kind}`}>{children}</span>;
}

function Gauge({ ratio }) {
  return (
    <div className="gauge" role="img" aria-label={`Anomaly ratio ${ratio}`}>
      <div className="zones">
        <i className="z-low" style={{ width: "30%" }} />
        <i className="z-medium" style={{ width: "30%" }} />
        <i className="z-high" style={{ width: "40%" }} />
      </div>
      <div className="marker" style={{ left: `${Math.min(100, Math.max(0, ratio * 100))}%` }} />
      <div className="ticks">
        <span>0</span>
        <span style={{ left: "30%" }}>0.3</span>
        <span style={{ left: "60%" }}>0.6</span>
        <span style={{ left: "100%" }}>1</span>
      </div>
    </div>
  );
}

function Timeline({ items, empty = "No scored windows yet" }) {
  if (!items.length) return <div className="tl-empty">{empty}</div>;
  return (
    <div className="timeline" title="Anomaly ratio per scored window">
      {items.map((t) => (
        <div
          key={t.window_number}
          className={`tbar bg-${t.risk_level}`}
          style={{ height: `${Math.max(8, t.anomaly_ratio * 100)}%` }}
          title={`window ${t.window_number}: ${t.risk_level} (${t.anomaly_ratio})`}
        />
      ))}
    </div>
  );
}

function AlertList({ alerts, withUser }) {
  if (!alerts.length) return <p className="muted small">No alerts yet.</p>;
  return (
    <ul className="alerts">
      {alerts.map((a, i) => (
        <li key={a.alert_id ?? i}>
          <span className={`dot bg-${a.risk_level}`} />
          <span className="grow">
            {withUser && (
              <strong>
                {a.username} #{a.session_no}{" "}
              </strong>
            )}
            {ACTION_TEXT[a.action_taken] || a.action_taken}
          </span>
          <span className="muted small">{clock(a.timestamp)}</span>
        </li>
      ))}
    </ul>
  );
}

function Table({ head, rows, empty = "Nothing here yet" }) {
  return (
    <div className="tablewrap">
      <table>
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 ? (
            <tr>
              <td colSpan={head.length} className="muted">
                {empty}
              </td>
            </tr>
          ) : (
            rows.map((r, i) => (
              <tr key={i}>
                {r.map((c, j) => (
                  <td key={j}>{c}</td>
                ))}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}

function DesktopAgentPill() {
  const [status, setStatus] = useState(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!window.kdDesktop?.getAgentStatus) return;
    let live = true;
    const load = async () => {
      try { const next = await window.kdDesktop.getAgentStatus(); if (live) setStatus(next); }
      catch { if (live) setStatus({ state: "unknown", connection: "unknown" }); }
    };
    load();
    const timer = setInterval(load, 3000);
    return () => { live = false; clearInterval(timer); };
  }, []);
  if (!window.kdDesktop?.getAgentStatus) return null;
  const state = status?.state || "checking";
  const label = ({ not_started: "Agent not started", starting: "Agent starting", running: "Agent running", paused: "Agent paused", offline: "Agent offline", stale: "Agent status stale", reauth_required: "Re-authentication required", stopped: "Agent stopped", checking: "Checking agent", unknown: "Agent unavailable" })[state] || `Agent: ${state}`;
  return (
    <div className={`desktop-agent-pill da-${state}`} title={`Desktop agent · ${label} · Backend: ${status?.connection || "unknown"}`}>
      <span className="desktop-agent-dot" />
      <span>{label}</span>
      <button type="button" className="desktop-agent-open" disabled={busy} onClick={async () => {
        setBusy(true);
        try { await window.kdDesktop.openAgentStatus(); } finally { setBusy(false); }
      }}>Controls</button>
    </div>
  );
}

function TopBar({ role, user, right }) {
  return (
    <header className="topbar">
      <div className="brand">
        <img className="brand-logo" src="/favicon.svg" alt="KeyGuard" />
        <div>
          <strong>Continuous Authentication</strong>
          <div className="brand-sub">{role === "admin" ? "Administrator console" : "Keystroke dynamics session guard"}</div>
        </div>
      </div>
      <div className="row topbar-actions">
        <DesktopAgentPill />
        {right}
        <span className="who">
          <span className="avatar" aria-hidden="true">{String(user).trim().charAt(0).toUpperCase()}</span>
          <span className="who-name">{user}</span>
        </span>
      </div>
    </header>
  );
}

/* ------------------------------------------------------------- auth screen */
/* ---------------------------------------------------- password policy (checked live; the server enforces it) */
const DEFAULT_POLICY = {
  min: 10,
  max: 64,
  rules: [
    { id: "length", text: "10 to 64 characters" },
    { id: "upper", text: "An uppercase letter (A-Z)" },
    { id: "lower", text: "A lowercase letter (a-z)" },
    { id: "digit", text: "A number (0-9)" },
    { id: "special", text: "A special character, for example ! @ # $ %" },
    { id: "nospace", text: "No spaces" },
    { id: "username", text: "Does not contain your username" },
    { id: "common", text: "Not a common or easily guessed word" },
    { id: "pattern", text: "No 3 identical characters in a row, and no runs like 1234 or abcd" },
  ],
  common_parts: [],
};

function usePolicy() {
  // Render the known policy immediately so the registration form is usable
  // without waiting for an extra network round-trip. The backend policy remains
  // authoritative and replaces this fallback as soon as it responds.
  const [policy, setPolicy] = useState(DEFAULT_POLICY);
  useEffect(() => {
    let active = true;
    api("/auth/password-policy")
      .then((remotePolicy) => { if (active) setPolicy(remotePolicy); })
      .catch(() => { /* Keep the local policy; the API validates on submit. */ });
    return () => { active = false; };
  }, []);
  return policy;
}

function hasRun(pw) {
  for (let i = 0; i + 3 < pw.length; i++) {
    const chunk = pw.slice(i, i + 4);
    if (!/^[A-Za-z0-9]{4}$/.test(chunk)) continue;
    const d = [1, 2, 3].map((k) => chunk.charCodeAt(k) - chunk.charCodeAt(k - 1));
    if (d.every((x) => x === 1) || d.every((x) => x === -1)) return true;
  }
  return false;
}

function checkPassword(policy, pw, username) {
  const letters = pw.toLowerCase().replace(/[^a-z]/g, "");
  return {
    length: pw.length >= policy.min && pw.length <= policy.max,
    upper: /[A-Z]/.test(pw),
    lower: /[a-z]/.test(pw),
    digit: /\d/.test(pw),
    special: /[^A-Za-z0-9\s]/.test(pw),
    nospace: pw.length > 0 && !/\s/.test(pw),
    username: !(username && username.length >= 3 && pw.toLowerCase().includes(username.toLowerCase())),
    common: !policy.common_parts.some((p) => letters.includes(p)),
    pattern: !(/(.)\1\1/.test(pw) || hasRun(pw)),
  };
}

function PasswordChecklist({ policy, password, username }) {
  if (!policy) return null;
  const checks = checkPassword(policy, password, username);
  const met = policy.rules.filter((r) => checks[r.id]).length;
  const all = met === policy.rules.length;
  const level = !password ? "none" : all && password.length >= 14 ? "strong" : all ? "good" : met >= 6 ? "fair" : "weak";
  const label = { none: "-", weak: "Weak", fair: "Fair", good: "Good", strong: "Strong" }[level];
  return (
    <div className="pwcheck">
      <div className="strength">
        <div className={`strength-fill s-${level}`} style={{ width: `${password ? (met / policy.rules.length) * 100 : 0}%` }} />
      </div>
      <p className="small muted" style={{ margin: "4px 0 6px" }}>
        Password strength: <strong>{label}</strong>
      </p>
      <ul>
        {policy.rules.map((r) => (
          <li key={r.id} className={!password ? "pending" : checks[r.id] ? "met" : "unmet"}>
            <span>{!password ? "○" : checks[r.id] ? "✓" : "✗"}</span> {r.text}
          </li>
        ))}
      </ul>
    </div>
  );
}

function AuthScreen({ onAuthed, mode, setMode, onHome }) {
  const policy = usePolicy();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [show, setShow] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");
  const [busy, setBusy] = useState(false);
  const [serverStatus, setServerStatus] = useState("connecting");
  const [caps, setCaps] = useState(false);
  const checkCaps = (e) => setCaps(!!(e.getModifierState && e.getModifierState("CapsLock")));
  useEffect(() => {
    let active = true;
    fetch(`${API}/health`, { cache: "no-store" })
      .then((r) => { if (!r.ok) throw new Error("Backend unavailable"); if (active) setServerStatus("ready"); })
      .catch(() => { if (active) setServerStatus("offline"); });
    return () => { active = false; };
  }, []);
  const registering = mode === "register";
  const checks = policy ? checkPassword(policy, password, username) : {};
  const policyOk = !!policy && policy.rules.every((r) => checks[r.id]);
  const canSubmit = !registering || (policyOk && password === confirm && /^[A-Za-z0-9._-]{3,32}$/.test(username));

  async function submit(e) {
    e.preventDefault();
    setErr("");
    setInfo("");
    setBusy(true);
    try {
      if (registering) {
        await api("/auth/register", { method: "POST", body: { username, password } });
        setInfo("Account created. Sign in to continue.");
        setMode("login");
        setPassword("");
        setConfirm("");
      } else {
        const r = await api("/auth/login", { method: "POST", body: { username, password } });
        onAuthed({
          token: r.token,
          sessionId: r.session_id,
          sessionNo: r.session_no,
          username: r.username,
          role: r.role,
          mustChange: r.must_change_password,
        });
      }
    } catch (ex) {
      setErr(netError(ex.message));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="split">
      <section className="hero">
        <button type="button" className="hero-home" onClick={onHome} aria-label="Back to home page">
          <img className="brand-logo brand-logo-large" src="/logo-light.svg" alt="KeyGuard continuous authentication" />
        </button>
        <h1>Your session stays yours.</h1>
        <p>Passwords check you once. This system keeps checking how you type, and reacts when someone else takes over.</p>
        <div className="hero-wave" aria-hidden="true">
          {[22, 38, 30, 52, 26, 44, 34, 58, 28, 46, 36, 50, 24, 42, 32, 54, 30, 40, 48, 26, 44, 34].map((h, i) => (
            <i key={i} style={{ height: h }} />
          ))}
        </div>
        <ul className="points">
          <li>Learns your typing rhythm from timings only</li>
          <li>Never stores what you type</li>
          <li>Responds in steps: continue, watch closely, re-authenticate</li>
        </ul>
      </section>
      <section className="formside">
        <div className="formside-in">
        <button type="button" className="auth-back" onClick={onHome}>&larr; Back to home</button>
        <form className="card auth" onSubmit={submit}>
          <div className="auth-tabs" role="tablist" aria-label="Account">
            <button type="button" role="tab" aria-selected={!registering} onClick={() => { setMode("login"); setErr(""); setInfo(""); setConfirm(""); }}>Sign in</button>
            <button type="button" role="tab" aria-selected={registering} onClick={() => { setMode("register"); setErr(""); setInfo(""); setConfirm(""); }}>Create account</button>
          </div>
          <div className="auth-heading">
            <h2>{registering ? "Create your account" : "Welcome back"}</h2>
            <p className="muted">{registering ? "Set up your account to build a private typing profile." : "Sign in to continue to your secure workspace."}</p>
          </div>
          <p className={`server-status ${serverStatus}`}><i />{serverStatus === "ready" ? "Secure server connected" : serverStatus === "offline" ? "Server is waking up or unavailable" : "Connecting securely…"}</p>
          <label>
            Username
            <input value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
          </label>
          {registering && <p className="hint">3 to 32 characters: letters, numbers, dot, dash or underscore.</p>}
          <label>
            Password
            <input
              type={show ? "text" : "password"}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={registering ? "new-password" : "current-password"}
              onKeyDown={checkCaps}
              onKeyUp={checkCaps}
              onBlur={() => setCaps(false)}
              required
            />
          </label>
          {caps && <p className="caps-warn" role="status">Caps Lock is on.</p>}
          {registering && (
            <>
              <label>
                Confirm password
                <input
                  type={show ? "text" : "password"}
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  autoComplete="new-password"
                  required
                />
              </label>
              {confirm && password !== confirm && <p className="error">The two passwords do not match.</p>}
              <PasswordChecklist policy={policy} password={password} username={username} />
            </>
          )}
          <label className="inline">
            <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} /> Show password
          </label>
          {err && <p className="error">{err}</p>}
          {info && <p className="ok">{info}</p>}
          <button className="primary" disabled={busy || !canSubmit}>
            {busy ? (registering ? "Creating account…" : "Signing in…") : registering ? "Create account" : "Sign in"}
          </button>
        </form>
        </div>
      </section>
    </div>
  );
}

/* ------------------------------------------------------------ re-auth modal */
function ReauthModal({ auth, onDone, onLogout }) {
  const [password, setPassword] = useState("");
  const [err, setErr] = useState("");

  async function submit(e) {
    e.preventDefault();
    setErr("");
    try {
      await api(`/sessions/${auth.sessionId}/reauth`, { method: "POST", body: { password }, token: auth.token });
      onDone();
    } catch (ex) {
      setErr(ex.message);
    }
  }

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-labelledby="reauth-h">
      <form className="card modal" onSubmit={submit}>
        <div className="lock-ic" aria-hidden="true">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="4" y="11" width="16" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>
        </div>
        <h2 id="reauth-h">Verify it's you</h2>
        <p className="muted">Your typing looks different from usual, so this session is paused. Enter your password to continue.</p>
        <input type="password" autoFocus value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password" />
        {err && <p className="error">{err}</p>}
        <div className="row">
          <button className="primary">Continue session</button>
          <button type="button" className="ghost" onClick={onLogout}>
            Sign out
          </button>
        </div>
      </form>
    </div>
  );
}

/* ------------------------------------------------------------------ profile page (users and admin) */
const fmt = (iso) => (iso ? new Date(iso).toLocaleString() : "-");

function ProfilePage({ auth, onBack, onAuthUpdate, onLogout }) {
  const policy = usePolicy();
  const [info, setInfo] = useState(null);
  const [enroll, setEnroll] = useState(null);
  const [cur, setCur] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [show, setShow] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [deletePassword, setDeletePassword] = useState("");
  const [deleteUsername, setDeleteUsername] = useState("");
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteErr, setDeleteErr] = useState("");
  const [editingProfile, setEditingProfile] = useState(false);
  const [editUsername, setEditUsername] = useState(auth.username || "");
  const [editDisplayName, setEditDisplayName] = useState("");
  const [profilePassword, setProfilePassword] = useState("");
  const [profileBusy, setProfileBusy] = useState(false);
  const [profileMsg, setProfileMsg] = useState("");
  const [profileErr, setProfileErr] = useState("");

  useEffect(() => {
    api("/auth/profile", { token: auth.token }).then((data) => { setInfo(data); setEditUsername(data.username || auth.username || ""); setEditDisplayName(data.display_name || ""); }).catch((ex) => ex.status === 401 && onLogout());
    if (auth.role !== "admin") api("/profile", { token: auth.token }).then(setEnroll).catch(() => {});
  }, [auth.token, auth.role, onLogout]);

  async function saveProfile(e) {
    e.preventDefault();
    setProfileErr(""); setProfileMsg(""); setProfileBusy(true);
    try {
      const updated = await api("/auth/profile", { method: "PUT", token: auth.token, body: {
        username: editUsername.trim(), display_name: editDisplayName.trim(), current_password: profilePassword,
      }});
      const nextAuth = { ...auth, username: updated.username, displayName: updated.display_name };
      onAuthUpdate(nextAuth);
      setInfo((old) => ({ ...old, username: updated.username, display_name: updated.display_name }));
      setEditingProfile(false); setProfilePassword(""); setProfileMsg("Your profile details have been updated.");
    } catch (ex) { if (ex.status === 401) onLogout(); else setProfileErr(netError(ex.message)); }
    finally { setProfileBusy(false); }
  }

  const checks = policy ? checkPassword(policy, pw, auth.username) : {};
  const policyOk = !!policy && policy.rules.every((r) => checks[r.id]);
  const canSubmit = cur.length > 0 && policyOk && pw === pw2 && pw !== cur;

  async function submit(e) {
    e.preventDefault();
    setErr("");
    setMsg("");
    setBusy(true);
    try {
      await api("/auth/change-password", { method: "POST", body: { current_password: cur, new_password: pw }, token: auth.token });
      setMsg("Password changed. Use it the next time you sign in.");
      setCur("");
      setPw("");
      setPw2("");
      onAuthUpdate({ ...auth, mustChange: false });
      api("/auth/profile", { token: auth.token }).then(setInfo).catch(() => {});
    } catch (ex) {
      if (ex.status === 401 && ex.message !== "Current password is incorrect") onLogout();
      else setErr(netError(ex.message));
    } finally {
      setBusy(false);
    }
  }

  async function permanentlyDeleteAccount(e) {
    e.preventDefault();
    setDeleteErr("");
    setDeleteBusy(true);
    try {
      await api("/auth/delete-account", {
        method: "POST",
        body: { current_password: deletePassword, confirm_username: deleteUsername },
        token: auth.token,
      });
      onLogout();
    } catch (ex) {
      if (ex.status === 401 && ex.message !== "Current password is incorrect") onLogout();
      else setDeleteErr(netError(ex.message));
    } finally {
      setDeleteBusy(false);
    }
  }

  const rows = info
    ? [
        ["Username", info.username],
        ["Display name", info.display_name || "Not set"],
        ["Role", info.role === "admin" ? "Administrator" : "User"],
        ["Member since", fmt(info.member_since)],
        ["Previous sign-in", fmt(info.previous_sign_in)],
        ["Total sessions", info.sessions],
        ["Password last changed", info.password_changed_at ? fmt(info.password_changed_at) : "Never (still the initial password)"],
      ]
    : [];

  return (
    <>
      <TopBar
        role={auth.role}
        user={auth.username}
        right={
          <button className="ghost light" onClick={onBack}>
            Back to {auth.role === "admin" ? "dashboard" : "workspace"}
          </button>
        }
      />
      <main className="page">
        {(auth.mustChange || info?.must_change_password) && (
          <div className="warn-banner">
            <strong>You are still using the default administrator password.</strong> Change it below before anyone else uses this system.
          </div>
        )}
        <div className="profile-head">
          <span className="avatar big" aria-hidden="true">{auth.username.charAt(0).toUpperCase()}</span>
          <div>
            <h2>My profile</h2>
            <p className="muted">{info?.display_name ? `${info.display_name} · ` : ""}{auth.username} · {auth.role === "admin" ? "Administrator" : "User"}</p>
          </div>
        </div>
        <div className="cols">
          <div className="stack">
            <section className="card">
              <div className="between" style={{ alignItems: "center", gap: 12 }}>
                <h3>Account details</h3>
                {!editingProfile && <button type="button" className="ghost" onClick={() => { setEditUsername(info?.username || auth.username); setEditDisplayName(info?.display_name || ""); setProfileErr(""); setProfileMsg(""); setEditingProfile(true); }}>Edit profile</button>}
              </div>
              {!editingProfile ? <div className="kv">
                {rows.map(([k, v]) => <div key={k}><span className="muted">{k}</span><strong>{v}</strong></div>)}
              </div> : <form className="auth" onSubmit={saveProfile} style={{ maxWidth: "none" }}>
                <label>Username<input value={editUsername} onChange={(e) => setEditUsername(e.target.value)} minLength={3} maxLength={32} pattern="[A-Za-z0-9_.-]{3,32}" autoComplete="username" required /></label>
                <p className="muted small" style={{ marginTop: -8 }}>3–32 characters: letters, numbers, dots, underscores or hyphens. Must be unique.</p>
                <label>Display name<input value={editDisplayName} onChange={(e) => setEditDisplayName(e.target.value)} maxLength={60} placeholder="How your name appears in the dashboard" /></label>
                <label>Current password<input type="password" value={profilePassword} onChange={(e) => setProfilePassword(e.target.value)} autoComplete="current-password" required /></label>
                {profileErr && <p className="error">{profileErr}</p>}
                <div className="delete-actions"><button type="button" className="ghost" disabled={profileBusy} onClick={() => { setEditingProfile(false); setProfilePassword(""); }}>Cancel</button><button className="primary" disabled={profileBusy || !profilePassword || !/^[A-Za-z0-9_.-]{3,32}$/.test(editUsername.trim())}>{profileBusy ? "Saving…" : "Save changes"}</button></div>
              </form>}
              {profileMsg && <p className="ok">{profileMsg}</p>}
            </section>
            {auth.role !== "admin" && enroll && (
              <section className="card">
                <h3>Behavioral profile</h3>
                {enroll.enrolled ? (
                  <>
                    <p className="ok" style={{ margin: 0 }}>
                      Trained on {enroll.trained_on} windows using {enroll.model_features ?? 6} features.
                    </p>
                    <div className="profile-drift-status" style={{ marginTop: 14, padding: 12, borderRadius: 10, background: "var(--surface-2, rgba(127,127,127,.08))" }}>
                      <div className="between" style={{ gap: 12 }}>
                        <strong>Behavioural adaptation</strong>
                        <Badge kind={enroll.adaptation?.status === "adjusted" ? "low" : "info"}>
                          {enroll.adaptation?.status === "adjusted" ? "Baseline adjusted" : enroll.adaptation?.status === "collecting" ? "Collecting safe samples" : "Stable"}
                        </Badge>
                      </div>
                      <p className="muted small" style={{ margin: "8px 0 4px" }}>
                        {enroll.adaptation?.pending_windows ?? 0} of {enroll.adaptation?.batch_size ?? 50} safe windows collected for the next update.
                      </p>
                      <div className="bar">
                        <div className="bar-fill" style={{ width: `${Math.min(100, Math.round(((enroll.adaptation?.pending_windows ?? 0) / (enroll.adaptation?.batch_size ?? 50)) * 100))}%` }} />
                      </div>
                      <p className="muted small" style={{ margin: "8px 0 0" }}>
                        {enroll.adaptation?.batches_applied ?? 0} baseline updates applied. Only windows accepted as normal by both models while session risk is low are considered. The anomaly models themselves are not retrained.
                      </p>
                    </div>
                  </>
                ) : (
                  <>
                    <p className="muted" style={{ margin: 0 }}>
                      Not trained yet. {enroll.enrollment_windows} of {enroll.min_windows} windows collected.
                    </p>
                    <div className="bar">
                      <div className="bar-fill" style={{ width: `${Math.min(100, Math.round((enroll.enrollment_windows / enroll.min_windows) * 100))}%` }} />
                    </div>
                  </>
                )}
              </section>
            )}
          </div>
          <section className="card">
            <h3>Change password</h3>
            <form className="auth" onSubmit={submit} style={{ maxWidth: "none" }}>
              <label>
                Current password
                <input type={show ? "text" : "password"} value={cur} onChange={(e) => setCur(e.target.value)} autoComplete="current-password" required />
              </label>
              <label>
                New password
                <input type={show ? "text" : "password"} value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="new-password" required />
              </label>
              <label>
                Confirm new password
                <input type={show ? "text" : "password"} value={pw2} onChange={(e) => setPw2(e.target.value)} autoComplete="new-password" required />
              </label>
              {pw2 && pw !== pw2 && <p className="error">The two passwords do not match.</p>}
              {pw && cur && pw === cur && <p className="error">The new password must be different from the current one.</p>}
              <PasswordChecklist policy={policy} password={pw} username={auth.username} />
              <label className="inline">
                <input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} /> Show passwords
              </label>
              {err && <p className="error">{err}</p>}
              {msg && <p className="ok">{msg}</p>}
              <button className="primary" disabled={busy || !canSubmit}>
                {busy ? "Saving..." : "Change password"}
              </button>
            </form>
          </section>
        </div>
        {auth.role !== "admin" && (
          <section className="card danger-zone">
            <div className="danger-zone-copy">
              <h3>Delete account permanently</h3>
              <p>This permanently removes your account, typing history, sessions, alerts, enrollment data, and trained behavioral profile. This action cannot be undone.</p>
            </div>
            {!deleteOpen ? (
              <button type="button" className="danger-action" onClick={() => { setDeleteOpen(true); setDeleteErr(""); }}>Delete my account</button>
            ) : (
              <form className="delete-account-form" onSubmit={permanentlyDeleteAccount}>
                <p className="delete-warning"><strong>Final confirmation required.</strong> Enter your current password and type your username exactly as shown: <strong>{auth.username}</strong>.</p>
                <label>Current password
                  <input type="password" value={deletePassword} onChange={(e) => setDeletePassword(e.target.value)} autoComplete="current-password" required />
                </label>
                <label>Confirm username
                  <input value={deleteUsername} onChange={(e) => setDeleteUsername(e.target.value)} autoComplete="off" required />
                </label>
                {deleteErr && <p className="error">{deleteErr}</p>}
                <div className="delete-actions">
                  <button type="button" className="ghost" disabled={deleteBusy} onClick={() => { setDeleteOpen(false); setDeletePassword(""); setDeleteUsername(""); setDeleteErr(""); }}>Cancel</button>
                  <button type="submit" className="danger-action" disabled={deleteBusy || !deletePassword || deleteUsername !== auth.username}>
                    {deleteBusy ? "Deleting account…" : "Permanently delete account"}
                  </button>
                </div>
              </form>
            )}
          </section>
        )}
      </main>
    </>
  );
}

function Tile({ label, value }) {
  return (
    <div className="tile">
      <div className="tile-v">{value}</div>
      <div className="tile-l">{label}</div>
    </div>
  );
}

/* ----------------------------------------------------------- user workspace */
function Workspace({ auth, onLogout, onProfile }) {
  const [live, setLive] = useState([]);
  const [captured, setCaptured] = useState(0);
  const [stats, setStats] = useState({ event_count: 0, segments: 0, windows_formed: 0 });
  const [dbRows, setDbRows] = useState([]);
  const [profile, setProfile] = useState({ enrolled: false, enrollment_windows: 0, min_windows: TARGET_WINDOWS });
  const [riskInfo, setRiskInfo] = useState({ mode: "enrollment", current: null, timeline: [], alerts: [] });
  const [training, setTraining] = useState(false);
  const [locked, setLocked] = useState(false);
  const [agent, setAgent] = useState({ running: false });
  const agentRef = useRef(false);
  agentRef.current = agent.running;
  const [err, setErr] = useState("");
  const lastRelease = useRef(null);

  const refresh = useCallback(async () => {
    try {
      const [s, r, p, k, ag] = await Promise.all([
        api("/sessions/current/stats", { token: auth.token }),
        api("/keystrokes/recent?limit=10", { token: auth.token }),
        api("/profile", { token: auth.token }),
        api("/sessions/current/risk?limit=40", { token: auth.token }),
        api("/agent/status", { token: auth.token }),
      ]);
      setAgent(ag);
      setStats(s);
      setDbRows(r);
      setProfile(p);
      setRiskInfo(k);
      setLocked(s.status === "reauth_required");
    } catch (ex) {
      if (ex.status === 401) onLogout();
    }
  }, [auth.token, onLogout]);

  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 4000); /* also picks up an admin forcing re-auth */
    return () => clearInterval(id);
  }, [refresh]);

  const onChunk = useCallback(
    async (chunk) => {
      if (agentRef.current) return; /* the system-wide agent already records this typing */
      try {
        const r = await api("/keystrokes", { method: "POST", body: chunk, token: auth.token });
        setErr("");
        if (r.session_status === "reauth_required") setLocked(true);
        refresh();
      } catch (ex) {
        if (ex.status === 423) setLocked(true);
        else if (ex.status === 401) onLogout();
        else setErr(netError(ex.message));
      }
    },
    [auth.token, refresh, onLogout]
  );

  const onEvent = useCallback((ev) => {
    const flight = lastRelease.current === null ? null : Math.round((ev.press_time - lastRelease.current) * 10) / 10;
    lastRelease.current = ev.release_time;
    const row = { ...ev, dwell: Math.round((ev.release_time - ev.press_time) * 10) / 10, flight };
    setLive((l) => [...l.slice(-(WINDOW_SIZE - 1)), row]);
    setCaptured((c) => c + 1);
  }, []);

  const { onKeyDown, onKeyUp, onBlur, flush } = useKeystrokeCapture({ onChunk, onEvent });

  const flights = live.map((r) => r.flight).filter((f) => f !== null);
  const span = live.length > 1 ? live[live.length - 1].release_time - live[0].press_time : 0;
  const speed = span > 0 && span < 60000 && live.length >= 5 ? Math.round((live.length / span) * 60000) : null;
  const monitoring = riskInfo.mode === "monitoring";
  const pct = Math.min(100, Math.round((profile.enrollment_windows / profile.min_windows) * 100));
  const ready = profile.enrollment_windows >= profile.min_windows;

  async function finish() {
    flush();
    try {
      await api("/auth/logout", { method: "POST", token: auth.token });
    } catch {
      /* already closed */
    }
    onLogout();
  }

  async function train() {
    flush();
    setTraining(true);
    setErr("");
    try {
      await api("/profile/train", { method: "POST", token: auth.token });
      await refresh();
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setTraining(false);
    }
  }


  return (
    <>
      <TopBar
        user={`${auth.username} · session #${auth.sessionNo ?? auth.sessionId}`}
        right={
          <>
            <Badge kind={locked ? "high" : "low"}>{locked ? "Re-auth required" : "Session active"}</Badge>
            <Badge kind="info">{monitoring ? "Monitoring" : "Enrollment"}</Badge>
            <button className="ghost light" onClick={onProfile}>
              Profile
            </button>
            <button className="ghost light" onClick={finish}>
              Finish and sign out
            </button>
          </>
        }
      />
      <main className="page">
        <ol className="stepper" aria-label="Setup progress">
          <li className={ready || monitoring ? "done" : "current"}>
            <span className="st-dot">{ready || monitoring ? "\u2713" : "1"}</span>
            <div>
              <strong>Collect typing samples</strong>
              <span className="st-sub">{Math.min(profile.enrollment_windows, profile.min_windows)} of {profile.min_windows} windows</span>
            </div>
          </li>
          <li className={monitoring ? "done" : ready ? "current" : "todo"}>
            <span className="st-dot">{monitoring ? "\u2713" : "2"}</span>
            <div>
              <strong>Train your profile</strong>
              <span className="st-sub">{monitoring ? "Trained" : ready ? "Ready: press Train my profile" : `Unlocks at ${profile.min_windows} windows`}</span>
            </div>
          </li>
          <li className={monitoring ? "done" : "todo"}>
            <span className="st-dot">{monitoring ? "\u2713" : "3"}</span>
            <div>
              <strong>Protected</strong>
              <span className="st-sub">{monitoring ? "Every window is scored" : "Starts after training"}</span>
            </div>
          </li>
        </ol>
        <div className="infostrip">
          <p className={agent.running ? "agent-on" : "agent-off"}>
            {agent.running
              ? "System-wide agent is running: typing in every application is monitored. Typing in the box below is not recorded twice."
              : "System-wide agent: not running. Start it from the agent folder to monitor typing in all applications (see agent/README.md)."}
          </p>
          <p className="consent">Only key timings (which key, when pressed, when released) are recorded. What you type is never stored.</p>
        </div>

        <div className="cols sticky-right">
          <div className="stack">
            <section className="card">
              <h3>Type this paragraph</h3>
              <p className="hint">Type the paragraph below at your natural pace. When you reach the end, start again from the beginning. Repeat until you have collected {TARGET_WINDOWS} valid enrollment windows (roughly eight repetitions, depending on pauses and captured keys). Your progress is saved across sessions, so you can take breaks and continue later.</p>
              <p className="prompt">{PARAGRAPH}</p>
              <p className="small muted">Use the same paragraph throughout collection. Type it yourself rather than pasting it; pasted text does not generate keystroke timing data. Do not deliberately speed up.</p>
              <div className="bar-wrap">
                <div className="bar">
                  <div className="bar-fill" style={{ width: `${pct}%` }} />
                </div>
                <span className="bar-mark" style={{ left: `${Math.min(100, Math.round(((profile.extended_from ?? 100) / profile.min_windows) * 100))}%` }}>
                  <em>advanced features</em>
                </span>
              </div>
              <p className="small muted" style={{ margin: "4px 0 0" }}>
                {Math.min(profile.enrollment_windows, TARGET_WINDOWS)} of {TARGET_WINDOWS} enrollment windows collected ({pct}%)
              </p>
              <textarea
                rows={7}
                placeholder="Start typing the paragraph here. Your typed text is not saved..."
                spellCheck={false}
                autoComplete="off"
                autoCorrect="off"
                disabled={locked}
                onKeyDown={onKeyDown}
                onKeyUp={onKeyUp}
                onBlur={onBlur}
              />
              {err && <p className="error">{err}</p>}
              <div className="tiles">
                <Tile label="Keys captured" value={captured} />
                <Tile label="Stored in DB" value={stats.event_count} />
                <Tile label={`Windows (${WINDOW_SIZE}/${STEP})`} value={stats.windows_formed} />
                <Tile label="Avg dwell" value={live.length ? `${avg(live.map((r) => r.dwell)).toFixed(0)} ms` : "-"} />
                <Tile label="Avg flight" value={flights.length ? `${avg(flights).toFixed(0)} ms` : "-"} />
                <Tile label="Speed" value={speed ? `${speed}/min` : "-"} />
              </div>
            </section>

            <details className="card">
              <summary>Under the hood: captured and stored data</summary>
              <div className="grid2" style={{ marginTop: 12 }}>
                <div>
                  <h4>Live capture (browser)</h4>
                  <Table
                    head={["Key", "Dwell ms", "Flight ms"]}
                    rows={live.slice(-8).reverse().map((r) => [r.key_code, r.dwell, r.flight ?? "-"])}
                    empty="No keys yet"
                  />
                </div>
                <div>
                  <h4>Stored in database</h4>
                  <Table
                    head={["Seg", "Seq", "Key", "Press", "Release"]}
                    rows={dbRows.map((r) => [r.segment, r.seq, r.key_code, r.press_time, r.release_time])}
                    empty="No rows yet"
                  />
                </div>
              </div>
            </details>
          </div>

          <div className="stack">
            <section className="card">
              <h3>Behavioral profile</h3>
              {monitoring ? (
                <p className="ok">Trained on {profile.trained_on} windows using {profile.model_features ?? 6} features. Isolation Forest and One-Class SVM score every new window.</p>
              ) : (
                <p className="muted">
                  Repeat the displayed paragraph at your natural pace until you have collected {profile.min_windows} valid enrollment windows. You can pause and continue in another session. The 15 advanced features are enabled once at least {profile.extended_from ?? 100} windows are available.
                </p>
              )}
              <div className="bar">
                <div className="bar-fill" style={{ width: `${monitoring ? 100 : pct}%` }} />
              </div>
              <div className="row" style={{ marginTop: 12 }}>
                <button className="primary" disabled={!ready || training} onClick={train}>
                  {training ? "Training..." : monitoring ? "Retrain profile" : "Train my profile"}
                </button>
              </div>
            </section>

          </div>
        </div>
      </main>

      {locked && (
        <ReauthModal
          auth={auth}
          onDone={() => {
            setLocked(false);
            refresh();
          }}
          onLogout={finish}
        />
      )}
    </>
  );
}

/* ---------------------------------------------------------- admin dashboard */
function Kpi({ label, value, tone = "" }) {
  return (
    <div className={`kpi ${tone}`}>
      <div className={`kpi-v${value == null ? " skel" : ""}`}>{value ?? "-"}</div>
      <div className="kpi-l">{label}</div>
    </div>
  );
}

function FeatureExplanations({ items = [] }) {
  if (!items.length) return null;
  const visible = items.filter((item) => item.severity !== "within_range").slice(0, 5);
  if (!visible.length) return null;
  return (
    <div className="feature-explanations" style={{ marginTop: 12 }}>
      <strong className="small">Why this typing pattern was flagged</strong>
      <div className="muted small" style={{ margin: "4px 0 8px" }}>
        Compared with this user's enrolled baseline. These are supporting signals, not proof of identity.
      </div>
      {visible.map((item) => (
        <div key={item.feature} className="feature-deviation" style={{ padding: "8px 10px", marginTop: 6, border: "1px solid var(--line, #334155)", borderRadius: 8 }}>
          <div className="between">
            <strong className="small">{item.label}</strong>
            <Badge kind={item.severity === "strong" ? "high" : item.severity === "notable" ? "medium" : "low"}>
              {item.severity}
            </Badge>
          </div>
          <p className="small" style={{ margin: "4px 0" }}>{item.explanation}</p>
          <p className="muted small" style={{ margin: 0 }}>
            Observed: {item.observed} · Baseline: {item.baseline_mean} · Usual range: {item.expected_low}–{item.expected_high} · {Math.abs(item.deviation_sigma)}σ {item.direction}
          </p>
        </div>
      ))}
    </div>
  );
}

function RiskMeter({ s, selected, onSelect }) {
  const cur = s.risk;
  const idle = s.idle_seconds > IDLE_SECONDS;
  return (
    <div className={`card meter${selected ? " picked" : ""}`} onClick={() => onSelect(s.session_id)}>
      <div className="between">
        <strong>
          {s.username} <span className="muted small">session #{s.session_no}</span>
          {s.kind === "agent" && <span className="tag">Agent</span>}
        </strong>
        {s.status === "reauth_required" ? <Badge kind="high">Locked</Badge> : idle ? <Badge>Idle</Badge> : <Badge kind="low">Active</Badge>}
      </div>
      {!s.enrolled ? (
        <p className="muted small">Profile not trained yet: learning mode, no risk scoring.</p>
      ) : !cur ? (
        <p className="muted small">No windows scored yet.</p>
      ) : (
        <>
          <div className={`riskbox r-${cur.level}${idle ? " stale" : ""}`}>
            <div className="risk-name">{LEVELS[cur.level].name}</div>
            <div>{LEVELS[cur.level].note}</div>
          </div>
          <p className="small muted" style={{ margin: "8px 0 4px" }}>
            Anomaly ratio {cur.ratio} over the last 5 windows. Latest window: {cur.label}.
          </p>
          {cur.level !== "collecting" && <Gauge ratio={cur.ratio} />}
          <FeatureExplanations items={cur.explanations} />
          <Timeline items={s.timeline} />
        </>
      )}
    </div>
  );
}

function SessionRiskCard({ detail, onClose }) {
  if (!detail)
    return (
      <section className="card">
        <h3>Session risk</h3>
        <p className="muted">Select a session in the table to see its risk.</p>
      </section>
    );
  const cur = detail.current;
  const ended = detail.status === "closed";
  const idle = !ended && detail.idle_seconds > IDLE_SECONDS;
  const stale = ended || idle;
  return (
    <section className="card">
      <div className="between">
        <h3>
          Session risk · {detail.username} #{detail.session_no}{detail.kind === "agent" ? " (agent)" : ""}
        </h3>
        <button className="mini" onClick={onClose}>
          Close
        </button>
      </div>
      {!detail.enrolled ? (
        <p className="muted">This user has no trained profile yet, so the session is not scored.</p>
      ) : !cur ? (
        <p className="muted">No windows scored yet.</p>
      ) : (
        <>
          {stale && (
            <p className="stale-note">
              {ended ? "Session ended." : `No typing for ${Math.max(1, Math.round(detail.idle_seconds / 60))} min.`} This is the
              last known risk, not a live reading.
            </p>
          )}
          <div className={`riskbox r-${cur.level}${stale ? " stale" : ""}`}>
            <div className="risk-name">{LEVELS[cur.level].name}</div>
            <div>{LEVELS[cur.level].note}</div>
          </div>
          <p className="small muted" style={{ margin: "10px 0 4px" }}>
            Anomaly ratio {cur.ratio} over the last 5 windows. Latest window: {cur.label}.
          </p>
          {cur.level !== "collecting" && <Gauge ratio={cur.ratio} />}
          <FeatureExplanations items={cur.explanations} />
        </>
      )}
      <Timeline items={detail.timeline} empty="No scored windows for this session yet" />
      {detail.alerts.length > 0 && (
        <div style={{ marginTop: 12 }}>
          <AlertList alerts={detail.alerts.slice(0, 5)} />
        </div>
      )}
    </section>
  );
}

function AdminApp({ auth, onLogout, onProfile }) {
  const [overview, setOverview] = useState(null);
  const [users, setUsers] = useState([]);
  const [sessions, setSessions] = useState([]);
  const [deviceData, setDeviceData] = useState({ devices: [], summary: { total: 0, online: 0, disconnected: 0, ended: 0 }, note: "" });
  const [selectedUserId, setSelectedUserId] = useState(null);
  const [userDetail, setUserDetail] = useState(null);
  const [selectedSessionId, setSelectedSessionId] = useState(null);
  const [sessionDetail, setSessionDetail] = useState(null);
  const [keys, setKeys] = useState({ total: 0, events: [] });
  const [features, setFeatures] = useState(null);
  const [globalAlerts, setGlobalAlerts] = useState([]);
  const [analytics, setAnalytics] = useState({ daily_trends: [], user_stability: [], summary: {} });
  const [analyticsRange, setAnalyticsRange] = useState("14");
  const [intelligence, setIntelligence] = useState({ summary: {}, users: [], history: [], note: "" });
  const [behavioralIntelligence, setBehavioralIntelligence] = useState({ users: [], note: "" });
  const [modelReliability, setModelReliability] = useState({ users: [], note: "" });
  const [responseGuidance, setResponseGuidance] = useState({ summary: {}, sessions: [], note: "" });
  const [userTab, setUserTab] = useState("profile");
  const [query, setQuery] = useState("");
  const [userFilter, setUserFilter] = useState("all");
  const [userSort, setUserSort] = useState("recent");
  const [section, setSection] = useState("users");
  const [error, setError] = useState("");
  const [analyticsExporting, setAnalyticsExporting] = useState(false);
  const [updated, setUpdated] = useState(null);
  const extrasRefreshAt = useRef(0);
  const loadInFlight = useRef(false);

  const load = useCallback(async () => {
    if (loadInFlight.current) return;
    loadInFlight.current = true;
    const token = auth.token;
    try {
      // Keep the frequently refreshed core dashboard small. The previous version
      // fired ten database-heavy requests together every polling cycle; on a
      // small hosted PostgreSQL pool this could exhaust connections and make the
      // browser report a generic "Failed to fetch" for the entire Admin page.
      const [o, u, s, a] = await Promise.all([
        api("/admin/overview", { token }),
        api("/admin/users", { token }),
        api("/admin/sessions?limit=50", { token }),
        api("/admin/alerts?limit=12", { token }),
      ]);
      setOverview(o);
      setUsers(u);
      setSessions(s);
      setGlobalAlerts(a);
      setUpdated(new Date());
      setError("");
    } catch (ex) {
      if (ex.status === 401 || ex.status === 403) onLogout();
      else setError(netError(ex.message));
      loadInFlight.current = false;
      return;
    }

    // Additional reports are loaded only for the section being viewed. Their
    // failure must not take down the working Users/Admin dashboard.
    const jobs = section === "overview"
      ? [
          ["analytics", `/admin/analytics?days=${analyticsRange}`],
          ["intelligence", "/admin/intelligence"],
          ["behavior", "/admin/behavioral-intelligence"],
          ["reliability", "/admin/model-reliability"],
          ["guidance", "/admin/response-guidance"],
        ]
      : section === "devices" ? [["devices", "/admin/devices"]] : [];
    if (!jobs.length) { loadInFlight.current = false; return; }
    // The analytical reports are historical, so refresh them at most every
    // 30 seconds instead of re-running all five heavy queries on every 8s poll.
    if (section === "overview" && Date.now() - extrasRefreshAt.current < 30000) { loadInFlight.current = false; return; }
    if (section === "overview") extrasRefreshAt.current = Date.now();
    const results = await Promise.allSettled(jobs.map(([, path]) => api(path, { token })));
    results.forEach((result, index) => {
      if (result.status !== "fulfilled") {
        if (result.reason?.status === 401 || result.reason?.status === 403) onLogout();
        return;
      }
      const [key] = jobs[index];
      if (key === "analytics") setAnalytics(result.value);
      else if (key === "intelligence") setIntelligence(result.value);
      else if (key === "behavior") setBehavioralIntelligence(result.value);
      else if (key === "reliability") setModelReliability(result.value);
      else if (key === "guidance") setResponseGuidance(result.value);
      else if (key === "devices") setDeviceData(result.value);
    });
    loadInFlight.current = false;
  }, [auth.token, onLogout, section, analyticsRange]);

  useEffect(() => {
    load();
    const timer = setInterval(load, POLL_MS);
    return () => clearInterval(timer);
  }, [load]);

  useEffect(() => {
    if (selectedUserId == null) {
      setUserDetail(null);
      setSelectedSessionId(null);
      setUserTab("profile");
      return;
    }
    let live = true;
    const refreshUser = () => api(`/admin/users/${selectedUserId}`, { token: auth.token })
      .then((data) => { if (live) setUserDetail(data); })
      .catch((ex) => { if (live) setError(ex.message); });
    refreshUser();
    const timer = setInterval(refreshUser, 8000);
    return () => { live = false; clearInterval(timer); };
  }, [selectedUserId, auth.token]);

  useEffect(() => {
    if (selectedSessionId == null) {
      setSessionDetail(null);
      setKeys({ total: 0, events: [] });
      setFeatures(null);
      return;
    }
    let live = true;
    const refreshSelectedSession = async () => {
      try {
        const [d, k, f] = await Promise.all([
          api(`/admin/sessions/${selectedSessionId}/timeline`, { token: auth.token }),
          api(`/admin/sessions/${selectedSessionId}/keystrokes?limit=50`, { token: auth.token }),
          api(`/admin/sessions/${selectedSessionId}/features`, { token: auth.token }),
        ]);
        if (!live) return;
        setSessionDetail(d); setKeys(k); setFeatures(f);
      } catch (ex) { if (live) setError(ex.message); }
    };
    refreshSelectedSession();
    const timer = setInterval(refreshSelectedSession, 8000);
    return () => { live = false; clearInterval(timer); };
  }, [selectedSessionId, auth.token]);

  async function sessionAction(id, action) {
    try {
      await api(`/admin/sessions/${id}/${action}`, { method: "POST", token: auth.token });
      await load();
      if (selectedUserId != null) {
        const d = await api(`/admin/users/${selectedUserId}`, { token: auth.token });
        setUserDetail(d);
      }
    } catch (ex) { setError(ex.message); }
  }

  async function deleteSelectedUser() {
    if (!userDetail?.user || !selectedUserId) return;
    const username = userDetail.user.username;
    if (!window.confirm(`Permanently delete ${username} and all of their sessions, keystroke features, risk scores, alerts and trained profile? This cannot be undone.`)) return;
    const typed = window.prompt(`Type ${username} to confirm permanent deletion:`);
    if (typed !== username) {
      if (typed !== null) setError("Username confirmation did not match. No data was deleted.");
      return;
    }
    try {
      await api(`/admin/users/${selectedUserId}`, { method: "DELETE", token: auth.token });
      setSelectedUserId(null); setUserDetail(null); setSelectedSessionId(null);
      await load();
    } catch (ex) { setError(ex.message); }
  }

  async function downloadSecurityReport() {
    try {
      const res = await fetch(`${API}/admin/reports/security.csv`, {
        headers: { Authorization: `Bearer ${auth.token}` },
      });
      if (!res.ok) throw new Error("Could not generate the security report");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url; link.download = "keystroke_security_report.csv";
      document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
    } catch (ex) { setError(ex.message); }
  }

  async function downloadAnalyticsReport() {
    setAnalyticsExporting(true);
    try {
      const res = await fetch(`${API}/admin/reports/analytics.csv?days=${analyticsRange}`, {
        headers: { Authorization: `Bearer ${auth.token}` },
      });
      if (!res.ok) throw new Error("Could not generate the analytics report");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url; link.download = `keystroke_risk_analytics_${analyticsRange}days.csv`;
      document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
    } catch (ex) { setError(ex.message); }
    finally { setAnalyticsExporting(false); }
  }

  const isUserOnline = (userId) => sessions.some((s) => s.user_id === userId && s.status !== "closed" && s.idle_seconds <= IDLE_SECONDS);
  const filteredUsers = users
    .filter((u) => u.username.toLowerCase().includes(query.trim().toLowerCase()))
    .filter((u) => userFilter === "all"
      || (userFilter === "trained" && u.enrolled)
      || (userFilter === "untrained" && !u.enrolled)
      || (userFilter === "online" && isUserOnline(u.user_id))
      || (userFilter === "offline" && !isUserOnline(u.user_id)))
    .sort((a, b) => {
      if (userSort === "name") return a.username.localeCompare(b.username);
      if (userSort === "sessions") return (Number(b.sessions) || 0) - (Number(a.sessions) || 0) || a.username.localeCompare(b.username);
      return new Date(b.last_login || b.created_at || 0).getTime() - new Date(a.last_login || a.created_at || 0).getTime();
    });
  const selectedUser = users.find((u) => u.user_id === selectedUserId);
  const userSessions = userDetail?.sessions || [];
  const selectedSession = userSessions.find((s) => s.session_id === selectedSessionId);
  const statusLabel = (s) => s.online ? "Online" : s.status === "closed" ? "Ended" : s.status === "reauth_required" ? "Re-auth required" : "Idle";
  const riskLabel = (s) => s.risk ? LEVELS[s.risk.level]?.name || s.risk.level : "Not scored";

  return (
    <>
      <TopBar role="admin" user={auth.username} right={
        <>
          <span className="live"><i /> Live · {updated ? updated.toLocaleTimeString() : "Connecting"}</span>
          <button className="ghost light" onClick={downloadSecurityReport}>Export report</button>
          <button className="ghost light" onClick={onProfile}>Profile</button>
          <button className="ghost light" onClick={onLogout}>Sign out</button>
        </>
      } />
      <main className="page admin-shell">
        {auth.mustChange && <div className="warn-banner"><strong>The default administrator password is still in use.</strong> Change it in your profile. <button className="mini" onClick={onProfile}>Change password</button></div>}
        {error && <p className="error">{error}</p>}

        <div className="admin-heading">
          <div>
            <p className="eyebrow">SECURITY MANAGEMENT</p>
            <h1>Admin dashboard</h1>
            <p className="muted">Manage participants and review their authentication activity individually.</p>
          </div>
          <div className="admin-nav" role="tablist" aria-label="Admin sections">
            <button className={section === "users" ? "active" : ""} onClick={() => setSection("users")}>Users</button>
            <button className={section === "devices" ? "active" : ""} onClick={() => setSection("devices")}>Devices</button>
            <button className={section === "overview" ? "active" : ""} onClick={() => setSection("overview")}>Overview</button>
          </div>
        </div>

        {section === "users" && (
          <section className="card admin-live-alerts" aria-label="Latest security alerts">
            <div className="between"><div><p className="eyebrow">SECURITY FEED</p><h3>Latest alerts across users</h3></div><span className="admin-count">{globalAlerts.length}</span></div>
            {globalAlerts.length ? <AlertList alerts={globalAlerts.slice(0, 6)} withUser /> : <p className="muted small">No recent security alerts.</p>}
          </section>
        )}

        {section === "devices" && (
          <>
            <div className="kpis admin-kpis">
              <Kpi label="Desktop sessions" value={deviceData.summary?.total ?? 0} />
              <Kpi label="Agents online" value={deviceData.summary?.online ?? 0} />
              <Kpi label="Disconnected" value={deviceData.summary?.disconnected ?? 0} tone={deviceData.summary?.disconnected ? "high" : ""} />
              <Kpi label="Ended sessions" value={deviceData.summary?.ended ?? 0} />
            </div>
            <section className="card admin-overview-list">
              <div className="between"><div><p className="eyebrow">SYSTEM-WIDE AUTHENTICATION</p><h3>Desktop agent health</h3><p className="muted small">A heartbeat is expected every 20 seconds. Online status requires a heartbeat within 60 seconds.</p></div><button className="mini" onClick={load}>Refresh</button></div>
              {deviceData.devices?.length ? (
                <div className="tablewrap"><table><thead><tr><th>User</th><th>Platform</th><th>Agent session</th><th>Health</th><th>Last heartbeat</th><th>Keys sent</th><th>Windows</th><th>Risk</th><th>Controls</th></tr></thead><tbody>
                  {deviceData.devices.map((d) => <tr key={d.session_id}>
                    <td><button className="text-button" onClick={() => { setSelectedUserId(d.user_id); setSection("users"); setSelectedSessionId(d.session_id); }}>{d.username}</button></td>
                    <td>{d.device_label || "Desktop"}</td>
                    <td>#{d.session_id}</td>
                    <td><Badge kind={d.health === "online" ? "low" : d.health === "disconnected" ? "high" : "idle"}>{d.health === "online" ? "Online" : d.health === "disconnected" ? "Disconnected" : "Ended"}</Badge></td>
                    <td>{d.last_heartbeat ? `${clock(d.last_heartbeat)}${d.heartbeat_age_seconds != null ? ` · ${d.heartbeat_age_seconds}s ago` : ""}` : "No heartbeat"}</td>
                    <td>{d.events ?? 0}</td><td>{d.windows ?? 0}</td>
                    <td>{d.risk ? <Badge kind={d.risk.level}>{LEVELS[d.risk.level]?.name || d.risk.level}</Badge> : "Not scored"}</td>
                    <td>{d.status !== "closed" ? <span className="session-controls-actions"><button className="mini reauth-action" onClick={() => sessionAction(d.session_id, "force-reauth")}>Re-auth</button><button className="mini danger" onClick={() => sessionAction(d.session_id, "end")}>End</button></span> : "—"}</td>
                  </tr>)}
                </tbody></table></div>
              ) : <p className="muted small">No desktop-agent sessions have connected yet. Once a user starts the visible desktop agent and consents, the session will appear here.</p>}
              <p className="muted small">{deviceData.note}</p>
            </section>
          </>
        )}

        {section === "overview" ? (
          <>
            <div className="kpis admin-kpis">
              <Kpi label="Registered users" value={overview?.users ?? 0} />
              <Kpi label="Profiles trained" value={overview?.enrolled ?? 0} />
              <Kpi label="Active sessions" value={overview?.active_sessions ?? 0} />
              <Kpi label="Locked sessions" value={overview?.locked_sessions ?? 0} tone={overview?.locked_sessions ? "high" : ""} />
              <Kpi label="Windows scored" value={overview?.windows ?? 0} />
              <Kpi label="High-risk alerts" value={overview?.high_alerts ?? 0} tone={overview?.high_alerts ? "high" : ""} />
            </div>
            <section className="card admin-overview-list">
              <div className="between"><div><p className="eyebrow">AUTHENTICATION INTELLIGENCE · LAST 30 DAYS</p><h3>Cross-session security summary</h3><p className="muted small">Recurring patterns from recorded risk scores and re-authentication alerts</p></div></div>
              <div className="kpis admin-kpis">
                <Kpi label="Security alerts" value={intelligence.summary?.alerts ?? 0} />
                <Kpi label="High-risk alerts" value={intelligence.summary?.high_alerts ?? 0} tone={intelligence.summary?.high_alerts ? "high" : ""} />
                <Kpi label="Re-authentication events" value={intelligence.summary?.reauth_events ?? 0} />
              </div>
              <h4>Recurring activity by user</h4>
              {intelligence.users?.length ? <div className="tablewrap"><table><thead><tr><th>User</th><th>High-risk sessions</th><th>Re-auth events</th><th>Observed pattern</th><th>Last high-risk</th></tr></thead><tbody>
                {intelligence.users.map((u) => <tr key={u.user_id}><td><button className="text-button" onClick={() => { setSelectedUserId(u.user_id); setSection("users"); }}>{u.username}</button></td><td>{u.high_risk_sessions}</td><td>{u.reauth_events}</td><td>{u.pattern}</td><td>{u.last_high_risk ? clock(u.last_high_risk) : "—"}</td></tr>)}
              </tbody></table></div> : <p className="muted small">No user activity is available.</p>}
              <h4>Security history</h4>
              {intelligence.history?.length ? <div className="tablewrap"><table><thead><tr><th>Time</th><th>User</th><th>Session</th><th>Risk</th><th>Action</th></tr></thead><tbody>
                {intelligence.history.slice(0, 30).map((h) => <tr key={h.alert_id}><td>{clock(h.timestamp)}</td><td>{h.username}</td><td>#{h.session_no}</td><td><Badge kind={h.risk_level}>{h.risk_level}</Badge></td><td>{String(h.action_taken || "").replaceAll("_", " ")}</td></tr>)}
              </tbody></table></div> : <p className="muted small">No security alerts recorded in this period.</p>}
              <p className="muted small">{intelligence.note}</p>
            </section>
            <section className="card admin-overview-list">
              <div className="between"><div><p className="eyebrow">BEHAVIOURAL INTELLIGENCE</p><h3>Cross-session typing-pattern deviation</h3><p className="muted small">Compares recent monitoring-window feature distributions with each user's enrolled baseline</p></div></div>
              {behavioralIntelligence.users?.length ? <div className="tablewrap"><table><thead><tr><th>User</th><th>Windows</th><th>Sessions</th><th>Deviation score</th><th>Most changed feature</th><th>Observed status</th></tr></thead><tbody>
                {behavioralIntelligence.users.map((u) => <tr key={u.user_id}><td><button className="text-button" onClick={() => { setSelectedUserId(u.user_id); setSection("users"); }}>{u.username}</button></td><td>{u.windows}</td><td>{u.sessions}</td><td>{u.drift_score == null ? "—" : `${u.drift_score} σ`}</td><td>{u.top_feature ? `${u.top_feature.replaceAll("_", " ")} · ${u.top_feature_deviation} σ` : "—"}</td><td>{u.status}</td></tr>)}
              </tbody></table></div> : <p className="muted small">No enrolled behavioural baselines are available yet.</p>}
              <p className="muted small">{behavioralIntelligence.note}</p>
            </section>
            <section className="card admin-overview-list">
              <div className="between"><div><p className="eyebrow">MODEL RELIABILITY · EVIDENCE MONITORING</p><h3>Evidence sufficiency & behavioural trend</h3><p className="muted small">Compares the latest monitoring windows with the preceding windows and summarizes recent model votes</p></div></div>
              {modelReliability.users?.length ? <div className="tablewrap"><table><thead><tr><th>User</th><th>Enrollment windows</th><th>Monitoring windows</th><th>Scored votes</th><th>Decisive votes</th><th>Evidence</th><th>Recent trend</th><th>Most shifted feature</th></tr></thead><tbody>
                {modelReliability.users.map((u) => <tr key={u.user_id}><td><button className="text-button" onClick={() => { setSelectedUserId(u.user_id); setSection("users"); }}>{u.username}</button></td><td>{u.enrollment_windows}</td><td>{u.monitoring_windows}</td><td>{u.scored_windows}</td><td>{u.decisive_vote_percent == null ? "—" : `${u.decisive_vote_percent}%`}</td><td>{u.evidence_status}</td><td>{u.trend_score == null ? u.trend_status : `${u.trend_status} · ${u.trend_score} σ`}</td><td>{u.most_shifted_feature ? `${u.most_shifted_feature.replaceAll("_", " ")} · ${u.feature_shift} σ` : "—"}</td></tr>)}
              </tbody></table></div> : <p className="muted small">No enrolled profiles are available for reliability analysis.</p>}
              <p className="muted small">{modelReliability.note}</p>
            </section>
            <section className="card admin-overview-list">
              <div className="between"><div><p className="eyebrow">INTELLIGENT SECURITY RESPONSE · LAST 7 DAYS</p><h3>Session response guidance</h3><p className="muted small">Prioritises sessions for administrator attention using recorded risk windows and re-authentication events</p></div></div>
              <div className="kpis admin-kpis">
                <Kpi label="Sessions reviewed" value={responseGuidance.summary?.sessions ?? 0} />
                <Kpi label="Review" value={responseGuidance.summary?.review ?? 0} tone={responseGuidance.summary?.review ? "high" : ""} />
                <Kpi label="Verify" value={responseGuidance.summary?.verify ?? 0} />
                <Kpi label="Monitor" value={responseGuidance.summary?.monitor ?? 0} />
              </div>
              {responseGuidance.sessions?.length ? <div className="tablewrap"><table><thead><tr><th>User</th><th>Session</th><th>Status</th><th>High windows</th><th>Medium windows</th><th>Re-auth events</th><th>Priority</th><th>Suggested response</th></tr></thead><tbody>
                {responseGuidance.sessions.map((s) => <tr key={s.session_id}><td><button className="text-button" onClick={() => { setSelectedUserId(s.user_id); setSection("users"); }}>{s.username}</button></td><td>#{s.session_id}</td><td>{s.status}</td><td>{s.high_windows}</td><td>{s.medium_windows}</td><td>{s.reauth_events}</td><td>{s.priority}</td><td title={s.reason}>{s.guidance}</td></tr>)}
              </tbody></table></div> : <p className="muted small">No sessions with activity in the last seven days.</p>}
              <p className="muted small">{responseGuidance.note}</p>
            </section>
            <section className="card admin-overview-list">
              <div className="between analytics-heading"><div><p className="eyebrow">RISK HISTORY</p><h3>Daily authentication trends</h3><p className="muted small">Scored windows across the selected reporting period</p></div><div className="analytics-controls"><label className="small muted" htmlFor="analytics-range">Period</label><select id="analytics-range" value={analyticsRange} onChange={(e) => { setAnalyticsRange(e.target.value); extrasRefreshAt.current = 0; }}><option value="7">7 days</option><option value="14">14 days</option><option value="30">30 days</option><option value="90">90 days</option></select><button className="ghost light" onClick={downloadAnalyticsReport} disabled={analyticsExporting}>{analyticsExporting ? "Preparing…" : "Export analytics CSV"}</button></div></div>
              <div className="kpis admin-kpis analytics-summary"><Kpi label="Scored windows" value={analytics.summary?.total ?? 0} /><Kpi label="Low risk" value={analytics.summary?.low ?? 0} /><Kpi label="Medium risk" value={analytics.summary?.medium ?? 0} /><Kpi label="High risk" value={analytics.summary?.high ?? 0} tone={analytics.summary?.high ? "high" : ""} /><Kpi label="High-risk share" value={`${analytics.summary?.high_percent ?? 0}%`} /></div>
              {analytics.daily_trends?.length ? <>
                <div className="risk-trend-chart" role="img" aria-label="Daily low, medium and high risk scored windows">
                  {analytics.daily_trends.map((d) => {
                    const total = Math.max(1, Number(d.total || 0));
                    const low = Number(d.low || 0), medium = Number(d.medium || 0), high = Number(d.high || 0);
                    const scale = Math.max(1, ...analytics.daily_trends.map((x) => Number(x.total || 0)));
                    return <div className="risk-trend-column" key={d.day} title={`${d.day}: ${low} low, ${medium} medium, ${high} high`}>
                      <div className="risk-trend-stack" style={{ height: `${Math.max(3, (total / scale) * 100)}%` }}>
                        <span className="risk-trend-low" style={{ flex: low || 0.001 }} />
                        <span className="risk-trend-medium" style={{ flex: medium || 0.001 }} />
                        <span className="risk-trend-high" style={{ flex: high || 0.001 }} />
                      </div><small>{String(d.day).slice(5)}</small>
                    </div>;
                  })}
                </div>
                <div className="risk-trend-legend"><span><i className="risk-trend-low"/>Low</span><span><i className="risk-trend-medium"/>Medium</span><span><i className="risk-trend-high"/>High</span></div>
                <details className="detail"><summary>View daily values</summary><div className="tablewrap"><table><thead><tr><th>Date</th><th>Low</th><th>Medium</th><th>High</th><th>Total</th></tr></thead><tbody>
                  {analytics.daily_trends.map((d) => <tr key={d.day}><td>{d.day}</td><td>{d.low || 0}</td><td>{d.medium || 0}</td><td>{d.high || 0}</td><td>{d.total || 0}</td></tr>)}
                </tbody></table></div></details>
              </> : <p className="muted small">No scored risk history is available yet.</p>}
            </section>
            <section className="card admin-overview-list">
              <div className="between"><div><p className="eyebrow">BEHAVIOURAL HISTORY</p><h3>User stability indicators</h3><p className="muted small">Based on up to the latest 30 scored windows per user across sessions</p></div></div>
              <div className="tablewrap"><table><thead><tr><th>User</th><th>Scored windows</th><th>Low</th><th>Medium</th><th>High</th><th>Stability</th></tr></thead><tbody>
                {(analytics.user_stability || []).map((u) => <tr key={u.user_id}><td>{u.username}</td><td>{u.scored_windows || 0}</td><td>{u.low_windows || 0}</td><td>{u.medium_windows || 0}</td><td>{u.high_windows || 0}</td><td>{u.stability_label}{u.stability_percent == null ? "" : ` · ${u.stability_percent}%`}</td></tr>)}
              </tbody></table></div>
              <p className="muted small">{analytics.stability_note || "Historical indicator only; it does not replace authentication risk decisions."}</p>
            </section>
            <section className="card admin-overview-list">
              <div className="between"><div><h3>Current activity</h3><p className="muted small">Recent sessions across all users</p></div></div>
              <div className="tablewrap"><table><thead><tr><th>User</th><th>Session</th><th>Status</th><th>Risk</th><th>Windows</th><th>Started</th></tr></thead>
                <tbody>{sessions.slice(0, 40).map((s) => <tr key={s.session_id}>
                  <td><button className="text-button" onClick={() => { setSelectedUserId(s.user_id); setSection("users"); setSelectedSessionId(s.session_id); }}>{s.username}</button></td>
                  <td>#{s.session_no}</td><td>{s.status === "closed" ? "Ended" : s.status === "reauth_required" ? "Re-auth required" : s.idle_seconds > IDLE_SECONDS ? "Idle" : "Active"}</td>
                  <td>{s.risk ? <Badge kind={s.risk.level}>{LEVELS[s.risk.level]?.name || s.risk.level}</Badge> : "Not scored"}</td>
                  <td>{s.windows}</td><td>{clock(s.login_time)}</td>
                </tr>)}</tbody>
              </table></div>
            </section>
          </>
        ) : section === "users" ? (
          <div className="admin-user-layout">
            <aside className="card admin-user-list">
              <div className="between admin-list-heading"><div><h3>Users</h3><p className="muted small">Showing {filteredUsers.length} of {users.length} registered</p></div><span className="admin-count">{filteredUsers.length}</span></div>
              <input className="search admin-search" type="search" placeholder="Search by username…" aria-label="Search users" value={query} onChange={(e) => setQuery(e.target.value)} />
              <div className="admin-user-filters">
                <label><span>Filter</span><select aria-label="Filter users" value={userFilter} onChange={(e) => setUserFilter(e.target.value)}>
                  <option value="all">All users</option><option value="online">Online</option><option value="offline">Offline</option><option value="trained">Trained</option><option value="untrained">Not trained</option>
                </select></label>
                <label><span>Sort by</span><select aria-label="Sort users" value={userSort} onChange={(e) => setUserSort(e.target.value)}>
                  <option value="recent">Recent activity</option><option value="name">Username (A–Z)</option><option value="sessions">Most sessions</option>
                </select></label>
                {(query || userFilter !== "all" || userSort !== "recent") && <button className="text-button admin-clear-filters" onClick={() => { setQuery(""); setUserFilter("all"); setUserSort("recent"); }}>Clear filters</button>}
              </div>
              <div className="user-list-scroll">
                {filteredUsers.length === 0 ? <div className="admin-filter-empty"><p className="muted small">No users match these filters.</p><button className="text-button" onClick={() => { setQuery(""); setUserFilter("all"); setUserSort("recent"); }}>Clear filters</button></div> : filteredUsers.map((u) => {
                  const isSelected = selectedUserId === u.user_id;
                  const live = isUserOnline(u.user_id);
                  return <button key={u.user_id} className={`user-list-item${isSelected ? " selected" : ""}`} onClick={() => { setSelectedUserId(u.user_id); setSelectedSessionId(null); setUserTab("profile"); }}>
                    <span className="user-avatar">{u.username.slice(0, 1).toUpperCase()}</span>
                    <span className="user-list-copy"><strong>{u.username}</strong><small>{u.enrolled ? `${u.enrollment_windows} enrollment windows` : "Training not completed"}</small></span>
                    <span className={`presence-dot${live ? " online" : ""}`} title={live ? "Online" : "Offline"} />
                  </button>;
                })}
              </div>
            </aside>

            <section className="admin-user-content">
              {!selectedUserId ? (
                <div className="card admin-empty"><div className="empty-icon">⌁</div><h2>Select a user</h2><p className="muted">Choose someone from the user list to view their training, sessions, risk history, and alerts.</p></div>
              ) : !userDetail ? (
                <div className="card admin-empty"><p className="muted">Loading user details…</p></div>
              ) : (
                <>
                  <section className="card user-profile-card">
                    <div className="user-profile-main">
                      <span className="user-avatar large">{userDetail.user.username.slice(0, 1).toUpperCase()}</span>
                      <div><p className="eyebrow">USER PROFILE</p><h2>{userDetail.user.username}</h2><p className="muted small">Registered {userDetail.user.created_at ? new Date(userDetail.user.created_at).toLocaleDateString() : "—"}</p></div>
                      <Badge kind={userDetail.online ? "low" : "info"}>{userDetail.online ? "Online now" : "Offline"}</Badge>
                      <button className="mini danger admin-delete-user" onClick={deleteSelectedUser}>Permanently delete user</button>
                    </div>
                    <div className="user-stat-grid">
                      <div><span>Training status</span><strong>{userDetail.enrolled ? "Trained" : "Not trained"}</strong></div>
                      <div><span>Enrollment windows</span><strong>{userDetail.enrollment_windows}</strong></div>
                      <div><span>Sessions attended</span><strong>{userDetail.sessions_count}</strong></div>
                      <div><span>Windows scored</span><strong>{userDetail.scored_windows}</strong></div>
                    </div>
                  </section>

                  <div className="admin-user-tabs" role="tablist" aria-label="Selected user details">
                    <button role="tab" aria-selected={userTab === "profile"} className={userTab === "profile" ? "active" : ""} onClick={() => setUserTab("profile")}>Profile & live risk</button>
                    <button role="tab" aria-selected={userTab === "sessions"} className={userTab === "sessions" ? "active" : ""} onClick={() => setUserTab("sessions")}>Session history ({userSessions.length})</button>
                    <button role="tab" aria-selected={userTab === "alerts"} className={userTab === "alerts" ? "active" : ""} onClick={() => setUserTab("alerts")}>Alerts ({userDetail.alerts.length})</button>
                  </div>

                  {userTab === "profile" && (
                    <>
                    <section className="card user-section-card">
                      <div className="between">
                        <div><h3>Behavioural adaptation</h3><p className="muted small">Safe baseline updates for this user's typing behaviour</p></div>
                        <Badge kind={userDetail.adaptation?.status === "adjusted" ? "low" : "info"}>
                          {userDetail.adaptation?.status === "adjusted" ? "Baseline adjusted" : userDetail.adaptation?.status === "collecting" ? "Collecting safe samples" : userDetail.adaptation?.status === "not_active" ? "Not available" : "Stable"}
                        </Badge>
                      </div>
                      {userDetail.enrolled ? (
                        <>
                          <p className="muted small">{userDetail.adaptation?.pending_windows ?? 0} of {userDetail.adaptation?.batch_size ?? 50} eligible windows collected for the next update.</p>
                          <div className="bar"><div className="bar-fill" style={{ width: `${Math.min(100, Math.round(((userDetail.adaptation?.pending_windows ?? 0) / (userDetail.adaptation?.batch_size ?? 50)) * 100))}%` }} /></div>
                          <div className="user-stat-grid" style={{ marginTop: 14 }}>
                            <div><span>Accepted safe windows</span><strong>{userDetail.adaptation?.accepted_windows ?? 0}</strong></div>
                            <div><span>Baseline updates</span><strong>{userDetail.adaptation?.batches_applied ?? 0}</strong></div>
                          </div>
                          <p className="muted small">Only low-risk windows accepted by both anomaly models contribute. The anomaly models are not retrained during adaptation.</p>
                        </>
                      ) : <p className="muted small">Behavioural adaptation becomes available after the user completes profile training.</p>}
                    </section>
                    <section className="card user-section-card">
                      <div className="between"><div><h3>Live session status</h3><p className="muted small">Automatically refreshed every {POLL_MS / 1000} seconds while this user is selected.</p></div></div>
                      {userSessions.filter((s) => s.online).length ? userSessions.filter((s) => s.online).map((s) => (
                        <div className="live-user-session" key={s.session_id}>
                          <div className="live-session-main"><strong>Session #{s.session_no}</strong><p className="muted small">{s.scored_windows} scored windows · {s.windows} total windows</p>
                            {s.risk ? <Badge kind={s.risk.level}>{LEVELS[s.risk.level]?.name || s.risk.level} · {s.risk.ratio}</Badge> : <Badge>Waiting for scored windows</Badge>}
                          </div>
                          <div className="live-session-chart"><span className="muted small">Risk history</span><Timeline items={s.timeline || []} empty="No scored windows yet" /></div>
                          <div className="live-session-actions">
                            {s.status !== "reauth_required" && <button className="mini reauth-action" onClick={() => sessionAction(s.session_id, "force-reauth")}>Force Re-auth</button>}
                            <button className="mini danger" onClick={() => sessionAction(s.session_id, "end")}>End session</button>
                            <button className="mini" onClick={() => { setSelectedSessionId(s.session_id); setUserTab("sessions"); }}>Details</button>
                          </div>
                        </div>
                      )) : <p className="muted small">This user has no currently active session.</p>}
                    </section>
                    </>
                  )}

                  {userTab === "sessions" && (
                  <>
                  <section className="card user-section-card">
                    <div className="between"><div><h3>Session history</h3><p className="muted small">Only sessions belonging to {userDetail.user.username}</p></div><span className="admin-count">{userSessions.length}</span></div>
                    {userSessions.length === 0 ? <p className="muted">This user has no recorded sessions yet.</p> : (
                      <div className="session-list">
                        {userSessions.map((s) => <button key={s.session_id} className={`session-list-item${selectedSessionId === s.session_id ? " selected" : ""}`} onClick={() => setSelectedSessionId(s.session_id)}>
                          <span className="session-list-main"><strong>Session #{s.session_no}</strong><small>{s.login_time ? new Date(s.login_time).toLocaleString() : "Login time unavailable"}</small></span>
                          <span className="session-list-metrics"><small>{s.scored_windows} scored · {s.windows} windows</small><strong>{riskLabel(s)}</strong></span>
                          <Badge kind={s.online ? "low" : s.status === "reauth_required" ? "high" : "info"}>{statusLabel(s)}</Badge>
                        </button>)}
                      </div>
                    )}
                  </section>

                  {selectedSession && (
                    <section className="user-session-detail">
                      <div className="between"><div><p className="eyebrow">SESSION DETAILS</p><h3>Session #{selectedSession.session_no}</h3></div><button className="mini" onClick={() => setSelectedSessionId(null)}>Close details</button></div>
                      <section className="card session-controls-bar">
                        <div className="session-controls-copy"><h3>Session controls</h3><p className="muted small">Actions apply only to session #{selectedSession.session_no}.</p></div>
                        <div className="session-controls-actions">
                          {selectedSession.status !== "closed" ? (
                            <>
                              {selectedSession.status !== "reauth_required" && (
                                <button className="mini reauth-action" onClick={() => sessionAction(selectedSession.session_id, "force-reauth")}>Force Re-auth</button>
                              )}
                              <button className="mini danger" onClick={() => sessionAction(selectedSession.session_id, "end")}>End session</button>
                            </>
                          ) : <Badge>Session ended</Badge>}
                        </div>
                        <div className="session-controls-meta"><span>Login: {selectedSession.login_time ? new Date(selectedSession.login_time).toLocaleString() : "—"}</span><span>Logout: {selectedSession.logout_time ? new Date(selectedSession.logout_time).toLocaleString() : "Still active / not recorded"}</span><span>Scored windows: {selectedSession.scored_windows}</span></div>
                      </section>
                      <div className="session-detail-grid session-detail-grid-single">
                        <SessionRiskCard detail={sessionDetail} onClose={() => setSelectedSessionId(null)} />
                      </div>
                      <section className="card"><h3>Latest window features</h3>{!features?.features ? <p className="muted small">No feature window available yet.</p> : <div className="tablewrap"><table><tbody>{FEATURE_GROUPS.map(([group, items]) => <Fragment key={group}><tr className="grp"><td colSpan={2}>{group}</td></tr>{items.map(([k, label]) => <tr key={k}><td>{label}</td><td>{features.features[k] ?? "—"}</td></tr>)}</Fragment>)}</tbody></table></div>}</section>
                      <details className="card detail"><summary>Keystroke events ({keys.total} stored; latest {keys.events.length} shown)</summary><Table head={["Seq", "Segment", "Key", "Press ms", "Release ms", "Dwell ms"]} rows={keys.events.map((e) => [e.seq, e.segment, e.key_code, e.press_time, e.release_time, Math.round((e.release_time - e.press_time) * 10) / 10])} empty="No keystrokes stored for this session" /></details>
                    </section>
                  )}
                  </>
                  )}

                  {userTab === "alerts" && (
                  <section className="card user-section-card">
                    <div className="between"><div><h3>Risk & security alerts</h3><p className="muted small">Alerts generated only for this user</p></div><span className="admin-count">{userDetail.alerts.length}</span></div>
                    <AlertList alerts={userDetail.alerts} withUser={false} />
                    {!userDetail.alerts.length && <p className="muted small">No alerts recorded for this user.</p>}
                  </section>
                  )}
                </>
              )}
            </section>
          </div>
        ) : null}
      </main>
    </>
  );
}

/* ------------------------------------------------------------------ routing */
/* Hash routes keep this working on Vercel with no rewrite rules: "" = home, "#/login", "#/register". */
const routeFromHash = () => {
  const h = window.location.hash;
  return h === "#/login" ? "login" : h === "#/register" ? "register" : "home";
};
function useRoute() {
  const [route, setRoute] = useState(routeFromHash);
  useEffect(() => {
    const onChange = () => setRoute(routeFromHash());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  const go = useCallback((next) => {
    if (next === "home") window.history.pushState(null, "", window.location.pathname + window.location.search);
    else window.location.hash = `/${next}`;
    setRoute(next);
    window.scrollTo(0, 0);
  }, []);
  return [route, go];
}

/* --------------------------------------------------------------------- app */
export default function App() {
  const [route, go] = useRoute();
  const [auth, setAuth] = useState(() => {
    try {
      return JSON.parse(sessionStorage.getItem("kd_auth"));
    } catch {
      return null;
    }
  });
  const [page, setPage] = useState("main");
  const handleAuthed = (x) => {
    sessionStorage.setItem("kd_auth", JSON.stringify(x));
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    setPage("main");
    setAuth(x);
  };
  const handleAuthUpdate = (x) => {
    sessionStorage.setItem("kd_auth", JSON.stringify(x));
    setAuth(x);
  };
  const handleLogout = useCallback(() => {
    sessionStorage.removeItem("kd_auth");
    setPage("main");
    setAuth(null);
    go("home");
  }, [go]);

  if (!auth) {
    if (route === "home") return <Landing apiBase={API} onLogin={() => go("login")} onRegister={() => go("register")} />;
    return <AuthScreen onAuthed={handleAuthed} mode={route} setMode={go} onHome={() => go("home")} />;
  }
  if (page === "profile")
    return <ProfilePage auth={auth} onBack={() => setPage("main")} onAuthUpdate={handleAuthUpdate} onLogout={handleLogout} />;
  const goProfile = () => setPage("profile");
  return auth.role === "admin" ? (
    <AdminApp auth={auth} onLogout={handleLogout} onProfile={goProfile} />
  ) : (
    <Workspace auth={auth} onLogout={handleLogout} onProfile={goProfile} />
  );
}
