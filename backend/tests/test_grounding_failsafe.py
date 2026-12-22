"""Fail-safe behaviour when the runtime grounding gates crash (2026-12-22).

WHY THIS EXISTS
================
Before this change the stream path caught gate exceptions with a bare
"fail-open": the member's reply was returned untouched and unverified. That is
the worst failure mode for a fiduciary product — an assertion about the
member's own trust, presented as normal, that no gate ever checked.

The rules this file locks down:
  1. A crash must never be silent — it is recorded as a fired gate so the
     correction/telemetry path runs.
  2. The member must be told verification did not complete.
  3. The answer itself is kept (a technical error is a worse experience than a
     correct-but-unverified answer), and the note is applied exactly once.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routers.chat import _fail_safe_unverified_text  # noqa: E402

NOTE_MARKER = "could not finish checking this reply"


# ---------------------------------------------------------------------------
# The note contract
# ---------------------------------------------------------------------------


def test_note_is_added_to_a_real_answer():
    out = _fail_safe_unverified_text("Your trust has 4 assets on Schedule A.")
    assert NOTE_MARKER in out
    # The original answer survives — we label, we do not discard.
    assert "4 assets on Schedule A" in out


def test_original_answer_still_leads_the_message():
    """The note is a trailing caveat, not a replacement."""
    body = "Your Schedule A lists four assets."
    out = _fail_safe_unverified_text(body)
    assert out.startswith(body)


def test_note_is_not_applied_twice():
    once = _fail_safe_unverified_text("Some answer.")
    twice = _fail_safe_unverified_text(once)
    assert twice == once
    assert twice.count(NOTE_MARKER) == 1


def test_note_strips_trailing_whitespace_rather_than_stacking_blank_lines():
    out = _fail_safe_unverified_text("Answer.   \n\n\n")
    assert "Answer.\n\n_Note:" in out


def test_empty_text_still_yields_an_honest_message():
    out = _fail_safe_unverified_text("")
    assert NOTE_MARKER in out
    # No leading blank lines / dangling separator for an empty body.
    assert not out.startswith("\n")


def test_none_text_does_not_raise():
    out = _fail_safe_unverified_text(None)
    assert NOTE_MARKER in out


def test_note_does_not_print_a_route_or_url():
    """House rule: never surface a path/URL to a member."""
    out = _fail_safe_unverified_text("Answer.")
    lowered = out.lower()
    for banned in ("/api/", "http://", "https://", ".py", "routers/"):
        assert banned not in lowered


# ---------------------------------------------------------------------------
# The crash path must be fail-safe, not fail-open
# ---------------------------------------------------------------------------


def test_stream_gate_handler_records_a_flag_and_marks_text():
    """Source-level guard against a regression to bare fail-open.

    The previous implementation was two lines: log and `gate_flags = {}`. That
    shape silently presented unverified claims. Assert the handler now sets a
    flag, flags capability, and applies the honesty note.
    """
    path = os.path.join(os.path.dirname(__file__), "..", "routers", "chat.py")
    with open(path, "r", encoding="utf-8") as fh:
        src = fh.read()

    marker = "Grounding gates crashed (stream)"
    idx = src.index(marker)
    # Look at the handler body around the log call.
    window = src[idx: idx + 1800]

    assert 'gate_flags = {"gate_crashed": True}' in window, (
        "a gate crash must be recorded as a fired gate, not an empty dict"
    )
    assert "capability_flagged = True" in window, (
        "a gate crash must trigger the downstream correction path"
    )
    assert "_fail_safe_unverified_text" in window, (
        "a gate crash must mark the reply as unverified"
    )
    assert "grounding_gate_failures" in window, (
        "a gate crash must leave an audit record"
    )
    assert 'gate_flags = {}' not in window, (
        "bare fail-open regression: an empty flag dict hides the failure"
    )


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
