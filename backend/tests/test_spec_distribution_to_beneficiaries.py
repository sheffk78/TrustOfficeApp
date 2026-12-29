"""Spec conformance for distribution_to_beneficiaries.

Spec: Kit/life/brands/TrustOffice/specs/distribution_to_beneficiaries.json

These assert STRUCTURE, not prose. Each test names the defect it prevents, so a
future change that reintroduces the defect fails here with a reason rather than
shipping a plausible-looking record with a hole in it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import generate_distribution_content as gen  # noqa: E402


BASE = {
    "distribution_total": 50000,
    "distribution_items": [
        {"beneficiary_name": "Sarah Chen", "amount": 30000, "percentage": 60},
        {"beneficiary_name": "David Chen", "amount": 20000, "percentage": 40},
    ],
    "distribution_date": "2026-03-01",
    "distribution_characterization": "principal",
    "distribution_purpose": "Fall 2026 tuition.",
    "funding_source": "Trust checking account at First National Bank",
    "available_balance_at": "2026-02-20",
    "post_distribution_solvent": True,
    "recipient_is_payee": "yes — paid directly to the beneficiary",
    "tax_status": "provisional — to be determined at tax closeout",
    "conflict_determination": "none declared",
    "decision_method": "unanimous_written_consent",
}


def _doc(**over):
    d = dict(BASE)
    d.update(over)
    return gen(d)


# ── Defect 1: manufactured governance ────────────────────────────────────────

def test_never_hardcodes_a_vote():
    """The prior version printed 'Vote: Unanimous approval' for every record,
    a fact no trustee ever asserted."""
    doc = _doc()
    assert "Unanimous approval" not in doc
    assert "Vote:" not in doc


def test_never_hardcodes_an_effective_date():
    """'Effective Date: Immediately upon adoption' was invented, not recorded."""
    assert "Immediately upon adoption" not in _doc()


def test_states_no_decision_method_when_none_was_chosen():
    doc = _doc(decision_method="")
    assert "Decision method" not in doc
    assert "unanimous" not in doc.lower()


def test_states_the_decision_method_it_was_given():
    assert "unanimous written consent" in _doc(decision_method="unanimous_written_consent").lower()


# ── Defect 2: unsubstantiated solvency ───────────────────────────────────────

def test_asserts_solvency_only_when_confirmed():
    doc = _doc(post_distribution_solvent=True)
    assert "sufficient liquid funds" in doc
    assert "remaining obligations" in doc


def test_makes_no_solvency_claim_when_unconfirmed():
    """Silence is the honest output. A record must not imply the trust can
    afford a distribution it was never checked against.

    2026-12-29 (defect H4): ``post_distribution_solvent=False`` is a RECORDED
    adverse finding, not silence. It must be rendered prominently and must never
    read as an unqualified authorisation. The affirmative solvency claim is
    still absent; the adverse finding is now explicitly present.
    """
    doc = _doc(post_distribution_solvent=False)
    assert "will hold sufficient liquid funds" not in doc
    assert "ADVERSE SOLVENCY FINDING" in doc
    assert "NOTWITHSTANDING" in doc


def test_still_records_the_funding_source_when_solvency_unconfirmed():
    doc = _doc(post_distribution_solvent=False)
    assert "First National Bank" in doc


# ── Defect 3: accounting character passed off as tax treatment ──────────────

def test_separates_fiduciary_accounting_from_tax():
    doc = _doc()
    assert "fiduciary accounting" in doc.lower()
    assert "does not by itself establish tax treatment" in doc
    assert "provisional" in doc


def test_final_tax_status_is_stated_differently_from_provisional():
    assert "determined for the applicable tax year" in _doc(
        tax_status="final — determined for the tax year")


# ── Allocation integrity ─────────────────────────────────────────────────────

def test_reconciles_a_balanced_schedule():
    doc = _doc()
    assert "reconciles to the authorized total" in doc


def test_flags_a_shortfall_and_refuses_to_read_as_complete():
    doc = _doc(distribution_items=[
        {"beneficiary_name": "Sarah Chen", "amount": 30000, "percentage": 60},
        {"beneficiary_name": "David Chen", "amount": 15000, "percentage": 30},
    ])
    assert "falls short of the authorized total" in doc
    assert "must be resolved before the record is executed" in doc


def test_flags_an_overallocation():
    doc = _doc(distribution_items=[
        {"beneficiary_name": "Sarah Chen", "amount": 60000, "percentage": 120},
    ])
    assert "exceeds the authorized total" in doc


# ── Authorized payee ─────────────────────────────────────────────────────────

def test_names_the_authorized_payee_when_not_the_beneficiary():
    doc = _doc(
        recipient_is_payee="no — paid to an authorized representative",
        payee_name="Linda Chen, as custodian for Sarah Chen",
        payee_authority="UTMA custodial account",
    )
    assert "Linda Chen" in doc
    assert "UTMA custodial account" in doc


def test_states_direct_payment_when_beneficiary_is_payee():
    assert "directly to each beneficiary" in _doc()


# ── What the record must never claim ─────────────────────────────────────────

def test_does_not_claim_payment_was_made():
    """A resolution proves authorization, not performance."""
    doc = _doc()
    assert "does not evidence that payment has been" in doc
    assert "authorizes a distribution" in doc


def test_does_not_claim_receipt():
    doc = _doc()
    assert "received" not in doc.lower().replace("does not evidence that payment has been\n   made or received", "")
    assert "acknowledg" not in doc.lower()


# ── Degenerate input must not crash ──────────────────────────────────────────

def test_empty_data_does_not_raise():
    """Regression: an unbound local ('reconcile') raised on empty input.

    2026-12-29 (defects H9 / spec tier-A ``distribution_items``): an empty
    allocation schedule is a MISSING fact, not an empty record. The generator
    must now fail naming the fact instead of printing
    ``[Beneficiary name]: $__________``. The regression this guards (an
    unbound local) is the opposite failure: a Python error instead of a
    controlled 422.
    """
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ei:
        gen({})
    assert ei.value.status_code == 422
    assert "Distribution items" in ei.value.detail


def test_total_without_allocations_does_not_raise():
    """2026-12-29 (defects H9 / spec tier-A ``distribution_items``): a total
    with no allocations is a schedule that authorises nothing to anyone. It
    must fail naming the missing schedule, not print a total over an empty
    list of recipients.
    """
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as ei:
        gen({"distribution_total": 1000})
    assert ei.value.status_code == 422
    assert "Distribution items" in ei.value.detail


# ── Gate 4 (browser pass) defects, 2026-12-29 ────────────────────────────────
# Each of these was found by filling the form in a real browser as a trustee
# would, not by reading the code. They are the failures the spec tests missed.

def test_dates_in_prose_are_human_readable():
    """A signed record must not print '2026-03-01' — that reads as a data field.

    Found in gate 4: the payment terms line rendered the raw ISO date while
    every other date in the document was rendered as 'March 01, 2026'.
    """
    doc = _doc()
    assert "on or before March 01, 2026" in doc
    assert "on or before 2026-03-01" not in doc
    assert "confirmed as of February 20, 2026" in doc
    assert "confirmed as of 2026-02-20" not in doc


def test_trust_descriptor_is_not_hardcoded_irrevocable():
    """The header described every trust as a 'Private Irrevocable Trust'.

    Found in gate 4: the trust under test is revocable. A record that
    misstates the instrument's revocability is wrong in a way a court reads.
    """
    from routers.minutes import _fmt_iso_date  # noqa: F401  (import sanity)
    # Generator-level: without trust_type context the line must simply be absent,
    # never a false claim.
    doc = _doc()
    assert "Private Irrevocable Trust" not in doc
