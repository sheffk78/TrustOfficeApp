"""Replay the 11 HIGH defects from DEFECT-REGISTER-2026-12-29 against current code.

WHY THIS EXISTS
    The register was written 2026-12-29 and says these are live in production-shaped
    code paths. Two of the eleven (H10, H11) were already fixed before this file was
    written. A register is a snapshot, not a state — the only way to know whether a
    defect is still live is to feed its exact triggering input to the current
    generator and read the output.

    So each test here is the defect, not a description of it. If a test starts
    failing it means a real regression, not a stale expectation.

The register lives at:
    Kit/life/brands/TrustOffice/DEFECT-REGISTER-2026-12-29.md
"""
import os
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

from fastapi import HTTPException  # noqa: E402

from routers.minutes import (  # noqa: E402
    generate_distribution_content,
    missing_spec_facts,
    _parse_money,
)


# A complete, truthful recording. Each test changes ONE thing and asserts the
# defect's signature is absent. Baseline completeness matters: the generator
# refuses to render when a gated fact is missing, so a partial fixture would
# fail for the wrong reason.
BASE = {
    "trust_name": "The Kohler Family Trust",
    "meeting_date": "2026-02-20",
    "trustees_present": ["Jeffrey Kohler", "Ann Kohler"],
    "decision_method": "Unanimous written consent of both trustees",
    "distribution_total": 50000,
    "distribution_date": "2026-03-01",
    "distribution_purpose": "Education expenses for the beneficiary.",
    "funding_source": "Trust brokerage account ...4471",
    "available_balance_at": "2026-02-19",
    "post_distribution_solvent": True,
    "distribution_characterization": "Fiduciary accounting income",
    "tax_status": "Taxable to the beneficiary (DNI)",
    "conflict_determination": "No trustee has a conflict of interest",
    "recipient_is_payee": "yes",
    "distribution_items": [
        {"beneficiary_name": "Sarah Chen", "amount": 50000, "percentage": 100},
    ],
}


def gen(**overrides) -> str:
    data = dict(BASE)
    data.update(overrides)
    return generate_distribution_content(data)


# ── H1 (sibling template): a blank amount must not become $0.00 ──────────────
# Registered under beneficiary_request_denial but the root cause is the money
# parser shared by both templates. Asserted at the parser level so a fix in
# either template's builder cannot hide a regression in the parser.
@pytest.mark.parametrize("blank", [None, "", "   "])
def test_h1_blank_amount_is_absent_not_zero(blank):
    assert _parse_money(blank) is None, "a blank amount must be absent, never 0.00"


# ── H2: no bracket placeholder, and no unrecorded authority assertion ────────
def test_h2_unnamed_payee_refuses_rather_than_rendering_a_placeholder():
    """H2 was: '[authorized representative]' rendered into a signable record.

    The fix is stronger than removing the placeholder — the generator now refuses
    to produce a document at all when the payee is unnamed. Asserting the refusal
    is the point: a document that renders here would be the defect.
    """
    with pytest.raises(HTTPException) as exc:
        gen(recipient_is_payee="no — paid to an authorized representative",
            payee_name="", payee_authority="")
    assert exc.value.status_code == 422
    detail = str(exc.value.detail).lower()
    assert "payee" in detail
    assert "[" not in str(exc.value.detail)


def test_h2_never_asserts_unrecorded_authority():
    doc = gen(recipient_is_payee="no", payee_name="Ann Kohler", payee_authority="")
    assert "[authorized representative]" not in doc
    assert "who is authorized to receive" not in doc


def test_h2_named_payee_is_rendered_when_recorded():
    doc = gen(recipient_is_payee="no", payee_name="Ann Kohler",
              payee_authority="Durable power of attorney")
    assert "Ann Kohler" in doc
    assert "Durable power of attorney" in doc


# ── H4: a recorded insolvency must never be suppressed or papered over ──────
def test_h4_recorded_insolvency_is_stated_not_suppressed():
    """H4 was: the trustee recorded insolvency and the document hid it.

    The fix renders an 'ADVERSE SOLVENCY FINDING' block. Asserting the heading plus
    the substance — not the substring 'solven', which the prose does not use.
    """
    doc = gen(post_distribution_solvent=False)
    low = doc.lower()
    assert "adverse" in low, "the adverse finding has no heading; it could read as normal prose"
    assert "will not hold sufficient liquid funds" in low, (
        "the recorded insolvency is not stated plainly in the record"
    )


