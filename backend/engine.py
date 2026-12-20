"""
engine.py - Feature Module + ML Module + Risk Engine + Security Module logic.
Pure functions: no database, no HTTP. Used by main.py (live system) and evaluate.py.
"""
import os

import joblib
import numpy as np
from sklearn.base import BaseEstimator, TransformerMixin
from sklearn.ensemble import IsolationForest
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import OneClassSVM

# ------------------------------------------------------------- parameters
WINDOW_SIZE = 30      # keystrokes per window
STEP_NORMAL = 15      # 50% overlap
STEP_MONITOR = 5      # "increase monitoring": 3x more frequent checks

BASIC_FEATURES = ["dwell_time", "dwell_std", "flight_time", "flight_std", "typing_speed", "backspace_ratio"]
EXTRA_FEATURES = [
    "dg_iqr", "dg_same_hand", "dg_alt_hand",              # digraph timing (2 consecutive keys)
    "tg_median", "tg_iqr", "tg_asym",                     # trigraph timing (3 consecutive keys)
    "dwell_space", "dwell_left", "dwell_right",           # key-specific dwell (key classes)
    "burst_len", "pause_ratio", "pause_dur",              # typing bursts and pauses
    "bs_run_len", "bs_delay_before", "bs_delay_after",    # error-correction behaviour
]
ALL_FEATURES = BASIC_FEATURES + EXTRA_FEATURES            # every feature is computed and stored per window
FEATURE_SETS = {"basic": BASIC_FEATURES, "extended": ALL_FEATURES}
# Which features the MODELS use. auto (default): extended once a user has enough training windows, basic before
# that (in simulation the 21-feature set needs about 100+ windows to pay off; with fewer it adds false alarms).
FEATURE_MODE = os.environ.get("KD_FEATURE_SET", "auto").lower()      # auto | basic | extended
if FEATURE_MODE not in ("auto", "basic", "extended"):
    FEATURE_MODE = "auto"
EXTENDED_MIN_WINDOWS = 100


def features_for(n_windows):
    """Feature names a new profile is trained on, given how many enrollment windows the user has."""
    if FEATURE_MODE == "basic":
        return BASIC_FEATURES
    if FEATURE_MODE == "extended" or n_windows >= EXTENDED_MIN_WINDOWS:
        return ALL_FEATURES
    return BASIC_FEATURES


RISK_WINDOWS = 5      # sliding window over the last N window votes
MIN_EVIDENCE = 3      # never judge on fewer windows (drift tolerance)
LOW_MAX = 0.3         # ratio <  0.3          -> low
HIGH_MIN = 0.6        # ratio >  0.6          -> high, otherwise medium

ACTIONS = {"collecting": "continue", "low": "continue", "medium": "increase_monitoring", "high": "reauthenticate"}


# ------------------------------------------------------------- Feature Module
# Modifier keys (Shift, Ctrl, Alt, ...) are held while other keys are typed, so their "dwell" measures how long
# the NEXT letters take, not the user's rhythm. They are left out of the timing features.
MODIFIERS = {"ShiftLeft", "ShiftRight", "ControlLeft", "ControlRight", "AltLeft", "AltRight",
             "MetaLeft", "MetaRight", "CapsLock", "ContextMenu", "mod"}   # "mod" = modifier token sent by the agent
DWELL_CAP_MS = 500       # a key held longer than this is not typing rhythm
FLIGHT_MIN_MS = -150     # overlap deeper than this is noise
FLIGHT_CAP_MS = 1000     # a gap longer than this is a thinking pause, not rhythm
PAUSE_CAP_MS = 2000      # press-to-press gaps are kept up to here so pauses stay visible to the burst features
PAUSE_GAP_MS = 400       # a press-to-press gap above this ends a typing burst
LEFT_LETTERS = set("QWERTASDFGZXCVB")   # QWERTY left hand; every other letter is right hand


def key_class(code):
    """Map browser and desktop-agent key labels to the same privacy-safe class.

    Browsers normally send ``Backspace`` through KeyboardEvent.code, while pynput
    sends ``bs`` after local classification. Accept common spelling/case variants
    as well so a platform-specific label cannot silently erase correction features.
    """
    value = str(code or "").strip()
    lowered = value.lower().replace("_", "").replace(".", "")
    if lowered in ("space", "key.space"):
        return "space"
    if lowered in ("backspace", "bs", "keybackspace"):
        return "bs"
    if value in ("L", "R"):
        return value
    if len(value) == 4 and value[:3].lower() == "key" and value[3].isalpha():
        return "L" if value[3].upper() in LEFT_LETTERS else "R"
    return "other"


