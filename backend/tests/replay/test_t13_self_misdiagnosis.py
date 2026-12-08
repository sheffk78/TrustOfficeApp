"""T13 — self-misdiagnosis guard (F10) using real Jerel transcript fixtures.

Tests that repeated identical guard outcomes trigger the de-wedge breaker,
preventing the assistant from spiraling into misdiagnosis.

The de-wedge logic lives in routers/chat.py:_update_loop_state().
"""
import json
import os
import sys

import pytest

# The de-wedge tracker is module-level in chat.py; import it indirectly.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from routers.chat import _update_loop_state


def test_single_pass_not_blocked():
    """A single guard hit does not break."""
    state = _update_loop_state(
        conversation_id="conv_single",
        action_card={"type": "log_minutes"},
        honest_form="I can't move files into the Vault directly.",
    )
    assert state["break"] is False
    assert state["identical_count"] == 1


def test_three_identical_breaks():
    """Three identical honest forms in a row → break=True (de-wedge)."""
    for i in range(1, 4):
        state = _update_loop_state(
            conversation_id="conv_X",
            action_card={"type": "log_minutes"},
            honest_form="I can't move files into the Vault directly.",
        )
    assert state["break"] is True
    assert state["identical_count"] == 3


def test_different_form_resets_counter():
    """A different honest form resets the identical counter."""
    _update_loop_state("conv_Y", {"type": "log_minutes"}, "Form A")
    _update_loop_state("conv_Y", {"type": "log_minutes"}, "Form A")
    state = _update_loop_state("conv_Y", {"type": "log_minutes"}, "Form B")
    assert state["break"] is False
    assert state["identical_count"] == 1


def test_cross_conversation_isolation():
    """Different conversation IDs do not share loop state."""
    _update_loop_state("conv_A", {"type": "x"}, "Same text")
    _update_loop_state("conv_A", {"type": "x"}, "Same text")
    _update_loop_state("conv_A", {"type": "x"}, "Same text")
    state_a = _update_loop_state("conv_A", {"type": "x"}, "Same text")
    assert state_a["break"] is True

    state_b = _update_loop_state("conv_B", {"type": "x"}, "Same text")
    assert state_b["break"] is False
    assert state_b["identical_count"] == 1


def test_misdiagnosis_patterns_in_transcripts():
    """F10: Verify known misdiagnosis phrases exist in conv_8c39 fixture."""
    path = os.path.join(os.path.dirname(__file__), "fixtures", "kratt", "conv_8c39b864cff0.json")
    with open(path) as f:
        data = json.load(f)
    msgs = data["messages"]
    assistant_texts = [m["content"] for m in msgs if m["role"] == "assistant"]
    misdiag_phrases = ["hard refresh", "session sync", "spam folder", "check filters"]
    found = []
    for text in assistant_texts:
        low = text.lower()
        for ph in misdiag_phrases:
            if ph in low:
                found.append(ph)
    assert len(found) >= 3, f"Expected ≥3 misdiagnosis phrases, found {len(found)}: {found}"
