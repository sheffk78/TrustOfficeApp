"""A recorded fact must survive generation whatever type the card supplies.

Live walkthrough 2027-01-02. The chat card sends numbers as JSON numbers —
interest_rate=3, loan_amount=10000, purchase_price=250000 — while these
renderers were written for strings:

    interest_rate = (data.get("interest_rate") or "").strip()
    # AttributeError: 'int' object has no attribute 'strip'

That did not produce a 500. Generation is wrapped, so the record was written
anyway and rendered as the generic scaffold:

    MATTERS CONSIDERED AND RESOLUTIONS ADOPTED
    The Trustees convened to conduct the business of the Trust, review its
    records, and confirm its compliance with the Declaration of Trust...

    CERTIFICATION
    The undersigned Trustee(s) hereby certify that the foregoing Minutes
    constitute a true, accurate, and complete record of the meeting.

...with blank signature lines, while the loan amount, the borrower and the
interest rate sat unused in template_data. Two records were affected
(minutes_617a9bddcae9, minutes_a8e9fec22215): a loan authorization that never
states the loan.

This is the same failure class as the general_meeting bug — a document that
certifies itself complete while omitting the substance — reached by a different
route. `_txt` is the single coercion point so the class cannot recur one field
at a time.
"""
import pytest

from routers.minutes import _dispatch_template_content, _txt

TRUST = {"name": "Test Trust", "trustees": ""}


# ── the coercion helper itself ────────────────────────────────────────────

@pytest.mark.parametrize(
    "raw,expected",
    [
        (3, "3"),
        (3.5, "3.5"),
        (0, "0"),
        (False, "False"),
        ("  hello  ", "hello"),
        ("", ""),
        (None, ""),
        (10000, "10000"),
    ],
)
def test_txt_coerces_every_card_type(raw, expected):
    assert _txt(raw) == expected


# ── numeric fields must not crash any renderer ────────────────────────────

NUMERIC_CASES = {
    "beneficiary_loan": (
        {"beneficiary_name": "Sarah Kohler", "loan_amount": 10000,
         "interest_rate": 3, "term_months": 24},
        ["10,000", "Sarah Kohler"],
    ),
    # loan_authorization deliberately refuses to name a counterparty without a
    # recorded direction (naming a borrower in a borrowing resolution misstates
    # who owes whom), so the direction is part of the case, not an omission.
    "loan_authorization": (
        {"loan_direction": "making", "borrower_name": "David Kohler",
         "loan_amount": 50000, "interest_rate": 5},
        ["50,000.00", "David Kohler"],
    ),
    "emergency_ratification": (
        {"action_date": "2027-01-05", "emergency_type": "Emergency repair",
         "actions_taken": "Authorized repair at 128 Maple Street",
         "cost_incurred": 6500},
        ["128 Maple Street"],
    ),
    "beneficiary_distribution_notice": (
        {"beneficiary_name": "Sarah Kohler", "distribution_amount": 25000,
         "distribution_date": "2027-03-15", "trustee_name": "Maria Kohler"},
        ["Sarah Kohler", "Maria Kohler", "2027-03-15"],
    ),
    "conflict_of_interest": (
        {"trustee_name": "David Kohler", "conflict_type": "ownership interest",
         "description": "Ownership interest in vendor.",
         "related_matter": "Vendor engagement"},
        ["David Kohler"],
    ),
    "trust_amendment": (
        {"amendment_type": "Distribution standard change",
         "current_provision": "HEMS only",
         "amended_provision": "Distribution standard is discretionary",
         "reasons_for_amendment": "Cost of living"},
        ["Distribution standard is discretionary"],
    ),
}


@pytest.mark.parametrize("template_type", sorted(NUMERIC_CASES))
def test_numeric_card_fields_do_not_break_generation(template_type):
    payload, expected = NUMERIC_CASES[template_type]
    body = _dispatch_template_content(template_type, TRUST, dict(payload))
    assert body.strip(), f"{template_type} produced no content"
    for needle in expected:
        assert needle in body, (
            f"{template_type}: {needle!r} is in template_data but missing from the "
            "document. An omitted fact that still certifies itself complete is worse "
            "than a visible blank."
        )


def test_loan_document_states_its_amount():
    """The specific failure: a loan authorization with no loan amount."""
    body = _dispatch_template_content(
        "beneficiary_loan", TRUST,
        {"beneficiary_name": "Sarah Kohler", "loan_amount": 10000, "interest_rate": 3},
    )
    assert "$10,000.00" in body
    assert "Principal Amount: not recorded" not in body


# ── no invented findings in an emergency ratification ─────────────────────

def test_emergency_ratification_does_not_invent_findings():
    """The trustees recorded what happened. They did not record findings of
    reasonableness, good faith, best interest, or an indemnity — and a
    ratification that grants an indemnity nobody voted is not a neutral error."""
    body = _dispatch_template_content(
        "emergency_ratification", TRUST,
        {"action_date": "2027-01-05", "emergency_type": "Emergency repair",
         "actions_taken": "Authorized repair at 128 Maple Street",
         "cost_incurred": 6500},
    )
    for invented in (
        "reasonable and necessary",
        "acted in good faith",
        "best interest of the Trust",
        "is indemnified",
    ):
        assert invented not in body, (
            f"{invented!r} is a finding no trustee recorded. It must not appear in "
            "a document the trustees sign."
        )
