"""A recorded decision must never render as "no resolutions were recorded".

Live walkthrough (2027-01-02), general_meeting. The member wrote "Key decision:
the budget of $12,000 was approved". The card extracted it correctly and the
value landed in template_data as key_decisions. The rendered document then said:

    MATTERS CONSIDERED AND RESOLUTIONS ADOPTED
    No resolutions were recorded at this meeting.

The cause: generate_general_meeting_content reads a structured ``resolutions``
list, but the chat card supplies ``key_decisions`` as free text. Nothing bridged
them, so the else-branch ran.

This is the most dangerous class of bug in this product. A blank is visibly
incomplete; this document instead asserts a fact that is false and that its own
template_data contradicts. A trustee who signs it certifies nothing was decided
while the record holds the decision.

The tests below pin the bridge in both directions — decisions present must
render, decisions genuinely absent must still say so honestly.
"""
from routers.minutes import _decisions_to_resolutions, generate_general_meeting_content


# The exact payload from the failing production record minutes_51a42eddfa91.
FAILING = {
    "agenda_items": "Approve the annual budget",
    "key_decisions": "The budget of $12,000 was approved.",
}


def test_recorded_decision_renders_as_a_resolution():
    body = generate_general_meeting_content(dict(FAILING))
    assert "No resolutions were recorded" not in body, (
        "The document claims no resolutions were recorded while template_data "
        "holds an approved decision. This is a false statement in a legal record."
    )
    assert "$12,000" in body, "The approved amount must appear in the resolution."
    assert "RESOLVED" in body


def test_decision_text_is_preserved_verbatim_as_the_resolved_clause():
    res = _decisions_to_resolutions(dict(FAILING))
    assert len(res) == 1
    assert res[0]["resolved_clauses"] == ["The budget of $12,000 was approved"]


def test_multiple_decisions_split_into_separate_resolutions():
    res = _decisions_to_resolutions(
        {"key_decisions": "Approve the budget. Appoint David Kohler as secretary."}
    )
    assert len(res) == 2
    joined = " ".join(r["resolved_clauses"][0] for r in res)
    assert "budget" in joined and "David Kohler" in joined


def test_decimal_amounts_are_not_split_into_two_decisions():
    """A naive sentence split on '.' would turn $12,000.50 into a truncated
    amount plus a fragment — a wrong figure in the record."""
    res = _decisions_to_resolutions(
        {"key_decisions": "Paid $1,250.50 for the survey completed by Acme."}
    )
    assert len(res) == 1
    assert "$1,250.50" in res[0]["resolved_clauses"][0]


def test_bulleted_decisions_are_split():
    res = _decisions_to_resolutions(
        {"key_decisions": "• Approved the budget\n• Ratified the insurance renewal"}
    )
    assert len(res) == 2


def test_no_decisions_still_states_the_absence_honestly():
    """The honest path must survive the fix: a meeting with nothing recorded
    should say exactly that, not invent a resolution."""
    body = generate_general_meeting_content({"agenda_items": "Approve the budget"})
    assert "No resolutions were recorded" in body
    assert "RESOLVED" not in body


def test_empty_key_decisions_does_not_create_a_phantom_resolution():
    for empty in ("", "   ", None, [], "."):
        res = _decisions_to_resolutions({"key_decisions": empty})
        assert res == [], f"{empty!r} produced a resolution out of nothing"


def test_structured_resolutions_win_over_free_text():
    """If a caller supplies real structured resolutions, they must be used and
    not diluted by the free-text bridge."""
    data = {
        "resolutions": [
            {
                "title": "Approve budget",
                "whereas_clauses": ["the trustees reviewed the budget"],
                "resolved_clauses": ["the budget is approved"],
            }
        ],
        "key_decisions": "some other text entirely",
    }
    body = generate_general_meeting_content(data)
    assert "the budget is approved" in body
    assert "some other text entirely" not in body


def test_derived_resolution_does_not_emit_whereas_placeholders():
    """The derived path supplies no background clause. It must render no
    WHEREAS at all rather than a fill-in-the-blank marker in a signed record."""
    body = generate_general_meeting_content(dict(FAILING))
    assert "[State the background" not in body
    assert "[State the specific action]" not in body
    assert "[Title]" not in body
