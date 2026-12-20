"""End-to-end tests: password policy, profile and change-password, the typing pipeline, admin API, and the
system-wide agent (driven by simulated key events). Run from the backend folder:  pytest tests"""
import sqlite3

import numpy as np
import pytest
from fastapi.testclient import TestClient

import engine
import typing_sim as sim

PW = "Tr1cky#Harbour82"
NEWPW = "Gr33n$Lantern#59"
rng = np.random.default_rng(11)


@pytest.fixture(scope="module")
def client():
    from main import app
    return TestClient(app)


def login(client, name, pw=PW):
    r = client.post("/auth/login", json={"username": name, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}, r.json()


def send(client, H, ev, first=True):
    """Post events like the website does. Returns 'OK' or 'LOCKED' and the last response."""
    last = None
    for i in range(0, len(ev), 15):
        r = client.post("/keystrokes", headers=H, json={"new_segment": first and i == 0, "events": [
            {"key_code": k, "press_time": round(p, 2), "release_time": round(q, 2)} for k, p, q in ev[i:i + 15]]})
        if r.status_code == 423:
            return "LOCKED", last
        assert r.status_code == 200, r.text
        last = r.json()
        if last["session_status"] == "reauth_required":
            return "LOCKED", last
    return "OK", last


def enroll(client, name, sessions):
    assert client.post("/auth/register", json={"username": name, "password": PW}).status_code == 201
    user = sim.new_user(rng)
    for _ in range(sessions):
        H, _ = login(client, name)
        send(client, H, sim.gen_session(rng, 600, user, rng.uniform(0.95, 1.08)))
    H, _ = login(client, name)
    assert client.post("/profile/train", headers=H).status_code == 200
    return H, user


# ---------------------------------------------------------------- password policy, profile, change password
@pytest.mark.parametrize("bad", ["short1!A", "alllowercase#9876x", "NOLOWERCASE#9876X", "NoDigitsHere#abc", "NoSpecial12345Abc",
                                 "Has Space#Harbour82", "Passw0rd!Strong", "Aaaa#Harbour82x", "Xyz1234#Harbour", "Zed#Harbour82zed"])
def test_weak_passwords_are_rejected(client, bad):
    r = client.post("/auth/register", json={"username": "zed", "password": bad})
    assert r.status_code == 400 and "Password needs" in r.json()["detail"]


def test_profile_and_change_password(client):
    assert client.post("/auth/register", json={"username": "zed", "password": PW}).status_code == 201
    H, info = login(client, "zed")
    prof = client.get("/auth/profile", headers=H).json()
    assert prof["username"] == "zed" and prof["role"] == "user" and prof["password_changed_at"]
    bad = lambda cur, new: client.post("/auth/change-password", headers=H, json={"current_password": cur, "new_password": new}).status_code
    assert bad("wrong", NEWPW) == 401
    assert bad(PW, PW) == 400                       # same password
    assert bad(PW, "weak") == 400
    assert bad(PW, "Zed#Lantern#5959") == 400       # contains the username
    assert bad(PW, NEWPW) == 200
    assert client.post("/auth/login", json={"username": "zed", "password": PW}).status_code == 401
    login(client, "zed", NEWPW)


def test_attempt_limiter(client):
    client.post("/auth/register", json={"username": "limit1", "password": PW})
    for _ in range(5):
        assert client.post("/auth/login", json={"username": "limit1", "password": "nope"}).status_code == 401
    assert client.post("/auth/login", json={"username": "limit1", "password": PW}).status_code == 429


def test_default_admin_password_is_flagged(client):
    _, info = login(client, "admin", "admin12345")
    assert info["must_change_password"] is True


def test_production_enrollment_target_is_250_windows():
    import main
    assert main.MIN_TRAIN_WINDOWS == 250


# ---------------------------------------------------------------- typing pipeline
def test_small_profile_uses_basic_features_and_locks_an_impostor(client, monkeypatch):
    import main
    monkeypatch.setattr(main, "MIN_TRAIN_WINDOWS", 30)  # isolate feature-selection behaviour from production enrollment target
    H, user = enroll(client, "sara", 2)
    prof = client.get("/profile", headers=H).json()
    assert prof["model_features"] == 6 and prof["enrollment_windows"] < engine.EXTENDED_MIN_WINDOWS
    H, _ = login(client, "sara")
    status, _ = send(client, H, sim.gen_session(rng, 450, user, 1.0))
    assert status == "OK"
    status, last = send(client, H, sim.gen_session(rng, 450, sim.IMPOSTOR), False)
    assert status == "LOCKED" and last["risk"]["level"] == "high"
    assert client.post("/keystrokes", headers=H, json={"events": [{"key_code": "KeyA", "press_time": 1, "release_time": 2}]}).status_code == 423
    sid = client.get("/auth/me", headers=H).json()["session_id"]
    assert client.post(f"/sessions/{sid}/reauth", headers=H, json={"password": "wrong"}).status_code == 401
    assert client.post(f"/sessions/{sid}/reauth", headers=H, json={"password": PW}).json()["status"] == "active"


def test_large_profile_uses_all_21_features(client, monkeypatch):
    import main
    monkeypatch.setattr(main, "MIN_TRAIN_WINDOWS", 30)  # isolate feature-selection behaviour from production enrollment target
    H, user = enroll(client, "bob", 4)
    prof = client.get("/profile", headers=H).json()
    assert prof["model_features"] == 21 and prof["enrollment_windows"] >= engine.EXTENDED_MIN_WINDOWS


def test_admin_endpoints(client):
    Ha, _ = login(client, "admin", "admin12345")
    sessions = client.get("/admin/sessions", headers=Ha).json()
    assert all("session_no" in s and "timeline" in s and "kind" in s for s in sessions)
    sid = [s for s in sessions if s["username"] == "bob" and s["windows"] > 0][0]["session_id"]
    feats = client.get(f"/admin/sessions/{sid}/features", headers=Ha).json()["features"]
    assert set(feats) == set(engine.ALL_FEATURES)
    assert client.get("/admin/overview", headers=Ha).json()["windows"] > 100
    assert client.get("/admin/alerts", headers=Ha).json()
    Hb, _ = login(client, "bob")
    assert client.get("/admin/overview", headers=Hb).status_code == 403


# ---------------------------------------------------------------- system-wide agent
class ClientApi:
    """Gives the agent's AgentCore the same interface as its real HTTP client, backed by the test client."""
    def __init__(self, client, token):
        self.c, self.h = client, {"Authorization": f"Bearer {token}"}

    def request(self, method, path, json=None):
        r = self.c.request(method, path, json=json, headers=self.h)
        try:
            return r.status_code, r.json()
        except Exception:
            return r.status_code, None


def test_agent_consent_and_roles(client):
    base = {"username": "sara", "password": PW}
    assert client.post("/agent/login", json=base).status_code == 400                                   # no consent
    assert client.post("/agent/login", json={**base, "password": "Wr0ng#Passw0rd!x", "consent": True}).status_code == 401
    assert client.post("/agent/login", json={"username": "admin", "password": "admin12345", "consent": True}).status_code == 403


def test_agent_flow_lock_reauth_and_class_only_storage(client):
    from kd_agent import AgentCore
    H, user = enroll(client, "agentuser", 2)                      # profile trained from website typing
    web_H, _ = login(client, "agentuser")
    r = client.post("/agent/login", json={"username": "agentuser", "password": PW, "consent": True, "device": "TestOS"})
    assert r.status_code == 200
    token, sid = r.json()["token"], r.json()["session_id"]
    assert client.get("/auth/me", headers=web_H).status_code == 200      # the agent did not close the website session
    login(client, "agentuser")                                           # a new website login must not close the agent session
    api = ClientApi(client, token)
    assert api.request("GET", "/agent/status")[1]["running"] is True and api.request("POST", "/agent/heartbeat")[1]["status"] == "active"

    locks = []
    def lock_and_reauth(a):                                              # stands in for: lock the PC + password dialog
        locks.append(1)
        return a.request("POST", f"/sessions/{sid}/reauth", {"password": PW})[0] == 200
    core = AgentCore(api, lock_and_reauth, log=lambda *_: None)

    for cls, p, q in sim.to_classes(sim.gen_session(rng, 450, user, 1.0)):                       # the genuine user
        core.add_event(cls, p, q)
    core.flush()
    assert not locks and core.windows > 0 and core.mode == "monitoring" and core.sent > 400
    for cls, p, q in sim.to_classes(sim.gen_session(rng, 450, sim.IMPOSTOR)):                    # someone else takes over
        core.add_event(cls, p, q)
        if locks:
            break
    assert locks, "the agent should have locked and asked for the password"
    assert api.request("GET", "/auth/me")[1]["status"] == "active" and not core.locked           # verified, monitoring resumed

    db = sqlite3.connect(__import__("os").environ["KD_DB"])                                      # only class tokens were stored
    kinds = {r[0] for r in db.execute("SELECT DISTINCT key_code FROM keystroke_events WHERE session_id=?", (sid,))}
    assert kinds <= {"space", "bs", "L", "R", "other", "mod"}, kinds

    Ha, _ = login(client, "admin", "admin12345")                                                 # the admin sees it as an agent session
    assert any(s["session_id"] == sid and s["kind"] == "agent" for s in client.get("/admin/sessions", headers=Ha).json())
    client.post(f"/admin/sessions/{sid}/force-reauth", headers=Ha)                               # admin lock reaches the agent via heartbeat
    core.heartbeat()
    assert len(locks) >= 2


def test_agent_heartbeat_keeps_session_open_but_silence_closes_it(client):
    r = client.post("/agent/login", json={"username": "bob", "password": PW, "consent": True})
    sid = r.json()["session_id"]
    Ha, _ = login(client, "admin", "admin12345")
    db = sqlite3.connect(__import__("os").environ["KD_DB"])
    old = "2000-01-01T00:00:00+00:00"
    db.execute("UPDATE sessions SET last_seen=? WHERE session_id=?", (old, sid)); db.commit()        # no typing for ages, heartbeat fresh
    assert any(s["session_id"] == sid and s["status"] != "closed" for s in client.get("/admin/sessions", headers=Ha).json())
    db.execute("UPDATE sessions SET last_heartbeat=? WHERE session_id=?", (old, sid)); db.commit()   # agent gone silent too
    assert not any(s["session_id"] == sid and s["status"] != "closed" for s in client.get("/admin/sessions", headers=Ha).json())


def test_missing_model_file_is_rebuilt_from_the_database(client):
    import os, shutil
    import main
    H, user = enroll(client, "nomodel", 2)
    shutil.rmtree(os.environ["KD_MODELS"], ignore_errors=True)       # as if only the database had been copied
    main._model_cache.clear()
    os.makedirs(os.environ["KD_MODELS"], exist_ok=True)
    H, _ = login(client, "nomodel")
    status, last = send(client, H, sim.gen_session(rng, 200, user, 1.0))
    assert status == "OK" and last["mode"] == "monitoring"
    assert client.get("/profile", headers=H).json()["enrolled"] is True


def test_user_can_permanently_delete_account_and_all_associated_data(client):
    import os
    import main

    assert client.post("/auth/register", json={"username": "delete_me", "password": PW}).status_code == 201
    H, login_info = login(client, "delete_me")
    sid = login_info["session_id"]
    model_file = os.path.join(os.environ["KD_MODELS"], "delete_me_profile.joblib")
    os.makedirs(os.path.dirname(model_file), exist_ok=True)
    with open(model_file, "wb") as f:
        f.write(b"test-model")

    db = sqlite3.connect(os.environ["KD_DB"])
    uid = db.execute("SELECT user_id FROM users WHERE username='delete_me'").fetchone()[0]
    db.execute("INSERT INTO behavioral_profiles(user_id, n_windows, model_path, created_at) VALUES (?, 1, ?, 'now')", (uid, model_file))
    db.execute("INSERT INTO keystroke_events(session_id, segment, seq, key_code, press_time, release_time) VALUES (?, 0, 0, 'KeyA', 1, 2)", (sid,))
    db.execute("INSERT INTO feature_vectors(session_id, window_number, segment, start_idx, phase) VALUES (?, 1, 0, 0, 'enrollment')", (sid,))
    db.execute("INSERT INTO risk_scores(session_id, window_number, risk_level, anomaly_ratio, vote, window_label, timestamp) VALUES (?, 1, 'low', 0, 0, 'genuine', 'now')", (sid,))
    db.execute("INSERT INTO alerts(session_id, risk_level, action_taken, timestamp) VALUES (?, 'low', 'test', 'now')", (sid,))
    db.commit()
    db.close()

    wrong_password = client.post("/auth/delete-account", headers=H, json={"current_password": "wrong", "confirm_username": "delete_me"})
    assert wrong_password.status_code == 401
    wrong_name = client.post("/auth/delete-account", headers=H, json={"current_password": PW, "confirm_username": "not_delete_me"})
    assert wrong_name.status_code == 400

    deleted = client.post("/auth/delete-account", headers=H, json={"current_password": PW, "confirm_username": "delete_me"})
    assert deleted.status_code == 200
    assert client.get("/auth/me", headers=H).status_code == 401
    assert client.post("/auth/login", json={"username": "delete_me", "password": PW}).status_code == 401
    assert not os.path.exists(model_file)

    db = sqlite3.connect(os.environ["KD_DB"])
    for table, column in (("users", "user_id"), ("behavioral_profiles", "user_id")):
        assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE {column}=?", (uid,)).fetchone()[0] == 0
    for table in ("sessions", "keystroke_events", "feature_vectors", "risk_scores", "alerts"):
        assert db.execute(f"SELECT COUNT(*) FROM {table} WHERE session_id=?", (sid,)).fetchone()[0] == 0
    db.close()

    admin_headers, _ = login(client, "admin", "admin12345")
    denied = client.post("/auth/delete-account", headers=admin_headers, json={"current_password": "admin12345", "confirm_username": "admin"})
    assert denied.status_code == 403


def test_admin_device_health_tracks_agent_heartbeat(client):
    assert client.post("/auth/register", json={"username": "deviceuser", "password": PW}).status_code == 201
    agent = client.post("/agent/login", json={
        "username": "deviceuser", "password": PW, "consent": True, "device": "Windows"
    })
    assert agent.status_code == 200, agent.text
    admin_headers, _ = login(client, "admin", "admin12345")
    listing = client.get("/admin/devices", headers=admin_headers)
    assert listing.status_code == 200, listing.text
    device = next(d for d in listing.json()["devices"] if d["session_id"] == agent.json()["session_id"])
    assert device["device_label"] == "Windows"
    assert device["health"] == "online"
    beat = client.post("/agent/heartbeat", headers={"Authorization": f"Bearer {agent.json()['token']}"})
    assert beat.status_code == 200
    assert beat.json()["status"] == "active"
    assert client.post(f"/admin/sessions/{agent.json()['session_id']}/end", headers=admin_headers).status_code == 200
    ended = client.get("/admin/devices", headers=admin_headers).json()
    device = next(d for d in ended["devices"] if d["session_id"] == agent.json()["session_id"])
    assert device["health"] == "ended"
