"""No card type may reach a member as a raw developer string, and no header line
may render a label with nothing after it.

Both found live in walkthroughs on 2027-01-02.

1. "Log the quarterly review for Q3 2026" produced a guided_minutes_logistics
   card. Approving it returned literally "Unknown action type:
   guided_minutes_logistics" to the member. That is an internal identifier
   leaking into customer-facing text, and it reads as a broken product.

2. The initial-meeting document printed "Trust Formation Date:" with nothing
   after it, because trust.start_date is an empty string on that record — the
   dict.get default never fires when the key exists and is "". A label followed
   by a colon and a blank line looks like a filled-in form that lost its value.
"""
import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
CHAT = (BACKEND / "routers" / "chat.py").read_text()


def test_guided_step_cards_are_treated_as_client_side_steps():
    """They are conversation steps, not writes — they must be intercepted before
    the ACTION_EXECUTION_MAP lookup, not fall through to the unknown-type path."""
    src = CHAT
    assert "_GUIDED_STEP_CARDS" in src
    for card in (
        "guided_minutes_logistics",
        "guided_minutes_asset",
        "guided_minutes_batch_confirm",
        "guided_minutes_decisions",
        "guided_minutes_resume",
        "guided_minutes_preview",
    ):
        assert f'"{card}"' in src, f"{card} must be intercepted"

    # The interception must precede the map lookup.
    intercept = src.index("_GUIDED_STEP_CARDS")
    lookup = src.index("mapping = ACTION_EXECUTION_MAP.get(card_type)")
    assert intercept < lookup


def test_unknown_action_type_never_leaks_to_the_member():
    """The internal name may be logged, never spoken."""
    src = CHAT
    start = src.index("if not mapping:")
    block = src[start : start + 1400]
    assert "Unknown action type: {card_type}" not in block, (
        "A raw internal card type must never be returned as member-facing text."
    )
    assert "logger.error" in block
    assert "message" in block, "the member needs a real sentence, not a bare error code"
    # And the sentence must not contain the internal identifier.
    msg = re.search(r'"message": \((.*?)\),\n', block, re.S)
    assert msg and "card_type" not in msg.group(1)


def test_initial_meeting_header_omits_unrecorded_lines():
    from routers.minutes import _initial_meeting_header

    absent = _initial_meeting_header("T", "", "2027-01-02", "", "", ["Trustee A"])
    assert "Trust Formation Date:" not in absent
    assert "Location:" not in absent
    assert "Time:" not in absent
    assert "Date: 2027-01-02" in absent

    present = _initial_meeting_header(
        "T", "2026-06-10", "2027-01-02", "10:00 AM", "Provo, UT", ["Trustee A"]
    )
    assert "Trust Formation Date: 2026-06-10" in present
    assert "Location: Provo, UT" in present

    # No line may end with a lone colon.
    for body in (absent, present):
        for line in body.splitlines():
            assert not re.search(r":\s*$", line), f"dangling label: {line!r}"