def _spread(a):
    """Interquartile range: a spread measure that one outlier cannot blow up."""
    q1, q3 = np.percentile(a, [25, 75])
    return float(q3 - q1)


def _med(values, fallback):
    return float(np.median(values)) if len(values) else float(fallback)


def extract_features(events):
    """events: list of (key_code, press_time_ms, release_time_ms) -> dict with every feature in ALL_FEATURES.

    Basic (columns keep their old names): dwell_time / flight_time = MEDIAN, dwell_std / flight_std = IQR,
      typing_speed = 60000 / median press-to-press interval, backspace_ratio = share of Backspace.
    Digraph:  dg_iqr (spread of press-to-press time), dg_same_hand / dg_alt_hand (median press-to-press time when
      the two letters are typed by the same hand / by alternating hands).
    Trigraph: tg_median / tg_iqr (time from key i to key i+2), tg_asym (median share of the first gap in two
      consecutive gaps; 0.5 = perfectly even rhythm).
    Key-specific dwell: median dwell of Space, of left-hand letters and of right-hand letters.
    Bursts: burst_len (keys per burst), pause_ratio (share of gaps over 400 ms), pause_dur (median such gap).
    Error correction: bs_run_len (mean length of Backspace runs), bs_delay_before / bs_delay_after (median gap
      before the first Backspace of a run and after its last one). Absent behaviour gives 0.
    Events are sorted by press_time first (they are stored in release order)."""
    ev = sorted(events, key=lambda e: e[1])
    keys = [e for e in ev if e[0] not in MODIFIERS]
    if len(keys) < 5:
        keys = ev
    n = len(keys)
    if n < 3:
        return {k: 0.0 for k in ALL_FEATURES}
    press = np.array([e[1] for e in keys], dtype=float)
    release = np.array([e[2] for e in keys], dtype=float)
    cls = [key_class(e[0]) for e in keys]
    dwell = np.clip(release - press, 0, DWELL_CAP_MS)
    flight = np.clip(press[1:] - release[:-1], FLIGHT_MIN_MS, FLIGHT_CAP_MS)
    dd = np.clip(np.diff(press), 20, PAUSE_CAP_MS)          # press-to-press, long gaps kept
    dd1 = np.minimum(dd, FLIGHT_CAP_MS)                       # press-to-press, thinking pauses capped
    dd_med = float(np.median(dd1))

    f = {
        "dwell_time": float(np.median(dwell)),
        "dwell_std": _spread(dwell),
        "flight_time": float(np.median(flight)),
        "flight_std": _spread(flight),
        "typing_speed": float(60000.0 / max(dd_med, 20.0)),
        "backspace_ratio": cls.count("bs") / n,
    }

    # digraph timing
    same, alt = [], []
    for i in range(n - 1):
        if cls[i] in ("L", "R") and cls[i + 1] in ("L", "R"):
            (same if cls[i] == cls[i + 1] else alt).append(dd1[i])
    f["dg_iqr"] = _spread(dd1)
    f["dg_same_hand"] = _med(same, dd_med) if len(same) >= 2 else dd_med
    f["dg_alt_hand"] = _med(alt, dd_med) if len(alt) >= 2 else dd_med

    # trigraph timing
    t3 = np.clip(press[2:] - press[:-2], 40, 2 * PAUSE_CAP_MS)
    a, b = dd[:-1], dd[1:]
    f["tg_median"] = float(np.median(t3))
    f["tg_iqr"] = _spread(t3)
    f["tg_asym"] = float(np.median(a / (a + b)))

    # key-specific dwell
    cls_arr = np.array(cls)
    overall = float(np.median(dwell))
    f["dwell_space"] = _med(dwell[cls_arr == "space"], overall)
    f["dwell_left"] = _med(dwell[cls_arr == "L"], overall)
    f["dwell_right"] = _med(dwell[cls_arr == "R"], overall)

    # typing bursts and pauses
    pauses = dd > PAUSE_GAP_MS
    n_p = int(pauses.sum())
    f["burst_len"] = n / (n_p + 1)
    f["pause_ratio"] = n_p / len(dd)
    f["pause_dur"] = float(np.median(dd[pauses])) if n_p else 0.0

    # error-correction behaviour
    runs, i = [], 0
    while i < n:
        if cls[i] == "bs":
            j = i
            while j + 1 < n and cls[j + 1] == "bs":
                j += 1
            runs.append((i, j))
            i = j + 1
        else:
            i += 1
    f["bs_run_len"] = float(np.mean([e - s + 1 for s, e in runs])) if runs else 0.0
    f["bs_delay_before"] = _med([dd[s - 1] for s, e in runs if s > 0], 0.0)
    f["bs_delay_after"] = _med([dd[e] for s, e in runs if e < n - 1], 0.0)
    return f


