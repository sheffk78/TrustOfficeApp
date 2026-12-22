"""Unit tests for apology_detector.py — no mongomock required."""
import pytest

from apology_detector import (
    detect_apology_loop,
    _contains_apology,
    _is_deflection_only,
)


def test_no_apology_in_normal_reply():
    assert _contains_apology("Here is your Schedule A summary.") is False
    assert _is_deflection_only("Here is your Schedule A summary.") is False


def test_apology_detected():
    assert _contains_apology("I'm sorry, I can't do that.") is True
    assert _contains_apology("My apologies for the confusion.") is True


def test_loop_not_detected_below_threshold():
    messages = [
        {"role": "assistant", "content": "I'm sorry about that."},
        {"role": "user", "content": "ok"},
        {"role": "assistant", "content": "I apologize for the delay."},
    ]
    result = detect_apology_loop(messages, threshold=3)
    assert result["loop_detected"] is False
    # User turns do NOT reset the streak (fix 1364d45, 2026-12-19): resetting on
    # user turns — the behaviour fc69a7a introduced on 2026-12-08 — capped
    # max_consecutive_apologies at 1 in every real conversation and silently
    # disabled F15 for exactly the dispersed loops it exists to catch. This
    # fixture is the dispersed shape (apology / user turn / apology), so the
    # streak spans both apology turns: 2, still below threshold=3.
    assert result["max_consecutive_apologies"] == 2
    assert result["turns"] == [0, 2]


def test_loop_detected_at_threshold():
    messages = [
        {"role": "assistant", "content": "I'm sorry about that."},
        {"role": "assistant", "content": "My apologies again."},
        {"role": "assistant", "content": "I sincerely apologize."},
    ]
    result = detect_apology_loop(messages, threshold=3)
    assert result["loop_detected"] is True
    assert result["max_consecutive_apologies"] == 3


def test_streak_resets_on_non_apology():
    messages = [
        {"role": "assistant", "content": "I'm sorry."},
        {"role": "assistant", "content": "My apologies."},
        {"role": "assistant", "content": "Here is the document."},
        {"role": "assistant", "content": "Sorry about that."},
    ]
    result = detect_apology_loop(messages, threshold=3)
    assert result["loop_detected"] is False
    assert result["max_consecutive_apologies"] == 2


def test_deflection_only_without_progress():
    text = "I understand your frustration. Let me know if there's anything else."
    assert _is_deflection_only(text) is True


def test_deflection_with_progress_not_flagged():
    text = "I understand your frustration. Here is the action card to approve."
    assert _is_deflection_only(text) is False
