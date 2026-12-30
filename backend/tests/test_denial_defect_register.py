"""Replay the denial-specific HIGH defects from DEFECT-REGISTER-2026-12-29.

WHY THIS EXISTS
    The register lists 11 HIGH defects across two templates. Four are specific to
    this document (#11 beneficiary_request_denial):

        H1  a denial states the beneficiary requested $0.00
        H3  cross-reference to an "Alternative Offered" section that never renders
        H5  asserts a notice date is recorded in a record with no date field
        H6  points to trustees' notes that cannot exist in this template

    The rest (H2, H4, H7-H11) are shared distribution paths, replayed in
    test_distribution_defect_register.py.

    Each test below IS the defect's triggering input against the live generator.
    They exist so a regression fails here, in a test with the defect's name on it,
    rather than in a document a trustee signs.
"""
import os
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

from fastapi import HTTPException  # noqa: E402

from routers.minutes import generate_beneficiary_denial_content  # noqa: E402


# A complete, truthful denial. Every gated fact present, because the generator
# refuses to render when a required fact is missing — a partial fixture would
# fail for the wrong reason and prove nothing about the defect.
BASE = {
    "trust_name": "The Kohler Family Trust",
    "beneficiary_name": "Jordan Lee",
    "trustees_present": ["Jeffrey Kohler", "Ann Kohler"],
    "decision_date": "2026-02-20",
    "decision_method": "majority_vote_at_meeting",
    "request_type": "distribution",
    "request_amount": 25000,
    "request_date": "2026-02-01",
    "request_as_stated": "I need $25,000 for a down payment on a house.",
    "trust_provision_applied": (
        "Article IV, Section 4.2 limits distributions to health, education, "
        "maintenance and support."
    ),
    "information_reviewed": (
        "The written request dated 1 February 2026, the Article IV distribution "
        "standard, and the current statement for account ...4471."
    ),
    "opportunity_to_supplement": (
        "yes — the beneficiary was asked and given an opportunity to respond"
    ),
    "supplement_note": "The trustees asked for proof of the down payment. None was supplied.",
    "denial_reasons": [
        "A down payment is not a distribution for health, education, maintenance "
        "or support as Article IV, Section 4.2 uses those terms."
    ],
    "scope_of_denial": "entire_request",
    "notice_status": "not yet prepared",
}


def gen(**overrides) -> str:
    data = dict(BASE)
    data.update(overrides)
    return generate_beneficiary_denial_content(data)


# ── H1: a blank amount must not become $0.00 ────────────────────────────────
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_h1_blank_amount_never_renders_zero(blank):
    """The register's worst-looking example: one document saying both
    'requested ... $0.00' and 'I need $25,000 for a down payment.'"""
    doc = gen(request_amount=blank)
    assert "$0.00" not in doc, "a denial stated the beneficiary requested $0.00"
    assert "0.00" not in doc
    # The request must still be described, just without an invented figure.
    assert "Jordan Lee requested" in doc


def test_h1_recorded_amount_still_renders():
    doc = gen(request_amount=25000)
    assert "$25,000.00" in doc


def test_h1_formatted_amount_parses():
    """The frontend sends a formatted string on some paths."""
    doc = gen(request_amount="$25,000.00")
    assert "$25,000.00" in doc
    assert "$0.00" not in doc


# ── H3: no cross-reference to a section that does not exist ────────────────
def test_h3_partial_denial_without_alternative_does_not_cross_reference():
    """The old text said 'as described under Alternative Offered below' when no
    such section rendered. A partial denial recording no alternative."""
    doc = gen(scope_of_denial="part_with_alternative", alternative_offered="")
    assert "Alternative Offered below" not in doc, (
        "cross-reference printed with no section behind it"
    )
    # The gap must be visible and actionable, not silent.
    low = doc.lower()
    assert "alternative" in low
    assert "not recorded" in low or "no alternative" in low


def test_h3_partial_denial_with_alternative_renders_the_section():
    doc = gen(scope_of_denial="part_with_alternative",
              alternative_offered="Payment of $10,000 toward closing costs.")
    assert "Alternative Offered below" in doc
    assert "ALTERNATIVE OFFERED" in doc
    assert "$10,000" in doc


def test_h3_scope_absent_does_not_read_as_denial_of_everything():
    doc = gen(scope_of_denial="")
    low = doc.lower()
    assert "scope not recorded" in low, (
        "silence on scope lets the record read as a refusal of everything asked"
    )


# ── H5: notice date is either recorded or said to be unrecorded ────────────
def test_h5_notice_given_without_date_says_date_not_recorded():
    doc = gen(notice_status="notice given — date recorded in the record")
    assert "date of notice is not" in doc.lower()
    # It must never claim a date exists when none was recorded.
    assert "date recorded in the record" not in doc.lower()


