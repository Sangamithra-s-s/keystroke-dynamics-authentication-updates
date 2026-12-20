"""
Risk-Adaptive Continuous Authentication - backend (Stages 1-3)
IAM + keystroke ingestion + feature extraction + one-class ML + risk engine + security response.

Run:  uvicorn main:app --reload --port 8000
Docs: http://localhost:8000/docs
"""
import datetime
import csv
import io
import json
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from typing import List

import bcrypt
import jwt
import numpy as np
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

import engine

try:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
except ImportError:  # SQLite-only local/test environments
    psycopg = None
    dict_row = None
    ConnectionPool = None

# ----------------------------------------------------------------- config
DB_PATH = os.environ.get("KD_DB", "keystroke_auth.db")
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("SUPABASE_DB_URL")
USE_POSTGRES = bool(DATABASE_URL)
MODELS_DIR = os.environ.get("KD_MODELS", "models")
JWT_SECRET = os.environ.get("KD_JWT_SECRET", "dev-only-secret-change-me-before-any-real-use")
JWT_ALG = "HS256"
JWT_HOURS = 8
MIN_TRAIN_WINDOWS = 250  # valid enrollment windows required before a profile can be trained
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
os.makedirs(MODELS_DIR, exist_ok=True)
if USE_POSTGRES and (psycopg is None or ConnectionPool is None):
    raise RuntimeError("DATABASE_URL is set but psycopg and psycopg_pool are required")
if USE_POSTGRES and (not os.environ.get("KD_JWT_SECRET") or len(os.environ.get("KD_JWT_SECRET", "")) < 32):
    raise RuntimeError("Set KD_JWT_SECRET to a random value of at least 32 characters in production")

