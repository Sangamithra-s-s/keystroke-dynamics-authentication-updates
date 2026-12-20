"""The agent's local capture logic, tested with fake key objects (no keyboard or display needed)."""
from kd_agent import KeyCapture, classify


class Key:                     # stands in for pynput.keyboard.Key (has .name)
    def __init__(self, name): self.name = name


class Char:                    # stands in for pynput.keyboard.KeyCode (has .char and .vk)
    def __init__(self, ch, vk=None): self.char, self.vk = ch, vk if vk is not None else ord(ch.upper())


def test_classes():
    assert classify(Key("space")) == "space" and classify(Key("backspace")) == "bs"
    assert classify(Key("shift")) == "mod" and classify(Key("ctrl_l")) == "mod" and classify(Key("enter")) == "other"
    assert classify(Char("f")) == "L" and classify(Char("J")) == "R" and classify(Char("5")) == "other" and classify(Char("é")) == "other"


def run(script):
    """script: list of (action, key, time_ms); returns the emitted events."""
    out, now = [], [0.0]
    cap = KeyCapture(lambda c, p, r: out.append((c, p, r)), clock=lambda: now[0] / 1000.0)
    for action, key, t in script:
        now[0] = t
        getattr(cap, "on_" + action)(key)
    return out


def test_events_carry_class_and_times_only():
    out = run([("press", Char("a"), 100), ("release", Char("a"), 190), ("press", Key("space"), 300), ("release", Key("space"), 380)])
    assert out == [("L", 100.0, 190.0), ("space", 300.0, 380.0)]
    assert all(isinstance(x, (str, float)) for ev in out for x in ev)        # nothing else, in particular no character


def test_auto_repeat_is_ignored():
    out = run([("press", Char("k"), 0), ("press", Char("k"), 40), ("press", Char("k"), 80), ("release", Char("k"), 120)])
    assert out == [("R", 0.0, 120.0)]


def test_shortcuts_are_ignored_but_normal_typing_after_them_is_kept():
    out = run([("press", Key("ctrl_l"), 0), ("press", Char("c"), 20), ("release", Char("c"), 60), ("release", Key("ctrl_l"), 90),
               ("press", Char("a"), 200), ("release", Char("a"), 280)])
    assert ("L", 20.0, 60.0) not in out and ("L", 200.0, 280.0) in out
    assert [e[0] for e in out] == ["mod", "L"]          # the Ctrl key itself is a (filtered) modifier event, the C is dropped


def test_shift_then_letter_is_kept():
    out = run([("press", Key("shift"), 0), ("press", Char("A"), 30), ("release", Char("A", 65), 110), ("release", Key("shift"), 140)])
    assert [e[0] for e in out] == ["L", "mod"]


def test_personalized_risk_thresholds_are_conservative():
    import engine
    import numpy as np

    rng = np.random.default_rng(23)
    X = rng.normal(100, 8, size=(60, len(engine.BASIC_FEATURES)))
    models = engine.train_models(X, names=engine.BASIC_FEATURES)
    thresholds = engine.calibrate_risk_thresholds(models, X)
    assert thresholds["low_max"] >= engine.LOW_MAX
    assert thresholds["high_min"] >= engine.HIGH_MIN
    assert thresholds["high_min"] >= thresholds["low_max"] + 0.15
    ratio, level = engine.risk_from_votes([0, 0, 0, 1, 1], thresholds=thresholds)
    assert 0 <= ratio <= 1
    assert level in {"low", "medium", "high"}


class FakeApi:
    def __init__(self, replies): self.replies = list(replies); self.calls = []
    def request(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception): raise reply
        return reply


def test_agent_network_recovery_does_not_replay_outage_events():
    from kd_agent import AgentCore
    messages = []
    api = FakeApi([OSError("offline"), (200, {"new_windows": 0, "mode": "monitoring", "risk": {"level": "low"}})])
    core = AgentCore(api, lambda _api: True, log=messages.append)
    core.buffer = [{"key_code": "L", "press_time": 1, "release_time": 2}]
    core.flush()
    assert core.connection_state == "offline"
    assert core.buffer == []
    assert core.new_segment is True
    core.buffer = [{"key_code": "R", "press_time": 3, "release_time": 4}]
    core.flush()
    assert core.connection_state == "online"
    assert core.sent == 1
    assert api.calls[1][2]["new_segment"] is True
    assert "not retained" in messages[-1]