# ------------------------------------------------------------- ML Module
# How a feature reacts when the person simply types a bit faster or slower: timings scale with the tempo,
# speed scales inversely, shapes and ratios do not change.
INV_FEATURES = {"typing_speed"}
RATIO_FEATURES = {"backspace_ratio", "tg_asym", "burst_len", "pause_ratio", "bs_run_len"}
# Minimum scale used when standardising each feature. A feature that barely varies in training (for example
# Backspace runs, absent in most windows) must not turn a tiny change into a huge z-score.
FLOORS = {
    "dwell_time": 5, "dwell_std": 4, "flight_time": 10, "flight_std": 8, "typing_speed": 20, "backspace_ratio": 0.05,
    "dg_iqr": 10, "dg_same_hand": 12, "dg_alt_hand": 12, "tg_median": 15, "tg_iqr": 12, "tg_asym": 0.05,
    "dwell_space": 8, "dwell_left": 6, "dwell_right": 6, "burst_len": 2.0, "pause_ratio": 0.08, "pause_dur": 80,
    "bs_run_len": 0.5, "bs_delay_before": 150, "bs_delay_after": 150,
}
DRIFT_FACTORS = (0.88, 0.94, 1.0, 1.06, 1.12)   # people type a little faster/slower from session to session


class FloorScaler(BaseEstimator, TransformerMixin):
    """Standardise with scale = max(std, floor)."""

    def __init__(self, floors=None):
        self.floors = floors

    def fit(self, X, y=None):
        X = np.asarray(X, dtype=float)
        self.mean_ = X.mean(axis=0)
        self.scale_ = np.maximum(X.std(axis=0), np.asarray(self.floors, dtype=float))
        return self

    def transform(self, X):
        return (np.asarray(X, dtype=float) - self.mean_) / self.scale_


def augment_for_drift(X, names, factors=DRIFT_FACTORS):
    """Training copies at slightly different tempo (timings x s, speed / s, ratios unchanged). Teaches the models
    that a slightly faster or slower session is still the same person (drift tolerance)."""
    X = np.asarray(X, dtype=float)
    out = []
    for s in factors:
        Y = X.copy()
        for k, n in enumerate(names):
            if n in INV_FEATURES:
                Y[:, k] /= s
            elif n not in RATIO_FEATURES:
                Y[:, k] *= s
        out.append(Y)
    return np.vstack(out)


def train_models(X, names=None, contamination=0.05, nu=0.05, augment=True):
    """Fit both one-class models on the legitimate user's own windows only.
    names = the feature names of the columns of X (our own features: floors + drift augmentation are applied).
    names=None = generic data such as the CMU benchmark: plain standardisation, no augmentation."""
    X = np.asarray(X, dtype=float)
    if names is not None:
        if augment:
            X = augment_for_drift(X, names)
        scaler = lambda: FloorScaler([FLOORS[n] for n in names])
    else:
        scaler = StandardScaler
    iso = make_pipeline(scaler(), IsolationForest(n_estimators=200, contamination=contamination, random_state=42)).fit(X)
    svm = make_pipeline(scaler(), OneClassSVM(kernel="rbf", gamma="scale", nu=nu)).fit(X)
    return {"iso": iso, "svm": svm, "features": list(names) if names is not None else None}


def vector(models, f):
    """The feature vector a model expects, taken from a feature dict. Models trained before the extended
    features existed have no 'features' entry and use the 6 basic ones."""
    return [f[k] for k in (models.get("features") or BASIC_FEATURES)]


def votes_for(models, X):
    """Per-window vote in {0, 0.5, 1}: the share of models that flag the window as anomalous."""
    X = np.atleast_2d(np.asarray(X, dtype=float))
    iso = (models["iso"].predict(X) == -1).astype(float)
    svm = (models["svm"].predict(X) == -1).astype(float)
    return (iso + svm) / 2.0


