"""Simulated typists with individual habits (hand alternation, space hold, pauses, corrections).
Only for tests and for sanity checks of the pipeline. Never report results from simulated data."""
import numpy as np

import engine

LETTERS = list("ETAOINSHRDLUCMFPGWYBVKXJQZ")


def new_user(rng):
    return dict(d0=rng.uniform(80, 125), f0=rng.uniform(90, 170), same=rng.uniform(1.0, 1.35), space=rng.uniform(0.9, 1.45),
                pause_p=rng.uniform(0.005, 0.05), bs_p=rng.uniform(0.01, 0.08), bs_react=rng.uniform(150, 450))


IMPOSTOR = dict(d0=60, f0=240, same=1.0, space=0.8, pause_p=0.001, bs_p=0.0, bs_react=300)   # clearly a different person


def gen_session(rng, n, u, mood=1.0):
    """n keys as (key_code, press_ms, release_ms), in release order like the database stores them."""
    cap = rng.uniform(0.02, 0.09)
    t, ev, prev, i = 0.0, [], None, 0
    while i < n:
        gap = rng.normal(u["f0"] * mood, u["f0"] * 0.35)
        if rng.random() < u["pause_p"]:
            gap += rng.uniform(500, 1800)
        dwell = max(25.0, rng.normal(u["d0"] * mood, u["d0"] * 0.15))
        if rng.random() < u["bs_p"]:
            t += max(-30.0, gap) + u["bs_react"] * rng.uniform(0.7, 1.3) * 0.5
            for _ in range(rng.integers(1, 4)):
                ev.append(("Backspace", t, t + dwell))
                t += dwell + rng.uniform(60, 120)
                i += 1
            prev = "Backspace"
            continue
        code = "Space" if rng.random() < 0.16 else "Key" + LETTERS[rng.integers(len(LETTERS))]
        if prev and prev != "Space" and code != "Space" and engine.key_class(prev) == engine.key_class(code):
            gap *= u["same"]
        t += max(-30.0, gap)
        dw = dwell * (u["space"] if code == "Space" else 1.0)
        if rng.random() < cap and code != "Space":
            ev.append(("ShiftLeft", t, t + 60 + dw + 30))
            t += 60
        ev.append((code, t, t + dw))
        t += dw
        prev = code
        i += 1
    return sorted(ev, key=lambda e: e[2])


def to_classes(ev):
    """What the agent would send: class tokens only."""
    return [("mod" if code in engine.MODIFIERS else engine.key_class(code), p, q) for code, p, q in ev]
