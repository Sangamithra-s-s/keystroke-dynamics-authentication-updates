"""Regression tests for browser/desktop Backspace labels and correction metrics."""
import engine


def test_backspace_label_variants_are_recognised():
    for label in ("Backspace", "backspace", "bs", "keyBackspace", "Key.backspace"):
        assert engine.key_class(label) == "bs", label


def test_backspace_share_and_correction_timing_are_computed():
    # Two consecutive Backspaces: 400 ms after the preceding key press,
    # then 100 ms from the final Backspace press to the next key press.
    events = [
        ("KeyA", 0, 50),
        ("KeyB", 100, 150),
        ("Backspace", 500, 550),
        ("Backspace", 600, 650),
        ("KeyC", 700, 750),
    ]
    features = engine.extract_features(events)
    assert features["backspace_ratio"] == 2 / 5
    assert features["bs_run_len"] == 2
    assert features["bs_delay_before"] == 400
    assert features["bs_delay_after"] == 100
