"""T2 — wedge loop breaks after repeated identical blocked claims."""
import pytest

from routers.chat import _update_loop_state


def test_de_wedge_breaks_after_repeated_identical_claims():
    action_card = {"type": "beneficiary_preview"}
    honest = "I haven't added any beneficiary yet."

    # First two identical attempts are tracked but do not break.
    s1 = _update_loop_state("conv_t2", action_card, honest)
    assert s1["break"] is False
    s2 = _update_loop_state("conv_t2", action_card, honest)
    assert s2["break"] is False

    # Third identical attempt triggers the break.
    s3 = _update_loop_state("conv_t2", action_card, honest)
    assert s3["break"] is True
    assert s3["identical_count"] >= 3
    assert "stopped after" in (
        f"{honest}\n\n[System note: I stopped after {s3['identical_count']} identical attempts. "
        f"Nothing further was attempted.]"
    ).lower()

    # A different honest form resets the counter.
    different = "I haven't added any trustee yet."
    s4 = _update_loop_state("conv_t2", action_card, different)
    assert s4["break"] is False
    assert s4["identical_count"] == 1


def test_single_pass_turn_not_affected():
    action_card = {"type": "asset_preview"}
    s = _update_loop_state("conv_single", action_card, "Honest single-pass reply.")
    assert s["break"] is False
    assert s["identical_count"] == 1