def test_agent_heartbeat_detects_server_closed_session():
    from kd_agent import AgentCore, SessionEnded
    api = FakeApi([(200, {"status": "closed"})])
    core = AgentCore(api, lambda _api: True, log=lambda _m: None)
    try:
        core.heartbeat()
    except SessionEnded:
        pass
    else:
        raise AssertionError("closed session must stop the agent")


def test_remote_agent_server_requires_https():
    from kd_agent import validate_server_url
    assert validate_server_url("https://api.example.com/") == "https://api.example.com"
    assert validate_server_url("http://localhost:8000") == "http://localhost:8000"
    try:
        validate_server_url("http://api.example.com")
    except ValueError as ex:
        assert "HTTPS" in str(ex)
    else:
        raise AssertionError("remote HTTP must be rejected")


def test_pause_discards_pending_events_and_blocks_callbacks_until_resume():
    import queue
    import threading
    from kd_agent import CaptureController

    class FakeCapture:
        def __init__(self): self.calls = []; self.resets = 0
        def on_press(self, key): self.calls.append(("press", key))
        def on_release(self, key): self.calls.append(("release", key))
        def reset(self): self.resets += 1

    events = queue.Queue()
    capture = FakeCapture()
    gate = CaptureController(capture, events)
    events.put(("L", 1, 2))
    gate.pause()
    assert events.empty()
    gate.on_press("during-pause")
    gate.on_release("during-pause")
    assert capture.calls == []
    gate.resume()
    gate.on_press("after-resume")
    assert capture.calls == [("press", "after-resume")]
    assert capture.resets == 2


def test_reauth_helper_makes_one_attempt_per_core_retry(monkeypatch):
    import kd_agent
    from kd_agent import AgentCore, SessionEnded, make_lock_and_reauth

    monkeypatch.setattr(kd_agent, "ask_password", lambda _prompt: "wrong")
    api = FakeApi([(401, {}), (401, {}), (401, {}), (401, {}), (401, {})])
    core = AgentCore(api, make_lock_and_reauth(7, False), log=lambda _m: None)
    try:
        core.lock_flow()
    except SessionEnded:
        pass
    else:
        raise AssertionError("failed verification must stop the session")
    assert len(api.calls) == 5
    assert all(call[1] == "/sessions/7/reauth" for call in api.calls)


def test_agent_does_not_retain_or_replay_events_after_server_error():
    from kd_agent import AgentCore

    api = FakeApi([(503, {"detail": "temporarily unavailable"}),
                   (200, {"new_windows": 1, "mode": "monitoring", "risk": {"level": "low"}})])
    core = AgentCore(api, lambda _api: True, log=lambda _message: None)
    core.buffer = [{"key_code": "L", "press_time": 10, "release_time": 80}]
    core.flush()
    assert core.connection_state == "offline"
    assert core.buffer == []
    assert core.new_segment is True

    core.buffer = [{"key_code": "R", "press_time": 200, "release_time": 270}]
    core.flush()
    assert api.calls[1][2]["events"] == [{"key_code": "R", "press_time": 200, "release_time": 270}]
    assert api.calls[1][2]["new_segment"] is True
    assert core.connection_state == "online"


def test_agent_heartbeat_recovers_after_temporary_outage():
    from kd_agent import AgentCore

    api = FakeApi([OSError("network down"), (200, {"status": "active"})])
    core = AgentCore(api, lambda _api: True, log=lambda _message: None)
    core.heartbeat()
    assert core.connection_state == "offline"
    core.heartbeat()
    assert core.connection_state == "online"
    assert core.consecutive_failures == 0


def test_desktop_status_file_contains_only_operational_metadata(tmp_path, monkeypatch):
    import json
    import kd_agent

    status_file = tmp_path / "agent-status.json"
    monkeypatch.setattr(kd_agent, "STATUS_FILE", str(status_file))
    kd_agent.publish_status("running", session_id=42, risk_level="low", mode="monitoring", windows=7,
                            sent_keys=105, connection="online")
    payload = json.loads(status_file.read_text(encoding="utf-8"))
    assert payload["state"] == "running"
    assert payload["session_id"] == 42
    assert payload["risk_level"] == "low"
    assert payload["windows"] == 7
    assert "events" not in payload and "typed_text" not in payload and "password" not in payload