# ----------------------------------------------------------------- schema
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE,
    password_hash  TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    role           TEXT NOT NULL DEFAULT 'user',  -- user | admin
    password_changed_at TEXT,
    display_name   TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sessions (
    session_id   INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(user_id),
    login_time   TEXT NOT NULL,
    logout_time  TEXT,
    status       TEXT NOT NULL DEFAULT 'active',  -- active | reauth_required | closed
    risk_floor   INTEGER NOT NULL DEFAULT 0,      -- risk scores up to this id are ignored (reset on re-auth)
    last_seen    TEXT,                            -- last typing activity (used to show idle / expire stale sessions)
    kind         TEXT NOT NULL DEFAULT 'web',     -- web (browser page) | agent (system-wide typing agent)
    last_heartbeat TEXT,                          -- last sign of life of an agent
    device_label  TEXT                            -- coarse OS label supplied by the visible desktop agent
);
CREATE TABLE IF NOT EXISTS keystroke_events (
    event_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES sessions(session_id),
    segment       INTEGER NOT NULL,
    seq           INTEGER NOT NULL,
    key_code      TEXT NOT NULL,
    press_time    REAL NOT NULL,
    release_time  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ke_session ON keystroke_events(session_id, segment, seq);
CREATE TABLE IF NOT EXISTS feature_vectors (
    vector_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id       INTEGER NOT NULL REFERENCES sessions(session_id),
    window_number    INTEGER NOT NULL,
    segment          INTEGER NOT NULL,
    start_idx        INTEGER NOT NULL,            -- window start inside its segment
    phase            TEXT NOT NULL,               -- enrollment | monitoring
    dwell_time       REAL,
    flight_time      REAL,
    typing_speed     REAL,
    dwell_std        REAL,
    flight_std       REAL,
    backspace_ratio  REAL,
    dg_iqr REAL, dg_same_hand REAL, dg_alt_hand REAL,                 -- digraph timing
    tg_median REAL, tg_iqr REAL, tg_asym REAL,                        -- trigraph timing
    dwell_space REAL, dwell_left REAL, dwell_right REAL,              -- key-specific dwell
    burst_len REAL, pause_ratio REAL, pause_dur REAL,                 -- typing bursts and pauses
    bs_run_len REAL, bs_delay_before REAL, bs_delay_after REAL        -- error-correction behaviour
);
CREATE INDEX IF NOT EXISTS idx_fv_session ON feature_vectors(session_id, segment, start_idx);
CREATE TABLE IF NOT EXISTS behavioral_profiles (
    profile_id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id                  INTEGER NOT NULL REFERENCES users(user_id),
    baseline_feature_summary TEXT,
    n_windows                INTEGER,
    model_path               TEXT,
    created_at               TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS risk_scores (
    score_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id     INTEGER NOT NULL REFERENCES sessions(session_id),
    window_number  INTEGER NOT NULL,
    risk_level     TEXT NOT NULL,
    anomaly_ratio  REAL NOT NULL,
    vote           REAL NOT NULL,
    window_label   TEXT NOT NULL,
    timestamp      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    alert_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    INTEGER NOT NULL REFERENCES sessions(session_id),
    risk_level    TEXT NOT NULL,
    action_taken  TEXT NOT NULL,
    timestamp     TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


class _PostgresConnection:
    """Small DB-API compatibility layer for the project's existing qmark SQL."""
    def __init__(self, raw):
        self.raw = raw
    def execute(self, sql, params=()):
        return self.raw.execute(sql.replace("?", "%s"), params)
    def executemany(self, sql, params_seq):
        # psycopg 3 exposes executemany() on cursors, not connections.
        cur = self.raw.cursor()
        cur.executemany(sql.replace("?", "%s"), params_seq)
        return cur
    def commit(self):
        self.raw.commit()
    def rollback(self):
        self.raw.rollback()
    def close(self):
        self.raw.close()


_pg_pool = (ConnectionPool(
    conninfo=DATABASE_URL, min_size=1, max_size=8, timeout=10,
    kwargs={"row_factory": dict_row, "connect_timeout": 8, "sslmode": "require"},
) if USE_POSTGRES else None)


@contextmanager
def db():
    """Use pooled PostgreSQL connections in deployment and SQLite locally."""
    if USE_POSTGRES:
        # Reusing warm connections avoids a fresh TLS/database handshake for every API call.
        with _pg_pool.connection() as raw:
            conn = _PostgresConnection(raw)
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(c, table):
    if USE_POSTGRES:
        return {r["column_name"] for r in c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s",
            (table,)).fetchall()}
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}


def ensure_schema():
    """Create/migrate the same schema on SQLite or Supabase PostgreSQL."""
    if USE_POSTGRES:
        pg_schema = SCHEMA.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY")
        with db() as c:
            for statement in pg_schema.split(";"):
                if statement.strip():
                    c.execute(statement)
            migrations = {
                "users": {"role": "TEXT NOT NULL DEFAULT 'user'", "password_changed_at": "TEXT", "display_name": "TEXT NOT NULL DEFAULT ''"},
                "sessions": {"risk_floor": "INTEGER NOT NULL DEFAULT 0", "last_seen": "TEXT", "kind": "TEXT NOT NULL DEFAULT 'web'", "last_heartbeat": "TEXT", "device_label": "TEXT"},
            }
            for table, columns in migrations.items():
                have = _columns(c, table)
                for name, definition in columns.items():
                    if name not in have:
                        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
            have = _columns(c, "feature_vectors")
            for name in engine.ALL_FEATURES:
                if name not in have:
                    c.execute(f"ALTER TABLE feature_vectors ADD COLUMN {name} DOUBLE PRECISION")
            c.execute("CREATE TABLE IF NOT EXISTS kd_schema_version (version INTEGER NOT NULL)")
            if not c.execute("SELECT 1 FROM kd_schema_version LIMIT 1").fetchone():
                c.execute("INSERT INTO kd_schema_version(version) VALUES (0)")
        return

    if os.path.exists(DB_PATH):
        conn = sqlite3.connect(DB_PATH)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(sessions)")]
        conn.close()
        if cols and "risk_floor" not in cols:
            backup = DB_PATH + ".stage1.bak"
            os.replace(DB_PATH, backup)
            print(f"[schema] old Stage 1 database moved to {backup}; creating a fresh one")
    with db() as c:
        c.executescript(SCHEMA)
        if "role" not in _columns(c, "users"):
            c.execute("ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
        for name, definition in {"kind": "TEXT NOT NULL DEFAULT 'web'", "last_heartbeat": "TEXT", "last_seen": "TEXT", "device_label": "TEXT"}.items():
            if name not in _columns(c, "sessions"):
                c.execute(f"ALTER TABLE sessions ADD COLUMN {name} {definition}")
        if "password_changed_at" not in _columns(c, "users"):
            c.execute("ALTER TABLE users ADD COLUMN password_changed_at TEXT")
        if "display_name" not in _columns(c, "users"):
            c.execute("ALTER TABLE users ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
        have = _columns(c, "feature_vectors")
        for name in engine.ALL_FEATURES:
            if name not in have:
                c.execute(f"ALTER TABLE feature_vectors ADD COLUMN {name} REAL")


ensure_schema()

# ----------------------------------------------------------------- app
app = FastAPI(title="Continuous Authentication")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[x.strip().rstrip("/") for x in os.environ.get(
        "KD_CORS_ORIGINS",
        "https://keystroke-dynamics-authentication-one.vercel.app,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",") if x.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)
bearer = HTTPBearer(auto_error=False)


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=256)


class ReauthBody(BaseModel):
    password: str


class Event(BaseModel):
    key_code: str = Field(min_length=1, max_length=32)
    press_time: float = Field(ge=0)
    release_time: float = Field(ge=0)


class Batch(BaseModel):
    new_segment: bool = False
    events: List[Event] = Field(min_length=1, max_length=200)


# ----------------------------------------------------------------- helpers
def make_token(user_id: int, session_id: int) -> str:
    exp = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=JWT_HOURS)
    return jwt.encode({"sub": str(user_id), "sid": session_id, "exp": exp}, JWT_SECRET, algorithm=JWT_ALG)


def hash_pw(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt()).decode()


def check_pw(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def current(creds: HTTPAuthorizationCredentials = Depends(bearer)) -> dict:
    if creds is None:
        raise HTTPException(401, "Missing token")
    try:
        payload = jwt.decode(creds.credentials, JWT_SECRET, algorithms=[JWT_ALG])
        user_id, session_id = int(payload["sub"]), int(payload["sid"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise HTTPException(401, "Invalid or expired token")
    with db() as c:
        s = c.execute(
            "SELECT s.session_id, s.user_id, s.status, s.risk_floor, u.username, u.role FROM sessions s "
            "JOIN users u ON u.user_id = s.user_id WHERE s.session_id=? AND s.user_id=?",
            (session_id, user_id),
        ).fetchone()
    if s is None or s["status"] == "closed":
        raise HTTPException(401, "Session closed")
    return dict(s)


ADMIN_USER = os.environ.get("KD_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("KD_ADMIN_PASSWORD", "admin12345")  # local development default only
if USE_POSTGRES and (not os.environ.get("KD_ADMIN_PASSWORD") or ADMIN_PASSWORD == "admin12345"):
    raise RuntimeError("Set a strong KD_ADMIN_PASSWORD in Render before deploying")


def seed_admin():
    with db() as c:
        if not c.execute("SELECT 1 FROM users WHERE username=?", (ADMIN_USER,)).fetchone():
            c.execute("INSERT INTO users(username, password_hash, created_at, role) VALUES (?,?,?, 'admin')",
                      (ADMIN_USER, hash_pw(ADMIN_PASSWORD), now_iso()))


seed_admin()


def admin_only(auth: dict = Depends(current)) -> dict:
    if auth["role"] != "admin":
        raise HTTPException(403, "Admin only")
    return auth


def latest_profile(c, user_id):
    return c.execute(
        "SELECT * FROM behavioral_profiles WHERE user_id=? ORDER BY profile_id DESC LIMIT 1", (user_id,)
    ).fetchone()


_model_cache = {}


def get_models(profile, c=None):
    """The trained models of a profile. If the model file is missing (for example only the database was copied to a
    new folder), rebuild it from the windows stored in the database instead of failing."""
    pid = profile["profile_id"]
    if pid not in _model_cache:
        try:
            _model_cache[pid] = engine.load_models(profile["model_path"])
        except OSError:
            print(f"[models] file for profile {pid} not found; retraining from the stored windows")
            if c is not None:
                _model_cache[pid] = fit_profile(c, profile["user_id"])[2]
            else:
                with db() as c2:
                    _model_cache[pid] = fit_profile(c2, profile["user_id"])[2]
    return _model_cache[pid]


def current_risk(c, session_id, floor):
    r = c.execute(
        "SELECT window_number, risk_level, anomaly_ratio, window_label FROM risk_scores "
        "WHERE session_id=? AND score_id>? ORDER BY score_id DESC LIMIT 1",
        (session_id, floor),
    ).fetchone()
    if r is None:
        return None
    result = {
        "window_number": r["window_number"],
        "level": r["risk_level"],
        "ratio": r["anomaly_ratio"],
        "label": r["window_label"],
        "action": engine.action_for(r["risk_level"]),
        "explanations": [],
    }
    session = c.execute("SELECT user_id FROM sessions WHERE session_id=?", (session_id,)).fetchone()
    profile = latest_profile(c, session["user_id"]) if session else None
    if profile is not None and int(profile["n_windows"]) >= MIN_TRAIN_WINDOWS:
        vector = c.execute(
            "SELECT * FROM feature_vectors WHERE session_id=? AND window_number=? ORDER BY vector_id DESC LIMIT 1",
            (session_id, r["window_number"]),
        ).fetchone()
        if vector is not None:
            result["explanations"] = explain_feature_deviations(dict(vector), profile)
    return result


def explain_feature_deviations(features: dict, profile) -> list:
    """Explain the largest feature deviations without exposing raw keystrokes."""
    if not profile:
        return []
    try:
        baseline = json.loads(profile["baseline_feature_summary"] or "{}")
    except (TypeError, ValueError):
        return []

    labels = {
        "dwell_time": "Key hold duration",
        "dwell_std": "Variation in key hold duration",
        "flight_time": "Time between keys",
        "flight_std": "Variation in time between keys",
        "typing_speed": "Typing speed",
        "backspace_ratio": "Backspace frequency",
        "dg_iqr": "Two-key timing variation",
        "dg_same_hand": "Same-hand key transition",
        "dg_alt_hand": "Alternating-hand key transition",
        "tg_median": "Three-key rhythm",
        "tg_iqr": "Three-key rhythm variation",
        "tg_asym": "Three-key rhythm balance",
        "dwell_space": "Spacebar hold duration",
        "dwell_left": "Left-hand key hold duration",
        "dwell_right": "Right-hand key hold duration",
        "burst_len": "Typing burst length",
        "pause_ratio": "Pause frequency",
        "pause_dur": "Pause duration",
        "bs_run_len": "Backspace run length",
        "bs_delay_before": "Delay before correction",
        "bs_delay_after": "Delay after correction",
    }
    deviations = []
    for name, stats in baseline.items():
        if name not in features or not isinstance(stats, dict) or "mean" not in stats:
            continue
        try:
            mean = float(stats["mean"])
            std = max(abs(float(stats.get("std", 0.0))), 1e-6)
            value = float(features[name])
        except (TypeError, ValueError):
            continue
        if not np.isfinite(mean) or not np.isfinite(std) or not np.isfinite(value):
            continue
        z = (value - mean) / std
        magnitude = abs(z)
        severity = "strong" if magnitude >= 3 else "notable" if magnitude >= 2 else "mild" if magnitude >= 1 else "within_range"
        deviations.append({
            "feature": name,
            "label": labels.get(name, name.replace("_", " ").title()),
            "observed": round(value, 3),
            "baseline_mean": round(mean, 3),
            "baseline_std": round(std, 3),
            "expected_low": round(mean - std, 3),
            "expected_high": round(mean + std, 3),
            "deviation_sigma": round(z, 2),
            "direction": "above" if z > 0 else "below",
            "severity": severity,
            "explanation": (
                f"{labels.get(name, name.replace('_', ' ').title())} is "
                f"{'higher' if z > 0 else 'lower'} than this user's enrolled pattern."
                if magnitude >= 1 else
                f"{labels.get(name, name.replace('_', ' ').title())} is within the usual baseline range."
            ),
        })
    return sorted(deviations, key=lambda item: abs(item["deviation_sigma"]), reverse=True)[:5]


def process_windows(c, sid: int, uid: int) -> dict:
    """Feature Module -> ML Module -> Risk Engine -> Security Module for every new window."""
    sess = c.execute("SELECT status, risk_floor FROM sessions WHERE session_id=?", (sid,)).fetchone()
    floor, status = sess["risk_floor"], sess["status"]
    prof = latest_profile(c, uid)
    # Older profiles trained with the previous 30-window threshold must not bypass
    # the new 250-window collection requirement after an upgrade.
    if prof is not None and int(prof["n_windows"]) < MIN_TRAIN_WINDOWS:
        prof = None
    mode = "monitoring" if prof else "enrollment"
    models = get_models(prof, c) if prof else None

    prev = current_risk(c, sid, floor)
    try:
        profile_meta = json.loads(prof["baseline_feature_summary"] or "{}") if prof else {}
    except (TypeError, ValueError):
        profile_meta = {}
    calibrated_thresholds = profile_meta.get("_risk_thresholds", {})
    level_prev = prev["level"] if prev else "low"
    step = engine.STEP_MONITOR if (mode == "monitoring" and level_prev == "medium") else engine.STEP_NORMAL
    span = engine.RISK_WINDOWS * (engine.STEP_NORMAL // step)   # denser windows -> look back proportionally further

    segs = c.execute(
        "SELECT segment, COUNT(*) AS n FROM keystroke_events WHERE session_id=? GROUP BY segment ORDER BY segment",
        (sid,),
    ).fetchall()
    last_start = {
        r["segment"]: r["m"]
        for r in c.execute(
            "SELECT segment, MAX(start_idx) AS m FROM feature_vectors WHERE session_id=? GROUP BY segment", (sid,)
        )
    }
    wn = c.execute("SELECT COUNT(*) AS n FROM feature_vectors WHERE session_id=?", (sid,)).fetchone()["n"]
    votes = [
        r["vote"]
        for r in c.execute(
            "SELECT vote FROM risk_scores WHERE session_id=? AND score_id>? ORDER BY score_id DESC LIMIT ?",
            (sid, floor, engine.RISK_WINDOWS * (engine.STEP_NORMAL // engine.STEP_MONITOR) - 1),
        )
    ][::-1]

    new_windows, scoring, latest = 0, mode == "monitoring", None
    for seg in segs:
        s0 = last_start.get(seg["segment"], -1)
        starts = [s for s in range(0, seg["n"] - engine.WINDOW_SIZE + 1, step) if s > s0]
        if not starts:
            continue
        rows = c.execute(
            "SELECT key_code, press_time, release_time FROM keystroke_events "
            "WHERE session_id=? AND segment=? ORDER BY seq",
            (sid, seg["segment"]),
        ).fetchall()
        ev = [(r["key_code"], r["press_time"], r["release_time"]) for r in rows]
        for s in starts:
            f = engine.extract_features(ev[s : s + engine.WINDOW_SIZE])
            wn += 1
            new_windows += 1
            cols = ["session_id", "window_number", "segment", "start_idx", "phase"] + engine.ALL_FEATURES
            c.execute(
                f"INSERT INTO feature_vectors({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                (sid, wn, seg["segment"], s, mode, *[f[k] for k in engine.ALL_FEATURES]),
            )
            if not scoring:
                continue
            label, vote = engine.score_window(models, engine.vector(models, f))
            votes.append(vote)
            ratio, level = engine.risk_from_votes(votes, span, calibrated_thresholds)
            ts = now_iso()
            c.execute(
                "INSERT INTO risk_scores(session_id, window_number, risk_level, anomaly_ratio, vote, window_label, timestamp) "
                "VALUES (?,?,?,?,?,?,?)",
                (sid, wn, level, ratio, vote, label, ts),
            )
            latest = {"window_number": wn, "level": level, "ratio": ratio, "label": label,
                      "action": engine.action_for(level),
                      "model_vote": round(float(vote), 3),
                      "explanations": explain_feature_deviations(f, prof)}
            # Safe drift adaptation: only windows unanimously judged normal while
            # the aggregate risk remains LOW may contribute. This updates the
            # explanatory baseline slowly; the trained anomaly models stay fixed.
            if level == "low" and vote == 0.0 and prof is not None:
                profile_meta, adapted = engine.adapt_baseline_summary(profile_meta, f)
                c.execute(
                    "UPDATE behavioral_profiles SET baseline_feature_summary=? WHERE profile_id=?",
                    (json.dumps(profile_meta), prof["profile_id"]),
                )
                if adapted:
                    print(f"[adaptation] applied a conservative baseline update for user {uid}")
            if level == "high":
                c.execute("UPDATE sessions SET status='reauth_required' WHERE session_id=?", (sid,))
                c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                          (sid, "high", engine.action_for("high"), ts))
                status, scoring = "reauth_required", False  # stop scoring, still record remaining windows
            elif level == "medium":
                if level_prev != "medium":
                    c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                              (sid, "medium", engine.action_for("medium"), ts))

                # Persistent medium risk must not leave a session elevated indefinitely.
                # Three consecutive scored medium windows require password re-authentication.
                recent_levels = c.execute(
                    "SELECT risk_level FROM risk_scores WHERE session_id=? AND score_id>? "
                    "ORDER BY score_id DESC LIMIT 3",
                    (sid, floor),
                ).fetchall()
                if len(recent_levels) == 3 and all(row["risk_level"] == "medium" for row in recent_levels):
                    c.execute("UPDATE sessions SET status='reauth_required' WHERE session_id=?", (sid,))
                    c.execute(
                        "INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                        (sid, "medium", "persistent_medium_risk_reauth", ts),
                    )
                    status, scoring = "reauth_required", False
            level_prev = level
    return {"mode": mode, "session_status": status, "new_windows": new_windows,
            "risk": latest or current_risk(c, sid, floor)}


def fit_profile(c, uid: int):
    """Train + save both models on a user's enrollment windows. Returns (profile_id, n_windows, models, summary).
    The feature set (6 basic or all 21) depends on how many windows the user has: see engine.features_for."""
    cols = ", ".join(f"fv.{f}" for f in engine.ALL_FEATURES)
    rows = c.execute(
        f"SELECT {cols} FROM feature_vectors fv JOIN sessions s ON s.session_id=fv.session_id "
        "WHERE s.user_id=? AND fv.phase='enrollment' ORDER BY fv.vector_id",
        (uid,),
    ).fetchall()
    if len(rows) < MIN_TRAIN_WINDOWS:
        raise HTTPException(400, f"Need at least {MIN_TRAIN_WINDOWS} enrollment windows, have {len(rows)}")
    names = engine.features_for(len(rows))
    X = np.array([[r[f] for f in names] for r in rows], dtype=float)
    models = engine.train_models(X, names=names)
    summary = {f: {"mean": float(X[:, i].mean()), "std": float(X[:, i].std())} for i, f in enumerate(names)}
    summary["_risk_thresholds"] = engine.calibrate_risk_thresholds(models, X)
    cur = c.execute(
        "INSERT INTO behavioral_profiles(user_id, baseline_feature_summary, n_windows, created_at) VALUES (?,?,?,?) RETURNING profile_id",
        (uid, json.dumps(summary), len(rows), now_iso()),
    )
    pid = cur.fetchone()["profile_id"]
    path = os.path.join(MODELS_DIR, f"user{uid}_profile{pid}.joblib")
    engine.save_models(path, models)
    c.execute("UPDATE behavioral_profiles SET model_path=? WHERE profile_id=?", (path, pid))
    return pid, len(rows), models, summary


FEATURE_VERSION = 3  # 3 = extended features (digraph, trigraph, key dwell, bursts, corrections)


def migrate_features():
    """Older databases hold features computed the old way. Raw keystrokes are stored, so recompute every
    window's features and retrain profiles, then close sessions left open by earlier versions."""
    with db() as c:
        if (c.execute("SELECT version FROM kd_schema_version LIMIT 1").fetchone()["version"] if USE_POSTGRES else c.execute("PRAGMA user_version").fetchone()[0]) >= FEATURE_VERSION:
            return
        rows = c.execute("SELECT vector_id, session_id, segment, start_idx FROM feature_vectors "
                         "ORDER BY session_id, segment, start_idx").fetchall()
        key, ev = None, []
        for r in rows:
            if (r["session_id"], r["segment"]) != key:
                key = (r["session_id"], r["segment"])
                ev = [(e["key_code"], e["press_time"], e["release_time"]) for e in c.execute(
                    "SELECT key_code, press_time, release_time FROM keystroke_events "
                    "WHERE session_id=? AND segment=? ORDER BY seq", key)]
            f = engine.extract_features(ev[r["start_idx"]: r["start_idx"] + engine.WINDOW_SIZE])
            sets = ", ".join(f"{k}=?" for k in engine.ALL_FEATURES)
            c.execute(f"UPDATE feature_vectors SET {sets} WHERE vector_id=?",
                      (*[f[k] for k in engine.ALL_FEATURES], r["vector_id"]))
        for u in c.execute("SELECT DISTINCT user_id FROM behavioral_profiles").fetchall():
            try:
                fit_profile(c, u["user_id"])
            except HTTPException:
                pass
        c.execute("UPDATE sessions SET status='closed', logout_time=? WHERE status != 'closed'", (now_iso(),))
        c.execute("UPDATE kd_schema_version SET version=?", (FEATURE_VERSION,)) if USE_POSTGRES else c.execute(f"PRAGMA user_version = {FEATURE_VERSION}")
        print(f"[migrate] recomputed {len(rows)} windows with {len(engine.ALL_FEATURES)} features; profiles retrained (feature mode: {engine.FEATURE_MODE})")


migrate_features()


# ----------------------------------------------------------------- Password policy + attempt limiter
PW_MIN, PW_MAX = 10, 64
DEFAULT_ADMIN_PASSWORD = "admin12345"
COMMON_PARTS = ["password", "passwrd", "qwerty", "letmein", "welcome", "iloveyou", "admin", "monkey", "dragon",
                "football", "baseball", "master", "login", "secret", "shadow", "sunshine", "princess", "trustno"]
PW_RULES = [
    ("length", f"{PW_MIN} to {PW_MAX} characters"),
    ("upper", "An uppercase letter (A-Z)"),
    ("lower", "A lowercase letter (a-z)"),
    ("digit", "A number (0-9)"),
    ("special", "A special character, for example ! @ # $ %"),
    ("nospace", "No spaces"),
    ("username", "Does not contain your username"),
    ("common", "Not a common or easily guessed word"),
    ("pattern", "No 3 identical characters in a row, and no runs like 1234 or abcd"),
]


def _has_run(pw: str) -> bool:
    for i in range(len(pw) - 3):
        chunk = pw[i:i + 4]
        if re.fullmatch(r"[A-Za-z0-9]{4}", chunk):
            d = [ord(chunk[k + 1]) - ord(chunk[k]) for k in range(3)]
            if d == [1, 1, 1] or d == [-1, -1, -1]:
                return True
    return False


def password_problems(pw: str, username: str = "") -> list:
    """Ids of the rules the password breaks. The website runs the same checks live; this one is the authority."""
    letters = re.sub(r"[^a-z]", "", pw.lower())
    bad = []
    if not (PW_MIN <= len(pw) <= PW_MAX) or len(pw.encode()) > 72:
        bad.append("length")
    if not re.search(r"[A-Z]", pw):
        bad.append("upper")
    if not re.search(r"[a-z]", pw):
        bad.append("lower")
    if not re.search(r"\d", pw):
        bad.append("digit")
    if not re.search(r"[^A-Za-z0-9\s]", pw):
        bad.append("special")
    if re.search(r"\s", pw):
        bad.append("nospace")
    if username and len(username) >= 3 and username.lower() in pw.lower():
        bad.append("username")
    if any(p in letters for p in COMMON_PARTS):
        bad.append("common")
    if re.search(r"(.)\1\1", pw) or _has_run(pw):
        bad.append("pattern")
    return bad


def require_strong(pw: str, username: str = ""):
    bad = password_problems(pw, username)
    if bad:
        text = dict(PW_RULES)
        raise HTTPException(400, "Password needs: " + "; ".join(text[b] for b in bad))


_attempts: dict = {}


def too_many(key: str, limit: int = 5, window: int = 300) -> bool:
    now = time.time()
    recent = [t for t in _attempts.get(key, []) if now - t < window]
    if recent:
        _attempts[key] = recent
    else:
        _attempts.pop(key, None)
    return len(recent) >= limit


def note_fail(key: str):
    # Keep the in-process limiter bounded during sustained invalid traffic.
    now = time.time()
    if len(_attempts) > 10000:
        for old_key, values in list(_attempts.items()):
            fresh = [stamp for stamp in values if now - stamp < 300]
            if fresh:
                _attempts[old_key] = fresh
            else:
                _attempts.pop(old_key, None)
    _attempts.setdefault(key, []).append(now)


def clear_fails(key: str):
    _attempts.pop(key, None)


def auth_attempt_keys(username: str, request: Request) -> tuple[str, str]:
    # Use the direct peer address; do not trust arbitrary X-Forwarded-For input.
    peer = request.client.host if request.client else "unknown"
    return ("login-user:" + username.strip().lower(), "login-ip:" + peer)


def auth_is_limited(keys: tuple[str, str]) -> bool:
    return too_many(keys[0]) or too_many(keys[1], limit=20)


def auth_note_failure(keys: tuple[str, str]):
    note_fail(keys[0])
    note_fail(keys[1])


def auth_clear_failures(keys: tuple[str, str]):
    clear_fails(keys[0])
    clear_fails(keys[1])


# ----------------------------------------------------------------- IAM
@app.get("/")
def root():
    return {"service": "Continuous Authentication API", "docs": "/docs"}


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/auth/register", status_code=201)
def register(body: Credentials, request: Request):
    peer = request.client.host if request.client else "unknown"
    registration_key = "register-ip:" + peer
    if too_many(registration_key, limit=5, window=600):
        raise HTTPException(429, "Too many registration attempts. Try again later.")
    if not USERNAME_RE.match(body.username):
        raise HTTPException(400, "Username: 3-32 chars, letters/digits/._- only")
    require_strong(body.password, body.username)
    # bcrypt is intentionally performed before acquiring a database connection.
    # Hashing is CPU-expensive; doing it inside the transaction needlessly holds
    # one of the small production connection-pool slots while no SQL is running.
    password_hash = hash_pw(body.password)
    try:
        with db() as c:
            t = now_iso()
            c.execute("INSERT INTO users(username, password_hash, created_at, password_changed_at) VALUES (?,?,?,?)",
                      (body.username, password_hash, t, t))
    except (sqlite3.IntegrityError, psycopg.IntegrityError if psycopg else sqlite3.IntegrityError):
        raise HTTPException(409, "Username already taken")
    note_fail(registration_key)
    return {"message": "Registered"}


@app.post("/auth/login")
def login(body: Credentials, request: Request):
    keys = auth_attempt_keys(body.username, request)
    if auth_is_limited(keys):
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    # Read the credential record, then release the pooled connection before
    # bcrypt verification. bcrypt is deliberately not weakened for speed.
    with db() as c:
        u = c.execute("SELECT user_id, username, role, password_hash FROM users WHERE username=?",
                      (body.username,)).fetchone()

    if u is None or not check_pw(body.password, u["password_hash"]):
        auth_note_failure(keys)
        raise HTTPException(401, "Invalid credentials")

    auth_clear_failures(keys)
    t = now_iso()
    with db() as c:
        # The account could have been deleted between credential verification
        # and session creation; confirm it still exists before creating a session.
        exists = c.execute("SELECT user_id FROM users WHERE user_id=?", (u["user_id"],)).fetchone()
        if exists is None:
            raise HTTPException(401, "Invalid credentials")
        # one open session per user: signing in again closes any earlier session of the same user
        c.execute("UPDATE sessions SET status='closed', logout_time=? WHERE user_id=? AND status != 'closed' AND kind='web'",
                  (t, u["user_id"]))
        cur = c.execute("INSERT INTO sessions(user_id, login_time, status, last_seen) VALUES (?,?, 'active', ?) RETURNING session_id",
                        (u["user_id"], t, t))
        sid = cur.fetchone()["session_id"]
        no = session_no(c, sid)
        must = u["role"] == "admin" and body.password == DEFAULT_ADMIN_PASSWORD
    return {"token": make_token(u["user_id"], sid), "session_id": sid, "session_no": no,
            "username": u["username"], "role": u["role"], "must_change_password": bool(must)}


@app.post("/auth/logout")
def logout(auth: dict = Depends(current)):
    with db() as c:
        c.execute("UPDATE sessions SET status='closed', logout_time=? WHERE session_id=?",
                  (now_iso(), auth["session_id"]))
    return {"message": "Session closed"}


@app.get("/auth/me")
def me(auth: dict = Depends(current)):
    return {"username": auth["username"], "role": auth["role"], "session_id": auth["session_id"], "status": auth["status"]}


@app.get("/sessions/current/status")
def current_session_status(auth: dict = Depends(current)):
    """Return the caller's session state and liveness metadata for the account UI."""
    with db() as c:
        row = c.execute("SELECT session_id, status, login_time, last_seen, last_heartbeat, kind "
                        "FROM sessions WHERE session_id=? AND user_id=?",
                        (auth["session_id"], auth["user_id"])).fetchone()
    if row is None:
        raise HTTPException(401, "Session no longer exists")
    data = dict(row)
    activity = session_activity_time(data)
    return {"session_id": data["session_id"], "status": data["status"], "kind": data["kind"],
            "login_time": data["login_time"], "last_activity": activity.isoformat(),
            "idle_seconds": idle_seconds(activity.isoformat()), "reauth_required": data["status"] == "reauth_required"}


@app.get("/auth/password-policy")
def password_policy():
    return {"min": PW_MIN, "max": PW_MAX, "rules": [{"id": i, "text": t} for i, t in PW_RULES],
            "common_parts": COMMON_PARTS}


@app.get("/auth/profile")
def account_profile(auth: dict = Depends(current)):
    uid, sid = auth["user_id"], auth["session_id"]
    with db() as c:
        u = c.execute("SELECT username, display_name, role, created_at, password_changed_at, password_hash FROM users WHERE user_id=?",
                      (uid,)).fetchone()
        total = c.execute("SELECT COUNT(*) AS n FROM sessions WHERE user_id=?", (uid,)).fetchone()["n"]
        prev = c.execute("SELECT login_time FROM sessions WHERE user_id=? AND session_id<? ORDER BY session_id DESC LIMIT 1",
                         (uid, sid)).fetchone()
        must = u["role"] == "admin" and check_pw(DEFAULT_ADMIN_PASSWORD, u["password_hash"])
    return {"username": u["username"], "display_name": u["display_name"] or "", "role": u["role"], "member_since": u["created_at"],
            "previous_sign_in": prev["login_time"] if prev else None, "sessions": total,
            "password_changed_at": u["password_changed_at"], "must_change_password": bool(must)}


class UpdateProfileBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    display_name: str = Field(default="", max_length=60)
    current_password: str = Field(min_length=1, max_length=256)


@app.put("/auth/profile")
def update_account_profile(body: UpdateProfileBody, auth: dict = Depends(current)):
    username = body.username.strip()
    display_name = body.display_name.strip()
    if not USERNAME_RE.fullmatch(username):
        raise HTTPException(400, "Username must be 3–32 characters and use only letters, numbers, dots, underscores or hyphens")
    if display_name and (len(display_name) < 2 or not re.search(r"[A-Za-z0-9]", display_name)):
        raise HTTPException(400, "Display name must contain at least 2 characters")
    uid = auth["user_id"]
    with db() as c:
        user = c.execute("SELECT username, password_hash FROM users WHERE user_id=?", (uid,)).fetchone()
        if user is None or not check_pw(body.current_password, user["password_hash"]):
            raise HTTPException(400, "Current password is incorrect")
        duplicate = c.execute("SELECT user_id FROM users WHERE LOWER(username)=LOWER(?) AND user_id<>?", (username, uid)).fetchone()
        if duplicate:
            raise HTTPException(409, "That username is already in use")
        c.execute("UPDATE users SET username=?, display_name=? WHERE user_id=?", (username, display_name, uid))
    return {"message": "Profile updated", "username": username, "display_name": display_name}


class ChangePassword(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class DeleteAccountBody(BaseModel):
    current_password: str
    confirm_username: str


@app.post("/auth/delete-account")
def delete_account(body: DeleteAccountBody, auth: dict = Depends(current)):
    """Permanently delete the signed-in user's account and all associated data."""
    uid, sid = auth["user_id"], auth["session_id"]
    if auth["role"] == "admin":
        raise HTTPException(403, "Administrator accounts cannot be deleted here")

    model_paths = []
    profile_ids = []
    with db() as c:
        user = c.execute("SELECT username, password_hash, role FROM users WHERE user_id=?", (uid,)).fetchone()
        if user is None:
            raise HTTPException(404, "Account not found")
        if user["role"] != "user":
            raise HTTPException(403, "Only user accounts can be deleted here")
        if body.confirm_username != user["username"]:
            raise HTTPException(400, "The username confirmation does not match")
        if not check_pw(body.current_password, user["password_hash"]):
            raise HTTPException(401, "Current password is incorrect")

        profiles = c.execute("SELECT profile_id, model_path FROM behavioral_profiles WHERE user_id=?", (uid,)).fetchall()
        for profile in profiles:
            profile_ids.append(profile["profile_id"])
            if profile["model_path"]:
                model_paths.append(profile["model_path"])

        # Remove dependent records explicitly so this works with both SQLite and Supabase
        # schemas, which intentionally keep their existing foreign-key definitions.
        c.execute("DELETE FROM alerts WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (uid,))
        c.execute("DELETE FROM risk_scores WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (uid,))
        c.execute("DELETE FROM feature_vectors WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (uid,))
        c.execute("DELETE FROM keystroke_events WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (uid,))
        c.execute("DELETE FROM behavioral_profiles WHERE user_id=?", (uid,))
        c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
        c.execute("DELETE FROM users WHERE user_id=?", (uid,))

    # Database deletion is committed before removing local model artifacts. Restrict
    # file deletion to MODELS_DIR so a corrupted DB path cannot target arbitrary files.
    models_root = os.path.realpath(MODELS_DIR)
    for model_path in model_paths:
        candidate = os.path.realpath(model_path)
        if os.path.commonpath([models_root, candidate]) == models_root and os.path.isfile(candidate):
            try:
                os.remove(candidate)
            except OSError as exc:
                print(f"[account-delete] could not remove model file {candidate}: {exc}")
    for profile_id in profile_ids:
        _model_cache.pop(profile_id, None)

    return {"message": "Account and associated data permanently deleted"}


@app.post("/auth/change-password")
def change_password(body: ChangePassword, auth: dict = Depends(current)):
    uid, sid = auth["user_id"], auth["session_id"]
    key = f"pw:{uid}"
    if too_many(key):
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    with db() as c:
        u = c.execute("SELECT username, password_hash FROM users WHERE user_id=?", (uid,)).fetchone()
        if not check_pw(body.current_password, u["password_hash"]):
            note_fail(key)
            raise HTTPException(401, "Current password is incorrect")
        clear_fails(key)
        if body.new_password == body.current_password:
            raise HTTPException(400, "The new password must be different from the current one")
        require_strong(body.new_password, u["username"])
        t = now_iso()
        c.execute("UPDATE users SET password_hash=?, password_changed_at=? WHERE user_id=?",
                  (hash_pw(body.new_password), t, uid))
        closed = c.execute("UPDATE sessions SET status='closed', logout_time=? WHERE user_id=? AND status != 'closed' "
                           "AND session_id != ?", (t, uid, sid)).rowcount
        c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                  (sid, "low", "password_changed", t))
    return {"message": "Password changed", "other_sessions_closed": closed}


# ----------------------------------------------------------------- System-wide agent
class AgentLogin(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=256)
    consent: bool = False
    device: str = Field(default="", max_length=40)


@app.post("/agent/login")
def agent_login(body: AgentLogin, request: Request):
    """Start an agent session (typing monitored across all applications). The user must give consent."""
    if not body.consent:
        raise HTTPException(400, "Consent is required before typing is monitored across applications")
    keys = auth_attempt_keys(body.username, request)
    if auth_is_limited(keys):
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")
    # Release the DB connection while bcrypt performs its deliberately expensive check.
    with db() as c:
        u = c.execute("SELECT user_id, username, role, password_hash FROM users WHERE username=?", (body.username,)).fetchone()
    if u is None or not check_pw(body.password, u["password_hash"]):
        auth_note_failure(keys)
        raise HTTPException(401, "Invalid credentials")
    auth_clear_failures(keys)
    if u["role"] != "user":
        raise HTTPException(403, "The agent is for user accounts")
    with db() as c:
        # Confirm the account still exists before opening an agent session.
        exists = c.execute("SELECT user_id FROM users WHERE user_id=?", (u["user_id"],)).fetchone()
        if exists is None:
            raise HTTPException(401, "Invalid credentials")
        t = now_iso()
        c.execute("UPDATE sessions SET status='closed', logout_time=? WHERE user_id=? AND status != 'closed' AND kind='agent'",
                  (t, u["user_id"]))
        device_label = (body.device or "Desktop").strip()[:40] or "Desktop"
        cur = c.execute("INSERT INTO sessions(user_id, login_time, status, last_seen, kind, last_heartbeat, device_label) "
                        "VALUES (?,?, 'active', ?, 'agent', ?, ?) RETURNING session_id",
                        (u["user_id"], t, t, t, device_label))
        sid = cur.fetchone()["session_id"]
        c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                  (sid, "low", "agent_started", t))
        no = session_no(c, sid)
    return {"token": make_token(u["user_id"], sid), "session_id": sid, "session_no": no, "username": u["username"]}


@app.post("/agent/heartbeat")
def agent_heartbeat(auth: dict = Depends(current)):
    """Record agent liveness and activity without changing its authentication state."""
    stamp = now_iso()
    with db() as c:
        c.execute("UPDATE sessions SET last_heartbeat=?, last_seen=? WHERE session_id=? AND kind='agent'",
                  (stamp, stamp, auth["session_id"]))
    return {"status": auth["status"], "server_time": stamp}


@app.get("/agent/status")
def agent_status(auth: dict = Depends(current)):
    """Is an agent currently running for this user? (the website uses it to avoid recording the same typing twice)"""
    with db() as c:
        r = c.execute("SELECT session_id, last_heartbeat FROM sessions WHERE user_id=? AND kind='agent' AND status != 'closed' "
                      "ORDER BY session_id DESC LIMIT 1", (auth["user_id"],)).fetchone()
    running = bool(r and r["last_heartbeat"] and idle_seconds(r["last_heartbeat"]) <= 60)
    return {"running": running, "session_id": r["session_id"] if r else None}


@app.post("/sessions/{session_id}/reauth")
def reauth(session_id: int, body: ReauthBody, auth: dict = Depends(current)):
    """Password re-check. Session returns to 'active' and the risk history restarts."""
    if session_id != auth["session_id"]:
        raise HTTPException(403, "Not your session")
    with db() as c:
        u = c.execute("SELECT password_hash FROM users WHERE user_id=?", (auth["user_id"],)).fetchone()
        if not check_pw(body.password, u["password_hash"]):
            raise HTTPException(401, "Wrong password")
        floor = c.execute("SELECT COALESCE(MAX(score_id),0) AS m FROM risk_scores WHERE session_id=?",
                          (session_id,)).fetchone()["m"]
        c.execute("UPDATE sessions SET status='active', risk_floor=? WHERE session_id=?", (floor, session_id))
        c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                  (session_id, "low", "reauthenticated", now_iso()))
    return {"status": "active"}


@app.post("/sessions/{session_id}/force-reauth")
def force_reauth(session_id: int, auth: dict = Depends(current)):
    """Manual test hook (the Security Module does this automatically on High risk)."""
    if session_id != auth["session_id"]:
        raise HTTPException(403, "Not your session")
    with db() as c:
        c.execute("UPDATE sessions SET status='reauth_required' WHERE session_id=?", (session_id,))
        c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                  (session_id, "high", "forced_reauth", now_iso()))
    return {"status": "reauth_required"}


# ----------------------------------------------------------------- Keystrokes + live pipeline
@app.post("/keystrokes")
def ingest(batch: Batch, auth: dict = Depends(current)):
    if auth["status"] != "active":
        raise HTTPException(423, "Re-authentication required")
    for e in batch.events:
        if e.release_time < e.press_time:
            raise HTTPException(400, "release_time before press_time")
    sid = auth["session_id"]
    with db() as c:
        last = c.execute(
            "SELECT COALESCE(MAX(seq), -1) AS s, COALESCE(MAX(segment), -1) AS g FROM keystroke_events WHERE session_id=?",
            (sid,),
        ).fetchone()
        seq0 = last["s"] + 1
        segment = last["g"] + 1 if (batch.new_segment or last["g"] == -1) else last["g"]
        c.executemany(
            "INSERT INTO keystroke_events(session_id, segment, seq, key_code, press_time, release_time) VALUES (?,?,?,?,?,?)",
            [(sid, segment, seq0 + i, e.key_code, e.press_time, e.release_time) for i, e in enumerate(batch.events)],
        )
        total = c.execute("SELECT COUNT(*) AS n FROM keystroke_events WHERE session_id=?", (sid,)).fetchone()["n"]
        c.execute("UPDATE sessions SET last_seen=? WHERE session_id=?", (now_iso(), sid))
        result = process_windows(c, sid, auth["user_id"])
    return {"stored": len(batch.events), "segment": segment, "total_events": total, **result}


@app.get("/sessions/current/stats")
def stats(auth: dict = Depends(current)):
    with db() as c:
        segs = c.execute("SELECT COUNT(DISTINCT segment) AS n, COUNT(*) AS e FROM keystroke_events WHERE session_id=?",
                         (auth["session_id"],)).fetchone()
        wins = c.execute("SELECT COUNT(*) AS n FROM feature_vectors WHERE session_id=?",
                         (auth["session_id"],)).fetchone()["n"]
        status = c.execute("SELECT status FROM sessions WHERE session_id=?", (auth["session_id"],)).fetchone()["status"]
    return {"session_id": auth["session_id"], "status": status, "event_count": segs["e"],
            "segments": segs["n"], "windows_formed": wins}


@app.get("/keystrokes/recent")
def recent(limit: int = 15, auth: dict = Depends(current)):
    limit = max(1, min(limit, 100))
    with db() as c:
        rows = c.execute(
            "SELECT event_id, segment, seq, key_code, press_time, release_time FROM keystroke_events "
            "WHERE session_id=? ORDER BY event_id DESC LIMIT ?",
            (auth["session_id"], limit),
        ).fetchall()
    return [dict(r) for r in rows]


# ----------------------------------------------------------------- Profile (enrollment + training)
@app.get("/profile")
def profile_status(auth: dict = Depends(current)):
    with db() as c:
        n = c.execute(
            "SELECT COUNT(*) AS n FROM feature_vectors fv JOIN sessions s ON s.session_id=fv.session_id "
            "WHERE s.user_id=? AND fv.phase='enrollment'",
            (auth["user_id"],),
        ).fetchone()["n"]
        p = latest_profile(c, auth["user_id"])
        if p is not None and int(p["n_windows"]) < MIN_TRAIN_WINDOWS:
            p = None
    nfeat = None
    if p is not None:
        nfeat = len(get_models(p).get("features") or engine.BASIC_FEATURES)
    try:
        profile_summary = json.loads(p["baseline_feature_summary"] or "{}") if p else {}
    except (TypeError, ValueError):
        profile_summary = {}
    adaptation = profile_summary.get("_adaptation", {})
    pending = int(adaptation.get("pending_count", 0) or 0)
    batches = int(adaptation.get("batches_applied", 0) or 0)
    accepted = int(adaptation.get("accepted_windows", 0) or 0)
    drift_status = "not_active"
    if p is not None:
        drift_status = "collecting" if pending else ("adjusted" if batches else "stable")
    return {"enrolled": p is not None, "enrollment_windows": n, "min_windows": MIN_TRAIN_WINDOWS,
            "trained_at": p["created_at"] if p else None, "trained_on": p["n_windows"] if p else None,
            "model_features": nfeat, "extended_from": engine.EXTENDED_MIN_WINDOWS,
            "risk_thresholds": profile_summary.get("_risk_thresholds", {}),
            "adaptation": {"status": drift_status, "accepted_windows": accepted,
                           "pending_windows": pending, "batch_size": 50,
                           "batches_applied": batches,
                           "description": "Only low-risk windows accepted by both anomaly models can contribute. The ML models are not retrained during adaptation."}}


@app.post("/profile/train")
def train_profile(auth: dict = Depends(current)):
    """Train Isolation Forest + One-Class SVM on this user's enrollment windows only."""
    with db() as c:
        pid, n, models, summary = fit_profile(c, auth["user_id"])
        floor = c.execute("SELECT COALESCE(MAX(score_id),0) AS m FROM risk_scores WHERE session_id=?",
                          (auth["session_id"],)).fetchone()["m"]
        c.execute("UPDATE sessions SET risk_floor=? WHERE session_id=?", (floor, auth["session_id"]))
    _model_cache[pid] = models
    return {"trained": True, "windows": n, "summary": summary}


# ----------------------------------------------------------------- Risk + alerts (for the UI)
@app.get("/sessions/current/risk")
def risk(limit: int = 40, auth: dict = Depends(current)):
    limit = max(1, min(limit, 200))
    sid = auth["session_id"]
    with db() as c:
        floor = c.execute("SELECT risk_floor FROM sessions WHERE session_id=?", (sid,)).fetchone()["risk_floor"]
        prof = latest_profile(c, auth["user_id"])
        if prof is not None and int(prof["n_windows"]) < MIN_TRAIN_WINDOWS:
            prof = None
        tl = c.execute(
            "SELECT window_number, risk_level, anomaly_ratio, window_label, timestamp FROM risk_scores "
            "WHERE session_id=? ORDER BY score_id DESC LIMIT ?",
            (sid, limit),
        ).fetchall()
        al = c.execute(
            "SELECT risk_level, action_taken, timestamp FROM alerts WHERE session_id=? ORDER BY alert_id DESC LIMIT 10",
            (sid,),
        ).fetchall()
        cur = current_risk(c, sid, floor)
    return {"mode": "monitoring" if prof else "enrollment", "current": cur,
            "timeline": [dict(r) for r in tl][::-1], "alerts": [dict(r) for r in al]}


# ----------------------------------------------------------------- Admin dashboard API
STALE_MINUTES = 30   # open sessions with no typing for this long are closed automatically
IDLE_SECONDS = 90    # shown as Idle in the dashboard after this long without typing


def session_no(c, session_id: int) -> int:
    """Per-user session number: Sara's 1st session is 1, her 2nd is 2, whatever other users did in between.
    (session_id is the global database id and is not shown to people.)"""
    return c.execute("SELECT COUNT(*) AS n FROM sessions s2 WHERE s2.user_id=(SELECT user_id FROM sessions WHERE session_id=?) "
                     "AND s2.session_id<=?", (session_id, session_id)).fetchone()["n"]


def idle_seconds(ts):
    if not ts:
        return 0
    t = datetime.datetime.fromisoformat(ts)
    if t.tzinfo is None:
        t = t.replace(tzinfo=datetime.timezone.utc)
    return max(0, int((datetime.datetime.now(datetime.timezone.utc) - t).total_seconds()))


def session_activity_time(row):
    """Choose the correct liveness clock for a session without database-specific SQL."""
    candidates = [row.get("last_seen"), row.get("last_heartbeat") if row.get("kind") == "agent" else None,
                  row.get("login_time")]
    parsed = []
    for value in candidates:
        if not value:
            continue
        try:
            stamp = datetime.datetime.fromisoformat(value)
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=datetime.timezone.utc)
            parsed.append(stamp)
        except (TypeError, ValueError):
            continue
    return max(parsed) if parsed else datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)


def close_stale_sessions(c):
    """Close abandoned sessions using portable Python timestamp comparisons."""
    rows = c.execute("SELECT session_id, login_time, last_seen, last_heartbeat, kind "
                     "FROM sessions WHERE status != 'closed'").fetchall()
    now = datetime.datetime.now(datetime.timezone.utc)
    stale_ids = []
    for row in rows:
        data = dict(row)
        age = (now - session_activity_time(data)).total_seconds()
        timeout = 120 if data.get("kind") == "agent" else STALE_MINUTES * 60
        if age > timeout:
            stale_ids.append(data["session_id"])
    if stale_ids:
        stamp = now_iso()
        c.executemany("UPDATE sessions SET status='closed', logout_time=? WHERE session_id=? AND status != 'closed'",
                      [(stamp, sid) for sid in stale_ids])
    return len(stale_ids)


@app.get("/admin/overview")
def admin_overview(_: dict = Depends(admin_only)):
    with db() as c:
        q = lambda sql: next(iter(c.execute(sql).fetchone().values())) if USE_POSTGRES else c.execute(sql).fetchone()[0]
        return {
            "users": q("SELECT COUNT(*) FROM users WHERE role='user'"),
            "enrolled": q("SELECT COUNT(DISTINCT user_id) FROM behavioral_profiles"),
            "active_sessions": q("SELECT COUNT(*) FROM sessions s JOIN users u ON u.user_id=s.user_id "
                                 "WHERE u.role='user' AND s.status IN ('active','reauth_required')"),
            "locked_sessions": q("SELECT COUNT(*) FROM sessions s JOIN users u ON u.user_id=s.user_id "
                                 "WHERE u.role='user' AND s.status='reauth_required'"),
            "events": q("SELECT COUNT(*) FROM keystroke_events"),
            "windows": q("SELECT COUNT(*) FROM feature_vectors"),
            "high_alerts": q("SELECT COUNT(*) FROM alerts WHERE risk_level='high'"),
        }


@app.get("/admin/devices")
def admin_devices(_: dict = Depends(admin_only)):
    """Return desktop-agent sessions with heartbeat-derived health; no device fingerprint is collected."""
    with db() as c:
        rows = c.execute(
            "SELECT s.session_id, s.user_id, u.username, s.status, s.login_time, s.logout_time, "
            "s.last_heartbeat, s.device_label, "
            "(SELECT COUNT(*) FROM keystroke_events k WHERE k.session_id=s.session_id) AS events, "
            "(SELECT COUNT(*) FROM feature_vectors f WHERE f.session_id=s.session_id) AS windows, "
            "r.risk_level AS latest_risk_level, r.anomaly_ratio AS latest_anomaly_ratio "
            "FROM sessions s JOIN users u ON u.user_id=s.user_id "
            "LEFT JOIN risk_scores r ON r.score_id=(SELECT MAX(r2.score_id) FROM risk_scores r2 "
            "WHERE r2.session_id=s.session_id AND r2.score_id>s.risk_floor) "
            "WHERE u.role='user' AND s.kind='agent' ORDER BY s.session_id DESC LIMIT 200"
        ).fetchall()
    devices = []
    for row in rows:
        item = dict(row)
        heartbeat_age = idle_seconds(item["last_heartbeat"]) if item.get("last_heartbeat") else None
        item["heartbeat_age_seconds"] = heartbeat_age
        item["health"] = ("ended" if item["status"] == "closed" else
                          "online" if heartbeat_age is not None and heartbeat_age <= 60 else
                          "disconnected")
        item["risk"] = ({"level": item.pop("latest_risk_level"),
                         "ratio": item.pop("latest_anomaly_ratio")}
                        if item.get("latest_risk_level") else None)
        item.pop("latest_risk_level", None)
        item.pop("latest_anomaly_ratio", None)
        devices.append(item)
    return {"devices": devices,
            "summary": {"total": len(devices),
                        "online": sum(1 for d in devices if d["health"] == "online"),
                        "disconnected": sum(1 for d in devices if d["health"] == "disconnected" and d["status"] != "closed"),
                        "ended": sum(1 for d in devices if d["health"] == "ended")},
            "heartbeat_timeout_seconds": 60,
            "note": "Online means a heartbeat arrived within 60 seconds. Disconnected means the session is still open but its heartbeat is stale. A session-specific record is shown; no persistent hardware fingerprint is collected."}


@app.get("/admin/analytics")
def admin_analytics(days: int = 14, _: dict = Depends(admin_only)):
    """Aggregated risk trends and per-user stability indicators; never returns typed text."""
    if days not in (7, 14, 30, 90):
        raise HTTPException(status_code=400, detail="days must be one of 7, 14, 30 or 90")
    with db() as c:
        daily = c.execute(
            "SELECT substr(r.timestamp,1,10) AS day, "
            "SUM(CASE WHEN r.risk_level='low' THEN 1 ELSE 0 END) AS low, "
            "SUM(CASE WHEN r.risk_level='medium' THEN 1 ELSE 0 END) AS medium, "
            "SUM(CASE WHEN r.risk_level='high' THEN 1 ELSE 0 END) AS high, "
            "COUNT(*) AS total "
            "FROM risk_scores r JOIN sessions s ON s.session_id=r.session_id "
            "JOIN users u ON u.user_id=s.user_id WHERE u.role='user' "
            "AND r.timestamp >= ? GROUP BY substr(r.timestamp,1,10) ORDER BY day ASC",
            ((datetime.datetime.now(datetime.timezone.utc)-datetime.timedelta(days=days-1)).isoformat(timespec="seconds"),)
        ).fetchall()
        user_rows = c.execute(
            "SELECT u.user_id, u.username, COUNT(x.score_id) AS scored_windows, "
            "SUM(CASE WHEN x.risk_level='low' THEN 1 ELSE 0 END) AS low_windows, "
            "SUM(CASE WHEN x.risk_level='medium' THEN 1 ELSE 0 END) AS medium_windows, "
            "SUM(CASE WHEN x.risk_level='high' THEN 1 ELSE 0 END) AS high_windows, "
            "AVG(x.anomaly_ratio) AS avg_anomaly_ratio "
            "FROM users u LEFT JOIN risk_scores x ON x.score_id IN ("
            " SELECT r.score_id FROM risk_scores r JOIN sessions sx ON sx.session_id=r.session_id "
            " WHERE sx.user_id=u.user_id ORDER BY r.score_id DESC LIMIT 30) "
            "WHERE u.role='user' GROUP BY u.user_id,u.username ORDER BY LOWER(u.username)"
        ).fetchall()
        users = []
        for row in user_rows:
            d = dict(row)
            total = int(d.get("scored_windows") or 0)
            low = int(d.get("low_windows") or 0)
            medium = int(d.get("medium_windows") or 0)
            high = int(d.get("high_windows") or 0)
            # Stability is a descriptive indicator over available recent scored windows,
            # not an identity-confidence score or a replacement for the risk engine.
            d["stability_percent"] = round((low / total) * 100, 1) if total else None
            d["stability_label"] = ("Insufficient data" if total < 5 else
                                     "Stable" if low / total >= .8 else
                                     "Variable" if high / total < .2 else "Unstable")
            d["avg_anomaly_ratio"] = round(float(d["avg_anomaly_ratio"] or 0), 3)
            users.append(d)
    trends = [dict(r) for r in daily]
    totals = {"low": sum(int(r.get("low") or 0) for r in trends),
              "medium": sum(int(r.get("medium") or 0) for r in trends),
              "high": sum(int(r.get("high") or 0) for r in trends)}
    totals["total"] = totals["low"] + totals["medium"] + totals["high"]
    totals["high_percent"] = round((totals["high"] / totals["total"]) * 100, 1) if totals["total"] else 0
    return {"days": days, "daily_trends": trends, "summary": totals, "user_stability": users,
            "window_scope": "Up to the latest 30 scored windows per user across sessions",
            "stability_note": "Descriptive history only; authentication decisions continue to use the existing risk engine."}


@app.get("/admin/reports/analytics.csv")
def admin_analytics_report(days: int = 14, auth: dict = Depends(admin_only)):
    data = admin_analytics(days=days, _=auth)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Date", "Low risk windows", "Medium risk windows", "High risk windows", "Total scored windows", "High risk percent"])
    for row in data["daily_trends"]:
        total = int(row.get("total") or 0)
        high = int(row.get("high") or 0)
        writer.writerow([row.get("day"), row.get("low", 0), row.get("medium", 0), high, total,
                         round((high / total) * 100, 1) if total else 0])
    writer.writerow([])
    writer.writerow(["SUMMARY", "Low", data["summary"]["low"], "Medium", data["summary"]["medium"],
                     "High", data["summary"]["high"], "Total", data["summary"]["total"],
                     "High risk percent", data["summary"]["high_percent"]])
    output.seek(0)
    filename = f"keystroke_risk_analytics_{days}days.csv"
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.get("/admin/intelligence")
def admin_intelligence(_: dict = Depends(admin_only)):
    """Cross-session security history for administrators; contains no typed text."""
    cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=30)).isoformat(timespec="seconds")
    with db() as c:
        # Aggregate scores and alerts independently. Joining both raw tables together
        # multiplies rows and inflates alert/re-authentication counts.
        per_user = c.execute(
            "SELECT u.user_id, u.username, "
            "COALESCE((SELECT COUNT(DISTINCT s.session_id) FROM sessions s "
            "JOIN risk_scores r ON r.session_id=s.session_id "
            "WHERE s.user_id=u.user_id AND r.timestamp>=? AND r.risk_level='high'),0) AS high_risk_sessions, "
            "COALESCE((SELECT COUNT(*) FROM alerts a JOIN sessions sa ON sa.session_id=a.session_id "
            "WHERE sa.user_id=u.user_id AND a.timestamp>=? AND a.action_taken LIKE '%reauth%'),0) AS reauth_events, "
            "COALESCE((SELECT COUNT(DISTINCT s2.session_id) FROM sessions s2 "
            "JOIN risk_scores r2 ON r2.session_id=s2.session_id WHERE s2.user_id=u.user_id AND r2.timestamp>=?),0) AS sessions_with_activity, "
            "(SELECT MAX(r3.timestamp) FROM sessions s3 JOIN risk_scores r3 ON r3.session_id=s3.session_id "
            "WHERE s3.user_id=u.user_id AND r3.timestamp>=? AND r3.risk_level='high') AS last_high_risk "
            "FROM users u WHERE u.role='user' ORDER BY high_risk_sessions DESC, reauth_events DESC, u.username",
            (cutoff, cutoff, cutoff, cutoff),
        ).fetchall()
        users = []
        for row in per_user:
            item = dict(row)
            item["high_risk_sessions"] = int(item.get("high_risk_sessions") or 0)
            item["reauth_events"] = int(item.get("reauth_events") or 0)
            item["sessions_with_activity"] = int(item.get("sessions_with_activity") or 0)
            item["pattern"] = ("Recurring high-risk sessions" if item["high_risk_sessions"] >= 2 else
                                "Single high-risk session" if item["high_risk_sessions"] == 1 else
                                "Repeated re-authentication" if item["reauth_events"] >= 2 else "No recurring pattern observed")
            users.append(item)
        history = c.execute(
            "SELECT a.alert_id, a.risk_level, a.action_taken, a.timestamp, s.session_id, u.username, "
            "(SELECT COUNT(*) FROM sessions s2 WHERE s2.user_id=s.user_id AND s2.session_id<=s.session_id) AS session_no "
            "FROM alerts a JOIN sessions s ON s.session_id=a.session_id JOIN users u ON u.user_id=s.user_id "
            "WHERE u.role='user' AND a.timestamp>=? ORDER BY a.alert_id DESC LIMIT 100",
            (cutoff,),
        ).fetchall()
        summary = c.execute(
            "SELECT COUNT(*) AS alerts, "
            "SUM(CASE WHEN a.risk_level='high' THEN 1 ELSE 0 END) AS high_alerts, "
            "SUM(CASE WHEN a.action_taken LIKE '%reauth%' THEN 1 ELSE 0 END) AS reauth_events "
            "FROM alerts a JOIN sessions s ON s.session_id=a.session_id JOIN users u ON u.user_id=s.user_id "
            "WHERE u.role='user' AND a.timestamp>=?", (cutoff,)
        ).fetchone()
    return {"period_days": 30, "summary": {k: int(summary[k] or 0) for k in ("alerts", "high_alerts", "reauth_events")},
            "users": users, "history": [dict(row) for row in history],
            "note": "Patterns are descriptive signals from recorded risk scores and alerts, not proof of account compromise or user identity."}


@app.get("/admin/behavioral-intelligence")
def admin_behavioral_intelligence(_: dict = Depends(admin_only)):
    """Compare recent monitoring-window feature distributions with each enrolled baseline.

    This is an explainability/monitoring aid only. It never changes the authentication
    risk decision, retrains models, or returns typed text or raw key events.
    """
    import statistics
    results = []
    with db() as c:
        profiles = c.execute(
            "SELECT u.user_id, u.username, p.baseline_feature_summary, p.n_windows "
            "FROM users u JOIN behavioral_profiles p ON p.profile_id=("
            "SELECT MAX(p2.profile_id) FROM behavioral_profiles p2 WHERE p2.user_id=u.user_id) "
            "WHERE u.role='user' ORDER BY LOWER(u.username)"
        ).fetchall()
        for profile in profiles:
            try:
                baseline = json.loads(profile["baseline_feature_summary"] or "{}")
            except (TypeError, ValueError):
                baseline = {}
            feature_names = [name for name in engine.ALL_FEATURES if name in baseline
                             and isinstance(baseline[name], dict)
                             and baseline[name].get("mean") is not None
                             and baseline[name].get("std") is not None]
            if not feature_names:
                results.append({"user_id": profile["user_id"], "username": profile["username"],
                                "windows": 0, "sessions": 0, "status": "Baseline unavailable",
                                "drift_score": None, "top_feature": None, "session_drift_count": 0})
                continue
            cols = ", ".join(f"fv.{name}" for name in feature_names)
            rows = c.execute(
                f"SELECT fv.session_id, fv.vector_id, {cols} FROM feature_vectors fv "
                "JOIN sessions s ON s.session_id=fv.session_id "
                "WHERE s.user_id=? AND fv.phase='monitoring' ORDER BY fv.vector_id DESC LIMIT 30",
                (profile["user_id"],),
            ).fetchall()
            if len(rows) < 5:
                results.append({"user_id": profile["user_id"], "username": profile["username"],
                                "windows": len(rows), "sessions": len({r["session_id"] for r in rows}),
                                "status": "Insufficient data", "drift_score": None,
                                "top_feature": None, "session_drift_count": 0})
                continue
            deviations = {}
            session_values = {}
            for name in feature_names:
                values = [float(r[name]) for r in rows if r[name] is not None]
                if not values:
                    continue
                mean = float(baseline[name]["mean"])
                std = max(abs(float(baseline[name]["std"] or 0)), 1e-6)
                deviations[name] = abs(statistics.median(values) - mean) / std
            for row in rows:
                session_values.setdefault(row["session_id"], []).append(row)
            session_drift_count = 0
            for session_rows in session_values.values():
                scores = []
                for name in feature_names:
                    values = [float(r[name]) for r in session_rows if r[name] is not None]
                    if values:
                        std = max(abs(float(baseline[name]["std"] or 0)), 1e-6)
                        scores.append(abs(statistics.median(values) - float(baseline[name]["mean"])) / std)
                if scores and sum(scores) / len(scores) >= 1.5:
                    session_drift_count += 1
            score = (sum(deviations.values()) / len(deviations)) if deviations else 0.0
            top = max(deviations, key=deviations.get) if deviations else None
            status = ("Elevated cross-session deviation" if score >= 1.5 and session_drift_count >= 2 else
                      "Elevated recent deviation" if score >= 1.5 else "Within observed baseline range")
            results.append({"user_id": profile["user_id"], "username": profile["username"],
                            "windows": len(rows), "sessions": len(session_values), "status": status,
                            "drift_score": round(score, 2), "top_feature": top,
                            "top_feature_deviation": round(deviations[top], 2) if top else None,
                            "session_drift_count": session_drift_count})
    results.sort(key=lambda item: (item["drift_score"] is not None, item["drift_score"] or -1), reverse=True)
    return {"users": results, "window_scope": "Up to the latest 30 monitoring windows per enrolled user",
            "threshold": "Descriptive deviation score of 1.5 baseline standard deviations; not an authentication threshold",
            "note": "Behavioural deviation can reflect normal changes such as fatigue, device, keyboard, or environment. This report does not identify a person or change session risk decisions."}


@app.get("/admin/model-reliability")
def admin_model_reliability(_: dict = Depends(admin_only)):
    """Evidence and trend diagnostics for enrolled profiles; never changes live decisions."""
    import statistics
    output = []
    with db() as c:
        profiles = c.execute(
            "SELECT u.user_id, u.username, p.baseline_feature_summary, p.n_windows "
            "FROM users u JOIN behavioral_profiles p ON p.profile_id=("
            "SELECT MAX(p2.profile_id) FROM behavioral_profiles p2 WHERE p2.user_id=u.user_id) "
            "WHERE u.role='user' ORDER BY LOWER(u.username)"
        ).fetchall()
        for profile in profiles:
            try:
                baseline = json.loads(profile["baseline_feature_summary"] or "{}")
            except (TypeError, ValueError):
                baseline = {}
            names = [n for n in engine.ALL_FEATURES if n in baseline and isinstance(baseline[n], dict)
                     and baseline[n].get("mean") is not None and baseline[n].get("std") is not None]
            rows = []
            if names:
                cols = ", ".join(f"fv.{n}" for n in names)
                rows = c.execute(
                    f"SELECT fv.session_id, fv.vector_id, {cols} FROM feature_vectors fv "
                    "JOIN sessions s ON s.session_id=fv.session_id "
                    "WHERE s.user_id=? AND fv.phase='monitoring' ORDER BY fv.vector_id DESC LIMIT 30",
                    (profile["user_id"],),
                ).fetchall()
            score_rows = c.execute(
                "SELECT r.vote FROM risk_scores r JOIN sessions s ON s.session_id=r.session_id "
                "WHERE s.user_id=? ORDER BY r.score_id DESC LIMIT 30", (profile["user_id"],)
            ).fetchall()
            n = len(rows)
            # Rows arrive newest-first. Compare the newest half with the preceding half.
            recent = rows[:15]
            previous = rows[15:30]
            shifts = {}
            if len(recent) >= 5 and len(previous) >= 5:
                for name in names:
                    old = [float(r[name]) for r in previous if r[name] is not None]
                    new = [float(r[name]) for r in recent if r[name] is not None]
                    if old and new:
                        std = max(abs(float(baseline[name].get("std") or 0)), 1e-6)
                        shifts[name] = abs(statistics.median(new) - statistics.median(old)) / std
            top = max(shifts, key=shifts.get) if shifts else None
            trend = (sum(shifts.values()) / len(shifts)) if shifts else None
            votes = [float(r["vote"]) for r in score_rows if r["vote"] is not None]
            decisive = sum(1 for v in votes if abs(v) < 1e-9 or abs(v-1.0) < 1e-9)
            mixed = sum(1 for v in votes if 0.0 < v < 1.0)
            evidence = ("Sufficient recent evidence" if n >= 20 and len(votes) >= 10 else
                        "Limited evidence" if n >= 5 or len(votes) >= 3 else "Insufficient evidence")
            trend_label = ("No trend comparison" if trend is None else
                           "Notable recent shift" if trend >= 1.0 else "No notable recent shift")
            output.append({
                "user_id": profile["user_id"], "username": profile["username"],
                "enrollment_windows": int(profile["n_windows"] or 0),
                "monitoring_windows": n, "monitoring_sessions": len({r["session_id"] for r in rows}),
                "scored_windows": len(votes), "decisive_model_votes": decisive,
                "mixed_model_votes": mixed,
                "decisive_vote_percent": round(decisive / len(votes) * 100, 1) if votes else None,
                "evidence_status": evidence, "trend_score": round(trend, 2) if trend is not None else None,
                "trend_status": trend_label, "most_shifted_feature": top,
                "feature_shift": round(shifts[top], 2) if top else None,
            })
    output.sort(key=lambda x: (x["trend_score"] is not None, x["trend_score"] or -1), reverse=True)
    return {"users": output, "scope": "Up to 30 latest monitoring windows and 30 latest scored votes per enrolled user",
            "note": "Evidence and trend diagnostics only. A decisive vote is a model vote of 0 or 1; a mixed vote is 0.5. These are not calibrated probabilities, identity confidence, or accuracy measurements. No authentication thresholds or model parameters are changed."}


@app.get("/admin/response-guidance")
def admin_response_guidance(_: dict = Depends(admin_only)):
    """Advisory session-response guidance from recent recorded risk activity.

    This endpoint does not trigger re-authentication, lock sessions, or alter risk decisions.
    """
    cutoff = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=7)).isoformat(timespec="seconds")
    with db() as c:
        rows = c.execute(
            "SELECT s.session_id, s.user_id, u.username, s.status, s.login_time, s.last_seen, "
            "COALESCE((SELECT COUNT(*) FROM risk_scores r WHERE r.session_id=s.session_id AND r.timestamp>=?),0) AS scored_windows, "
            "COALESCE((SELECT COUNT(*) FROM risk_scores r WHERE r.session_id=s.session_id AND r.timestamp>=? AND r.risk_level='high'),0) AS high_windows, "
            "COALESCE((SELECT COUNT(*) FROM risk_scores r WHERE r.session_id=s.session_id AND r.timestamp>=? AND r.risk_level='medium'),0) AS medium_windows, "
            "(SELECT r2.risk_level FROM risk_scores r2 WHERE r2.session_id=s.session_id ORDER BY r2.score_id DESC LIMIT 1) AS latest_risk, "
            "COALESCE((SELECT COUNT(*) FROM alerts a WHERE a.session_id=s.session_id AND a.timestamp>=? AND a.action_taken LIKE '%reauth%'),0) AS reauth_events "
            "FROM sessions s JOIN users u ON u.user_id=s.user_id "
            "WHERE u.role='user' AND (s.login_time>=? OR s.last_seen>=?) "
            "ORDER BY s.session_id DESC LIMIT 100",
            (cutoff, cutoff, cutoff, cutoff, cutoff, cutoff),
        ).fetchall()
    sessions_out = []
    for row in rows:
        item = dict(row)
        high = int(item.get("high_windows") or 0)
        medium = int(item.get("medium_windows") or 0)
        reauth = int(item.get("reauth_events") or 0)
        if high >= 3 or reauth >= 2:
            guidance, priority = "Administrator review recommended", "Review"
            reason = "Repeated high-risk evidence or re-authentication events"
        elif high >= 1 or item.get("latest_risk") == "high":
            guidance, priority = "Verify the session before allowing sensitive activity", "Verify"
            reason = "High-risk evidence was recorded"
        elif medium >= 5:
            guidance, priority = "Continue monitoring and review if the pattern persists", "Monitor"
            reason = "Repeated medium-risk evidence"
        else:
            guidance, priority = "Continue normal monitoring", "Observe"
            reason = "No repeated elevated-risk pattern in the available recent evidence"
        item.update({
            "scored_windows": int(item.get("scored_windows") or 0),
            "high_windows": high, "medium_windows": medium, "reauth_events": reauth,
            "priority": priority, "guidance": guidance, "reason": reason,
        })
        sessions_out.append(item)
    counts = {key: sum(1 for item in sessions_out if item["priority"] == key)
              for key in ("Review", "Verify", "Monitor", "Observe")}
    return {
        "period_days": 7,
        "summary": {"sessions": len(sessions_out), **{key.lower(): value for key, value in counts.items()}},
        "sessions": sessions_out,
        "note": "Advisory guidance only. No automatic re-authentication, session lock, threshold change, or model update is performed.",
    }


@app.get("/admin/sessions")
def admin_sessions(limit: int = 50, _: dict = Depends(admin_only)):
    limit = max(1, min(limit, 200))
    with db() as c:
        close_stale_sessions(c)
        rows = c.execute(
            "SELECT s.session_id, s.user_id, u.username, s.status, s.login_time, s.logout_time, s.risk_floor, s.last_seen, s.last_heartbeat, s.kind, "
            "(SELECT COUNT(*) FROM sessions s2 WHERE s2.user_id=s.user_id AND s2.session_id<=s.session_id) AS session_no, "
            "(SELECT COUNT(*) FROM keystroke_events k WHERE k.session_id=s.session_id) AS events, "
            "(SELECT COUNT(*) FROM feature_vectors f WHERE f.session_id=s.session_id) AS windows, "
            "EXISTS(SELECT 1 FROM behavioral_profiles b WHERE b.user_id=s.user_id) AS enrolled, "
            "r.risk_level AS latest_risk_level, r.anomaly_ratio AS latest_anomaly_ratio, "
            "r.window_label AS latest_window_label, r.window_number AS latest_window_number "
            "FROM sessions s JOIN users u ON u.user_id=s.user_id "
            "LEFT JOIN risk_scores r ON r.score_id=(SELECT MAX(r2.score_id) FROM risk_scores r2 "
            "WHERE r2.session_id=s.session_id AND r2.score_id>s.risk_floor) "
            "WHERE u.role='user' ORDER BY (s.status='closed'), s.session_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["enrolled"] = bool(d["enrolled"])
            d["risk"] = ({
                "window_number": d.pop("latest_window_number"),
                "level": d.pop("latest_risk_level"),
                "ratio": d.pop("latest_anomaly_ratio"),
                "label": d.pop("latest_window_label"),
            } if d["enrolled"] and d.get("latest_risk_level") is not None else None)
            d["idle_seconds"] = idle_seconds(session_activity_time(d).isoformat())
            d["timeline"] = []
            del d["risk_floor"]
            out.append(d)
    return out


@app.get("/admin/sessions/{session_id}/timeline")
def admin_timeline(session_id: int, _: dict = Depends(admin_only)):
    with db() as c:
        s = c.execute("SELECT s.session_id, s.user_id, s.risk_floor, s.last_seen, s.login_time, s.kind, u.username, s.status FROM sessions s "
                      "JOIN users u ON u.user_id=s.user_id WHERE s.session_id=?", (session_id,)).fetchone()
        if s is None:
            raise HTTPException(404, "No such session")
        tl = c.execute("SELECT window_number, risk_level, anomaly_ratio, window_label, timestamp FROM risk_scores "
                       "WHERE session_id=? ORDER BY score_id DESC LIMIT 60", (session_id,)).fetchall()
        al = c.execute("SELECT risk_level, action_taken, timestamp FROM alerts WHERE session_id=? "
                       "ORDER BY alert_id DESC LIMIT 15", (session_id,)).fetchall()
        enrolled = latest_profile(c, s["user_id"]) is not None
        cur = current_risk(c, session_id, s["risk_floor"]) if enrolled else None
        no = session_no(c, session_id)
    return {"session_id": s["session_id"], "session_no": no, "username": s["username"], "status": s["status"], "kind": s["kind"],
            "enrolled": enrolled, "current": cur, "idle_seconds": idle_seconds(s["last_seen"] or s["login_time"]),
            "timeline": [dict(r) for r in tl][::-1], "alerts": [dict(r) for r in al]}


@app.get("/admin/sessions/{session_id}/keystrokes")
def admin_keystrokes(session_id: int, limit: int = 50, _: dict = Depends(admin_only)):
    """Raw keystroke history (key codes and timings only) for one session. Full data: table keystroke_events."""
    limit = max(1, min(limit, 500))
    with db() as c:
        total = c.execute("SELECT COUNT(*) AS n FROM keystroke_events WHERE session_id=?", (session_id,)).fetchone()["n"]
        rows = c.execute("SELECT event_id, segment, seq, key_code, press_time, release_time FROM keystroke_events "
                         "WHERE session_id=? ORDER BY event_id DESC LIMIT ?", (session_id, limit)).fetchall()
    return {"total": total, "events": [dict(r) for r in rows]}


@app.get("/admin/sessions/{session_id}/features")
def admin_features(session_id: int, _: dict = Depends(admin_only)):
    """All extracted features of the latest window of a session."""
    with db() as c:
        r = c.execute(f"SELECT window_number, phase, {', '.join(engine.ALL_FEATURES)} FROM feature_vectors "
                      "WHERE session_id=? ORDER BY vector_id DESC LIMIT 1", (session_id,)).fetchone()
    if r is None:
        return {"window_number": None, "feature_mode": engine.FEATURE_MODE, "features": None}
    return {"window_number": r["window_number"], "phase": r["phase"], "feature_mode": engine.FEATURE_MODE,
            "features": {k: (None if r[k] is None else round(r[k], 3)) for k in engine.ALL_FEATURES}}


@app.get("/admin/alerts")
def admin_alerts(limit: int = 30, _: dict = Depends(admin_only)):
    limit = max(1, min(limit, 200))
    with db() as c:
        rows = c.execute(
            "SELECT a.alert_id, a.session_id, u.username, a.risk_level, a.action_taken, a.timestamp, "
            "(SELECT COUNT(*) FROM sessions s2 WHERE s2.user_id=s.user_id AND s2.session_id<=s.session_id) AS session_no "
            "FROM alerts a "
            "JOIN sessions s ON s.session_id=a.session_id JOIN users u ON u.user_id=s.user_id "
            "ORDER BY a.alert_id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


@app.get("/admin/reports/security.csv")
def admin_security_report(_: dict = Depends(admin_only)):
    """Export a privacy-conscious security report (risk and actions, not typed content)."""
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["username", "session_no", "session_type", "login_time", "logout_time",
                     "session_status", "risk_level", "anomaly_ratio", "window_number", "risk_timestamp"])
    with db() as c:
        rows = c.execute(
            "SELECT u.username, s.session_id, s.kind, s.login_time, s.logout_time, s.status, "
            "r.risk_level, r.anomaly_ratio, r.window_number, r.timestamp "
            "FROM sessions s JOIN users u ON u.user_id=s.user_id "
            "LEFT JOIN risk_scores r ON r.session_id=s.session_id "
            "WHERE u.role='user' ORDER BY s.session_id DESC, r.score_id ASC"
        ).fetchall()
        for row in rows:
            d = dict(row)
            sid = d.pop("session_id")
            d["session_no"] = session_no(c, sid)
            writer.writerow([d.get(k, "") for k in ["username", "session_no", "kind", "login_time", "logout_time",
                                                        "status", "risk_level", "anomaly_ratio", "window_number", "timestamp"]])
    output.seek(0)
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                              headers={"Content-Disposition": "attachment; filename=keystroke_security_report.csv"})


@app.get("/admin/users")
def admin_users(_: dict = Depends(admin_only)):
    with db() as c:
        rows = c.execute(
            "SELECT u.user_id, u.username, u.created_at, "
            "(SELECT COUNT(*) FROM sessions s WHERE s.user_id=u.user_id) AS sessions, "
            "(SELECT MAX(login_time) FROM sessions s WHERE s.user_id=u.user_id) AS last_login, "
            "(SELECT COUNT(*) FROM feature_vectors f JOIN sessions s ON s.session_id=f.session_id "
            " WHERE s.user_id=u.user_id AND f.phase='enrollment') AS enrollment_windows, "
            "EXISTS(SELECT 1 FROM behavioral_profiles b WHERE b.user_id=u.user_id) AS enrolled "
            "FROM users u WHERE u.role='user' ORDER BY u.user_id").fetchall()
    return [{**dict(r), "enrolled": bool(r["enrolled"])} for r in rows]




@app.get("/admin/users/{user_id}")
def admin_user_detail(user_id: int, _: dict = Depends(admin_only)):
    """Return one user's complete admin view without mixing other users' sessions."""
    with db() as c:
        user = c.execute(
            "SELECT user_id, username, created_at FROM users WHERE user_id=? AND role='user'",
            (user_id,),
        ).fetchone()
        if user is None:
            raise HTTPException(404, "No such user")

        profile = latest_profile(c, user_id)
        try:
            profile_summary = json.loads(profile["baseline_feature_summary"] or "{}") if profile else {}
        except (TypeError, ValueError):
            profile_summary = {}
        adaptation_meta = profile_summary.get("_adaptation", {}) if isinstance(profile_summary, dict) else {}
        adaptation_pending = max(0, int(adaptation_meta.get("pending_count", 0) or 0))
        adaptation_batches = max(0, int(adaptation_meta.get("batches_applied", 0) or 0))
        adaptation_accepted = max(0, int(adaptation_meta.get("accepted_windows", 0) or 0))
        adaptation_status = "not_active" if profile is None else ("collecting" if adaptation_pending else ("adjusted" if adaptation_batches else "stable"))
        enrollment_windows = c.execute(
            "SELECT COUNT(*) AS n FROM feature_vectors f JOIN sessions s ON s.session_id=f.session_id "
            "WHERE s.user_id=? AND f.phase='enrollment'", (user_id,)
        ).fetchone()["n"]
        scored_windows = c.execute(
            "SELECT COUNT(*) AS n FROM risk_scores r JOIN sessions s ON s.session_id=r.session_id "
            "WHERE s.user_id=?", (user_id,)
        ).fetchone()["n"]
        session_rows = c.execute(
            "SELECT s.session_id, s.status, s.login_time, s.logout_time, s.last_seen, s.last_heartbeat, s.risk_floor, s.kind, "
            "(SELECT COUNT(*) FROM sessions s2 WHERE s2.user_id=s.user_id AND s2.session_id<=s.session_id) AS session_no, "
            "(SELECT COUNT(*) FROM feature_vectors f WHERE f.session_id=s.session_id) AS windows, "
            "(SELECT COUNT(*) FROM risk_scores r WHERE r.session_id=s.session_id) AS scored_windows "
            "FROM sessions s WHERE s.user_id=? ORDER BY s.session_id DESC LIMIT 30",
            (user_id,),
        ).fetchall()
        sessions_out = []
        for row in session_rows:
            item = dict(row)
            item["idle_seconds"] = idle_seconds(session_activity_time(item).isoformat())
            item["online"] = row["status"] in ("active", "reauth_required") and item["idle_seconds"] <= IDLE_SECONDS
            item["risk"] = current_risk(c, row["session_id"], row["risk_floor"]) if profile else None
            # The profile's persistent chart needs the current/latest session timeline, not
            # a separate history query for every old session. Historical timelines load on demand.
            item["timeline"] = ([dict(t) for t in c.execute(
                "SELECT window_number, risk_level, anomaly_ratio, window_label, timestamp "
                "FROM risk_scores WHERE session_id=? ORDER BY score_id DESC LIMIT 30",
                (row["session_id"],),
            ).fetchall()][::-1] if item["online"] or row["session_id"] == session_rows[0]["session_id"] else [])
            sessions_out.append(item)

        total_sessions = c.execute("SELECT COUNT(*) AS n FROM sessions WHERE user_id=?", (user_id,)).fetchone()["n"]
        alert_rows = c.execute(
            "SELECT a.alert_id, a.session_id, a.risk_level, a.action_taken, a.timestamp, "
            "(SELECT COUNT(*) FROM sessions s2 WHERE s2.user_id=s.user_id AND s2.session_id<=s.session_id) AS session_no "
            "FROM alerts a JOIN sessions s ON s.session_id=a.session_id "
            "WHERE s.user_id=? ORDER BY a.alert_id DESC LIMIT 100",
            (user_id,),
        ).fetchall()

    return {
        "user": dict(user),
        "enrolled": profile is not None,
        "enrollment_windows": enrollment_windows,
        "scored_windows": scored_windows,
        "sessions_count": total_sessions,
        "online": any(s["online"] for s in sessions_out),
        "adaptation": {
            "status": adaptation_status,
            "pending_windows": adaptation_pending,
            "batch_size": 50,
            "batches_applied": adaptation_batches,
            "accepted_windows": adaptation_accepted,
            "description": "Only low-risk windows accepted by both anomaly models contribute. The anomaly models are not retrained during adaptation.",
        },
        "sessions": sessions_out,
        "alerts": [dict(a) for a in alert_rows],
    }


@app.delete("/admin/users/{user_id}")
def admin_delete_user(user_id: int, auth: dict = Depends(admin_only)):
    """Permanently remove a user account and its associated authentication data."""
    model_paths = []
    profile_ids = []
    with db() as c:
        user = c.execute("SELECT user_id, username, role FROM users WHERE user_id=?", (user_id,)).fetchone()
        if user is None or user["role"] != "user":
            raise HTTPException(404, "User account not found")
        profiles = c.execute("SELECT profile_id, model_path FROM behavioral_profiles WHERE user_id=?", (user_id,)).fetchall()
        for profile in profiles:
            profile_ids.append(profile["profile_id"])
            if profile["model_path"]:
                model_paths.append(profile["model_path"])
        # Explicit dependent-row cleanup supports both the hosted PostgreSQL and local SQLite schemas.
        c.execute("DELETE FROM alerts WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (user_id,))
        c.execute("DELETE FROM risk_scores WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (user_id,))
        c.execute("DELETE FROM feature_vectors WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (user_id,))
        c.execute("DELETE FROM keystroke_events WHERE session_id IN (SELECT session_id FROM sessions WHERE user_id=?)", (user_id,))
        c.execute("DELETE FROM behavioral_profiles WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        c.execute("DELETE FROM users WHERE user_id=?", (user_id,))

    models_root = os.path.realpath(MODELS_DIR)
    for model_path in model_paths:
        candidate = os.path.realpath(model_path)
        try:
            if os.path.commonpath([models_root, candidate]) == models_root and os.path.isfile(candidate):
                os.remove(candidate)
        except (OSError, ValueError) as exc:
            print(f"[admin-user-delete] model cleanup skipped: {exc}")
    for profile_id in profile_ids:
        _model_cache.pop(profile_id, None)
    return {"message": "User and associated data permanently deleted", "user_id": user_id, "username": user["username"]}


@app.post("/admin/sessions/{session_id}/force-reauth")
def admin_force_reauth(session_id: int, _: dict = Depends(admin_only)):
    with db() as c:
        s = c.execute("SELECT status FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if s is None or s["status"] == "closed":
            raise HTTPException(404, "No open session with that id")
        c.execute("UPDATE sessions SET status='reauth_required' WHERE session_id=?", (session_id,))
        c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                  (session_id, "high", "admin_forced_reauth", now_iso()))
    return {"status": "reauth_required"}


@app.post("/admin/sessions/{session_id}/end")
def admin_end_session(session_id: int, _: dict = Depends(admin_only)):
    with db() as c:
        s = c.execute("SELECT status FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        if s is None or s["status"] == "closed":
            raise HTTPException(404, "No open session with that id")
        c.execute("UPDATE sessions SET status='closed', logout_time=? WHERE session_id=?", (now_iso(), session_id))
        c.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?,?,?,?)",
                  (session_id, "high", "admin_ended_session", now_iso()))
    return {"status": "closed"}
