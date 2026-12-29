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
    afford a distribution it was never checked against."""
    doc = _doc(post_distribution_solvent=False)
    assert "sufficient liquid funds" not in doc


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
    """Regression: an unbound local ('reconcile') raised on empty input."""
    doc = gen({})
    assert isinstance(doc, str) and doc


def test_total_without_allocations_does_not_raise():
    doc = gen({"distribution_total": 1000})
    assert "$1,000.00" in doc