def label_for(vote):
    return "anomaly" if vote >= 1.0 else "suspicious" if vote >= 0.5 else "normal"


def score_window(models, x):
    vote = float(votes_for(models, np.asarray(x, dtype=float).reshape(1, -1))[0])
    return label_for(vote), vote


def save_models(path, models):
    joblib.dump(models, path)


def load_models(path):
    return joblib.load(path)


# ------------------------------------------------------------- Risk Engine
def calibrate_risk_thresholds(models, X):
    """Calibrate conservative per-user thresholds from genuine enrollment windows.

    Uses rolling anomaly-vote ratios observed on the user's own enrollment data.
    Thresholds never become more aggressive than the global defaults: medium is
    at least LOW_MAX and high is at least HIGH_MIN. This is a calibration aid,
    not a substitute for held-out impostor testing.
    """
    X = np.atleast_2d(np.asarray(X, dtype=float))
    votes = votes_for(models, X).tolist()
    if len(votes) < MIN_EVIDENCE:
        return {"low_max": LOW_MAX, "high_min": HIGH_MIN}
    ratios = [float(np.mean(votes[max(0, i - RISK_WINDOWS + 1):i + 1]))
              for i in range(len(votes)) if i + 1 >= MIN_EVIDENCE]
    p90, p99 = np.percentile(ratios, [90, 99])
    high = min(0.85, max(HIGH_MIN, float(p99) + 0.10))
    low = min(high - 0.15, max(LOW_MAX, float(p90) + 0.05))
    return {"low_max": round(low, 3), "high_min": round(high, 3)}


def adapt_baseline_summary(summary, features, batch_size=50, max_shift_sigma=0.02):
    """Conservatively adapt the explanatory baseline using only independently accepted windows.

    Callers must enforce the security gate (both models normal and aggregate risk low).
    Adaptation is deliberately slow: every batch of 50 accepted windows can move a
    feature mean by at most 0.02 of its original standard deviation. Model weights
    are NOT retrained here, so this cannot teach the anomaly detectors to accept drift.
    """
    updated = dict(summary or {})
    meta = dict(updated.get("_adaptation", {}))
    pending = dict(meta.get("pending_sum", {}))
    count = int(meta.get("pending_count", 0))
    eligible = [k for k, v in features.items() if k in updated and isinstance(updated[k], dict)]
    for name in eligible:
        pending[name] = float(pending.get(name, 0.0)) + float(features[name])
    count += 1
    applied = False
    if count >= batch_size:
        for name in eligible:
            stats = dict(updated[name])
            mean = float(stats.get("mean", 0.0))
            std = max(float(stats.get("std", 0.0)), 1e-6)
            observed_mean = float(pending.get(name, 0.0)) / count
            # Reject a batch that is far outside the current trusted distribution.
            if abs(observed_mean - mean) <= 2.5 * std:
                limit = max_shift_sigma * std
                shift = max(-limit, min(limit, (observed_mean - mean) * 0.10))
                stats["mean"] = mean + shift
                updated[name] = stats
        pending, count, applied = {}, 0, True
    meta.update({"pending_sum": pending, "pending_count": count,
                 "accepted_windows": int(meta.get("accepted_windows", 0)) + 1,
                 "batches_applied": int(meta.get("batches_applied", 0)) + int(applied)})
    updated["_adaptation"] = meta
    return updated, applied


def risk_from_votes(votes, span=RISK_WINDOWS, thresholds=None):
    """Aggregate recent model votes using conservative user-calibrated boundaries."""
    recent = list(votes)[-span:]
    if not recent:
        return 0.0, "low"
    ratio = round(sum(recent) / len(recent), 4)
    if len(recent) < MIN_EVIDENCE:
        return ratio, "collecting"   # not enough windows to judge yet
    thresholds = thresholds or {}
    low_max = max(LOW_MAX, float(thresholds.get("low_max", LOW_MAX)))
    high_min = max(HIGH_MIN, float(thresholds.get("high_min", HIGH_MIN)))
    high_min = max(high_min, low_max + 0.15)
    if ratio > high_min:
        return ratio, "high"
    if ratio >= low_max:
        return ratio, "medium"
    return ratio, "low"


# ------------------------------------------------------------- Security Module
def action_for(level):
    return ACTIONS[level]