def test_h4_solvent_recording_is_not_flagged_adverse():
    """A clean solvency recording must not be stamped adverse, or the flag means nothing."""
    doc = gen(post_distribution_solvent=True)
    assert "adverse" not in doc.lower()


# ── H7: a blank percentage must not render as 0% ────────────────────────────
def test_h7_blank_percentage_is_not_zero_percent():
    doc = gen(distribution_items=[
        {"beneficiary_name": "Sarah Chen", "amount": 50000, "percentage": ""},
    ])
    assert "0% beneficial interest" not in doc, "blank percentage rendered as 0%"


# ── H8: a formatted total must parse, not collapse to $0.00 ─────────────────
@pytest.mark.parametrize("raw", ["$50,000.00", "50000", 50000, "50,000", 50000.0])
def test_h8_formatted_total_parses(raw):
    assert _parse_money(raw) == 50000.0, f"{raw!r} did not parse to 50000"


def test_h8_total_is_not_reported_as_zero():
    doc = gen(distribution_total="$50,000.00")
    assert "$0.00" not in doc, "the authorized total collapsed to $0.00"
    assert "$50,000.00" in doc


# ── H9: allocations without a name must not vanish silently ────────────────
def test_h9_unnamed_allocations_refuse_and_name_the_amount():
    """H9 was: $50,000 of allocations vanished and the record totalled $0.00.

    The fix refuses with a 422 that names the offending allocation and the money,
    so the trustee can see exactly what is missing. Silence was the defect.
    """
    with pytest.raises(HTTPException) as exc:
        gen(distribution_items=[{"amount": 30000}, {"amount": 20000}])
    assert exc.value.status_code == 422
    detail = str(exc.value.detail)
    assert "30,000" in detail, "the refusal does not name the amount, so the trustee cannot fix it"
    assert "beneficiary" in detail.lower()


def test_h9_named_allocations_reconcile():
    doc = gen(distribution_items=[
        {"beneficiary_name": "Sarah Chen", "amount": 30000},
        {"beneficiary_name": "Jordan Lee", "amount": 20000},
    ])
    assert "30,000" in doc and "20,000" in doc
    assert "reconciles to the authorized total of $50,000.00" in doc


# ── H10 / H11: decision_method must be collected, never fabricated ─────────
def test_h10_decision_method_is_not_defaulted_in_generator():
    """The generator must state the absence rather than invent a vote."""
    data = dict(BASE)
    data.pop("decision_method")
    doc = generate_distribution_content(data)
    low = doc.lower()
    assert "unanimous written consent" not in low or "not recorded" in low, (
        "the record asserted a unanimous consent nobody gave"
    )


def test_h11_decision_method_is_a_gated_fact():
    """A missing decision_method must block generation, not render a hole."""
    missing = missing_spec_facts("distribution_to_beneficiaries",
                                  {k: v for k, v in BASE.items() if k != "decision_method"})
    assert any("decision" in m.lower() for m in missing), (
        f"decision_method is not gated; missing list was {missing}"
    )


# ── the gate itself: every spec-required fact blocks a blank render ─────────
def test_every_gated_fact_blocks_generation_when_absent():
    for field in (
        "distribution_total", "distribution_date", "distribution_purpose",
        "funding_source", "available_balance_at", "post_distribution_solvent",
        "distribution_characterization", "tax_status", "conflict_determination",
        "recipient_is_payee", "decision_method", "distribution_items",
    ):
        data = {k: v for k, v in BASE.items() if k != field}
        missing = missing_spec_facts("distribution_to_beneficiaries", data)
        assert missing, f"{field} is absent but the gate did not block generation"


# ── negative money is a recording error, not an authorization ──────────────
def test_negative_total_is_rejected():
    with pytest.raises(HTTPException) as exc:
        gen(distribution_total=-50000)
    assert exc.value.status_code == 422