def test_h5_notice_given_with_date_prints_the_date():
    """H5's real fix: the field exists now, so the promise is keepable."""
    doc = gen(notice_status="notice given — date recorded in the record",
              notice_date="2026-02-24")
    assert "February 24, 2026" in doc
    assert "date of notice is not recorded" not in doc.lower()


def test_h5_unprepared_notice_is_not_described_as_given():
    doc = gen(notice_status="not yet prepared")
    assert "notice has not yet been prepared" in doc.lower()
    assert "has been given to the beneficiary" not in doc.lower()


# ── H6: no pointer to notes that cannot exist in this template ─────────────
def test_h6_no_dangling_pointer_to_trustees_notes():
    """This template has no notes field, so it must never send the reader to one."""
    for scope in ("entire_request", "amount_only", "part_with_alternative"):
        doc = gen(scope_of_denial=scope)
        assert "see the trustees' notes" not in doc.lower()
        assert "trustees' notes" not in doc.lower()


# ── the grounds gate: a denial never invents a reason ──────────────────────
def test_no_grounds_refuses_or_names_the_gap():
    """THE CENTRAL DEFECT. The old generator invented three grounds when the
    trustee typed none: 'does not meet the distribution standards', 'not
    consistent with fiduciary duties', 'resources do not permit approval'.
    A fabricated ground is a false statement about why someone was refused money.
    """
    fabricated = [
        "does not meet the distribution standards",
        "not consistent with fiduciary duties",
        "resources do not permit approval",
    ]
    try:
        doc = gen(denial_reasons=[])
    except HTTPException:
        return  # refusing outright is a correct fix
    low = doc.lower()
    for phrase in fabricated:
        assert phrase not in low, f"generator invented a ground for denial: {phrase!r}"
    assert "no grounds recorded" in low or "must state the grounds" in low


def test_recorded_grounds_render_verbatim_in_order():
    reasons = ["First recorded ground.", "Second recorded ground."]
    doc = gen(denial_reasons=reasons)
    assert "1. First recorded ground." in doc
    assert "2. Second recorded ground." in doc
    assert doc.index("First recorded ground.") < doc.index("Second recorded ground.")


# ── assertions the record must never make ─────────────────────────────────
@pytest.mark.parametrize("phrase", [
    "effective immediately upon adoption",
    "vote: unanimous approval",
    "carefully reviewed and considered",
    "does not meet the distribution standards set forth in the trust indenture",
])
def test_banned_boilerplate_never_appears(phrase):
    doc = gen(scope_of_denial="entire_request")
    assert phrase not in doc.lower(), f"banned assertion rendered: {phrase!r}"


def test_review_rights_are_not_determined():
    doc = gen()
    assert "does not" in doc.lower()
    assert "right of review" in doc.lower()
    # It must disclaim, never deny the right.
    assert "no right of review" not in doc.lower()
    assert "is final" not in doc.lower()

# ── signature attestation must not state a position a trustee never took ───
@pytest.mark.parametrize("method", ["majority_vote_at_meeting", "unanimous_vote_at_meeting"])
def test_attestation_does_not_claim_every_signer_adopted_the_grounds(method):
    """Cross-family review 2026-12-30 (run b880fc4bf5ed).

    The attestation read 'participated in this decision and adopted the grounds
    stated above' for every signing trustee. On a majority vote the dissenting
    trustee did not adopt them — that is a recorded statement about a person's
    position that nobody recorded. 'Unanimous vote' is genuinely unanimous, so it
    stays; a bare majority does not.
    """
    doc = gen(decision_method=method)
    sig = doc[doc.find("TRUSTEE SIGNATURES"):]
    if method == "majority_vote_at_meeting":
        assert "adopted the grounds stated above" not in sig
        assert "records their position" in sig
    else:
        assert "adopted the grounds stated above" in sig


@pytest.mark.parametrize("method", ["unanimous_written_consent", "sole_trustee"])
def test_attestation_keeps_adoption_claim_when_decision_was_unanimous(method):
    doc = gen(decision_method=method)
    sig = doc[doc.find("TRUSTEE SIGNATURES"):]
    assert "adopted the grounds stated above" in sig
    assert "records their position" not in sig


def test_attestation_without_recorded_method_does_not_claim_adoption():
    """No method recorded means no basis for the adoption claim."""
    doc = gen(decision_method="")
    sig = doc[doc.find("TRUSTEE SIGNATURES"):]
    assert "adopted the grounds stated above" not in sig
