import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from engine import adapt_baseline_summary


def test_adaptation_waits_for_full_batch_and_moves_mean_slowly():
    summary = {"dwell_time": {"mean": 100.0, "std": 10.0}}
    for _ in range(49):
        summary, applied = adapt_baseline_summary(summary, {"dwell_time": 110.0})
        assert applied is False
    summary, applied = adapt_baseline_summary(summary, {"dwell_time": 110.0})
    assert applied is True
    assert 100.0 < summary["dwell_time"]["mean"] <= 100.2
    assert summary["_adaptation"]["accepted_windows"] == 50
    assert summary["_adaptation"]["batches_applied"] == 1


def test_far_out_batch_is_not_learned():
    summary = {"dwell_time": {"mean": 100.0, "std": 10.0}}
    for _ in range(50):
        summary, applied = adapt_baseline_summary(summary, {"dwell_time": 200.0})
    assert applied is True
    assert summary["dwell_time"]["mean"] == 100.0


def test_adaptation_preserves_risk_threshold_metadata():
    summary = {
        "dwell_time": {"mean": 100.0, "std": 10.0},
        "_risk_thresholds": {"low_max": 0.3, "high_min": 0.6},
    }
    for _ in range(50):
        summary, _ = adapt_baseline_summary(summary, {"dwell_time": 101.0})
    assert summary["_risk_thresholds"] == {"low_max": 0.3, "high_min": 0.6}
