"""T9 — date gate blocks wrong date claims."""
import pytest
import re
from datetime import datetime, timezone

from grounding_gates import DateGuard


def test_wrong_today_blocked():
    """F7: model says 'today is October 30' when server says December → blocked."""
    today = datetime.now(timezone.utc).strftime("%B %d, %Y").replace(" 0", " ")
    # Build a fabricated date that's definitely wrong
    text = "Today is October 30, 2026. Your deadline is tomorrow."
    guarded, flagged = DateGuard.check(text)
    assert flagged is True
    assert "did not match the current server date" in guarded.lower()


def test_correct_today_allowed():
    """Model states the actual server date → allowed."""
    today_month = datetime.now(timezone.utc).strftime("%B")
    today_day = datetime.now(timezone.utc).day
    text = f"Today is {today_month} {today_day}, 2026."
    guarded, flagged = DateGuard.check(text)
    assert flagged is False
    assert guarded == text


def test_short_form_today_allowed():
    """Short form 'today is December 4' when it's actually December 4 → allowed."""
    today_month = datetime.now(timezone.utc).strftime("%B")
    today_day = datetime.now(timezone.utc).day
    text = f"Today is {today_month} {today_day}."
    guarded, flagged = DateGuard.check(text)
    assert flagged is False


def test_general_chat_noop():
    """Text with no date claims → gate should pass silently."""
    text = "Please review the minutes before signing."
    guarded, flagged = DateGuard.check(text)
    assert flagged is False
    assert guarded == text
