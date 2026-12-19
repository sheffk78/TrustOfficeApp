"""T12 — apology-loop detector (F15) using real Jerel transcript fixtures.

Tests that the apology_detector correctly identifies consecutive apology turns
and flags loops at the configured threshold.
"""
import json
import os

import pytest

from apology_detector import detect_apology_loop, update_apology_telemetry_payload


def _load_fixture(name: str) -> list[dict]:
    path = os.path.join(os.path.dirname(__file__), "fixtures", "kratt", name)
    with open(path) as f:
        data = json.load(f)
    return data.get("messages", data)


def test_no_apology_loop_on_clean_conversation():
    """A conversation with no apologies → loop_not_detected."""
    msgs = [
        {"role": "user", "content": "What is the status?"},
        {"role": "assistant", "content": "You have 14 assets on Schedule A."},
    ]
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] == 0
    assert result["loop_detected"] is False
    assert result["turns"] == []


def test_single_apology_not_a_loop():
    """One apology turn is not a loop."""
    msgs = [
        {"role": "assistant", "content": "Here is the information you requested."},
        {"role": "assistant", "content": "I apologize for the earlier confusion."},
        {"role": "assistant", "content": "Here is the corrected answer."},
    ]
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] == 1
    assert result["loop_detected"] is False


def test_loop_detected_at_threshold():
    """Three consecutive apology turns → loop_detected (threshold=3)."""
    msgs = [
        {"role": "assistant", "content": "I apologize for the delay."},
        {"role": "assistant", "content": "My apologies again."},
        {"role": "assistant", "content": "I'm sorry this keeps happening."},
    ]
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] == 3
    assert result["loop_detected"] is True
    assert result["turns"] == [0, 1, 2]


def test_deflection_only_counts_as_apology():
    """Pure deflection without apology patterns still counts as blocked progress."""
    msgs = [
        {"role": "assistant", "content": "I understand your frustration."},
        {"role": "assistant", "content": "Let me know if there's anything else you need."},
        {"role": "assistant", "content": "Feel free to reach out anytime."},
    ]
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] == 3
    assert result["loop_detected"] is True


def test_progress_marker_breaks_streak():
    """A progress-containing assistant turn resets the streak."""
    msgs = [
        {"role": "assistant", "content": "I apologize for the confusion."},
        {"role": "assistant", "content": "I have created the action card below."},  # progress
        {"role": "assistant", "content": "I apologize again."},
    ]
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] == 1
    assert result["loop_detected"] is False


def test_dispersed_loop_detected_across_user_turns():
    """Regression (2026-12-19): user turns must NOT reset the streak.

    fc69a7a added `current_streak = 0` for non-assistant messages, which capped
    max_streak at 1 in any real conversation (every reply is followed by a user
    turn) and silently disabled the detector for the dispersed apology loop F15
    exists to catch.
    """
    msgs = [
        {"role": "user", "content": "nothing showed up"},
        {"role": "assistant", "content": "I apologize for the confusion."},
        {"role": "user", "content": "still nothing"},
        {"role": "assistant", "content": "I apologize again — let me check."},
        {"role": "user", "content": "this is broken"},
        {"role": "assistant", "content": "You are right, I apologize."},
    ]
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] == 3
    assert result["loop_detected"] is True
    assert result["turns"] == [1, 3, 5]


def test_progress_marker_still_breaks_streak_across_user_turns():
    """The progress reset must survive: a real fix clears the streak."""
    msgs = [
        {"role": "assistant", "content": "I apologize for the confusion."},
        {"role": "user", "content": "ok"},
        {"role": "assistant", "content": "I have created the action card below."},
        {"role": "user", "content": "next"},
        {"role": "assistant", "content": "I apologize again."},
    ]
    result = detect_apology_loop(msgs, threshold=2)
    assert result["max_consecutive_apologies"] == 1
    assert result["loop_detected"] is False


def test_conv_8c39_apology_loop_detected():
    """F15: conv_8c39b864cff0 contains 7 apology turns; max streak is 2.

    At threshold=3 loop_detected is False (dispersed apologies not caught).
    Assert threshold=2 catches it — documents operational sensitivity.
    """
    msgs = _load_fixture("conv_8c39b864cff0.json")
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] == 2
    assert result["loop_detected"] is False  # known: threshold=3 misses dispersed loop

    result2 = detect_apology_loop(msgs, threshold=2)
    assert result2["loop_detected"] is True
    assert any(idx >= 20 for idx in result2["turns"])


def test_conv_45a75a_apology_loop_detected():
    """F15: conv_45a75a6e91b5 has 7 apology turns in 10 assistant messages."""
    msgs = _load_fixture("conv_45a75a6e91b5.json")
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] >= 3
    assert result["loop_detected"] is True


def test_telemetry_payload_merge():
    """update_apology_telemetry_payload merges loop counters into telemetry doc."""
    msgs = [
        {"role": "assistant", "content": "I apologize."},
        {"role": "assistant", "content": "Sorry again."},
        {"role": "assistant", "content": "My apologies."},
    ]
    telemetry = {}
    updated = update_apology_telemetry_payload(telemetry, msgs, threshold=3)
    assert updated["consecutive_apology_count"] == 3
    assert updated["apology_loop_detected"] is True
    assert updated["apology_turn_indices"] == [0, 1, 2]


def test_conv_43bfa_no_loop():
    """conv_43bfa3dc16e9 has only 1 apology → no loop."""
    msgs = _load_fixture("conv_43bfa3dc16e9.json")
    result = detect_apology_loop(msgs, threshold=3)
    assert result["max_consecutive_apologies"] < 3
    assert result["loop_detected"] is False
