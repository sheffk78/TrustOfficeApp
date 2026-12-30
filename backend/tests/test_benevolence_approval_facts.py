"""Acceptance tests: benevolence_approval.

The worst generator in the audit — four assertion classes in one signable
document, plus an unhandled crash.

What it did (all found 2026-12-29):

  * ``float(amount or 0)`` raised ValueError on "$5,000" and "12,500" — an
    unhandled 500 for a trustee typing an amount the way a person types it.
    A blank amount rendered "$0.00": a grant of nothing.
  * Announced four findings of fact recorded nowhere: "The need is genuine and
    verified", "The assistance aligns with the charitable purposes of this
    Trust", "The recipient meets the criteria established for benevolence
    assistance", "Providing this assistance is consistent with sound fiduciary
    principles" — three of them asserting the content of instruments the
    template has never read.
  * With no criteria supplied, FABRICATED four more, including "No conflict of
    interest exists among the Trustees" — a conflicts clearance nobody performed.
  * Had the trustees certify their own conduct ("have exercised due diligence
    ... and have acted in good faith").
  * Hardcoded "Vote: Unanimous approval" and "Effective Date: Immediately upon
    adoption".
  * Defaulted beneficiary_type to "individual" and payment_method to "check".
  * Rendered "[Beneficiary Name]" and "[Description of need]" when empty.
  * Dropped disbursement_date, which the form collects — a trustee entered a
    date and the document never carried it.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_benevolence_approval_content,
    generate_template_document,
    missing_spec_facts,
)

TRUST = {"trustees": ["Alan Chen"], "name": "The Vane Family Trust"}

BASE = {
    "trustees_present": ["Alan Chen"],
    "meeting_date": "2026-02-10",
    "beneficiary_name": "Nadia Vane",
    "beneficiary_type": "family",
    "benevolence_purpose": "medical",
    "purpose_description": "Emergency surgery following a car accident.",
    "amount": 5000,
    "disbursement_date": "March 1, 2026",
}


def _render(**over):
    return generate_template_document(TRUST, "benevolence_approval", dict(BASE, **over))


def _flat(text):
    return " ".join(text.split())


# ── the crash ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entered", ["$5,000", "12,500", "5000", "$500", "1,250.50"])
def test_amounts_a_trustee_actually_types_no_longer_crash(entered):
    """``float("$5,000")`` raised ValueError — an unhandled 500, not a document."""
    out = _render(amount=entered)
    assert "Grant amount: $" in out


@pytest.mark.parametrize("entered,shown", [
    ("$5,000", "$5,000.00"),
    ("12,500", "$12,500.00"),
    ("5000", "$5,000.00"),
    (5000, "$5,000.00"),
    (0, "$0.00"),
])
def test_amount_renders_once_from_any_form(entered, shown):
    line = [l for l in _render(amount=entered).splitlines() if "Grant amount" in l][0]
    assert line.strip() == f"Grant amount: {shown}"


@pytest.mark.parametrize("entered", ["", "   ", None, "abc"])
def test_a_blank_amount_is_never_a_zero_dollar_grant(entered):
    out = _render(amount=entered)
    assert "Grant amount: not recorded (grant amount)" in out
    assert "$0.00" not in out


# ── the four former determination findings ─────────────────────────────────

@pytest.mark.parametrize("phrase", [
    "genuine and verified",
    "charitable purposes of this Trust",
    "criteria established for benevolence assistance",
    "sound fiduciary principles",
    "determined that",
])
def test_the_record_reaches_no_finding_of_fact(phrase):
    assert phrase not in _render()


@pytest.mark.parametrize("fabrication", [
    "Need has been verified through appropriate inquiry",
    "Assistance is consistent with the Trust's charitable mission",
    "Resources are available",
    "No conflict of interest exists among the Trustees",
])
def test_the_former_fabricated_criteria_are_gone(fabrication):
    """With no criteria supplied, the old generator invented four bullets."""
    out = _render()
    assert fabrication not in out
    assert "No conflict of interest" not in out


def test_no_conflicts_clearance_is_ever_generated():
    """A conflicts clearance is a finding someone records, never a template."""
    for over in ({}, {"criteria_met": []}, {"criteria_met": None}):
        assert "conflict of interest" not in _render(**over).lower()


def test_recorded_criteria_are_listed_as_recorded():
    out = _render(criteria_met=["Financial hardship documented", "Assistance reviewed by two trustees"])
    assert "\u2022 Financial hardship documented" in out
    assert "\u2022 Assistance reviewed by two trustees" in out


def test_absent_criteria_are_named_not_invented():
    assert "not recorded (criteria confirmed)" in _render()


# ── self-certification and hardcoded decisions ─────────────────────────────

@pytest.mark.parametrize("phrase", [
    "exercised due diligence",
    "acted in good faith",
    "good faith",
    "due diligence",
])
def test_the_trustees_never_certify_their_own_conduct(phrase):
    """They appear only in the disclaimer that the record makes no such finding."""
    flat = _flat(_render()).lower()
    if phrase in flat:
        assert "does not certify the trustees' own conduct" in flat
        assert "makes no finding that the trustees exercised due diligence or acted in good faith" in flat


def test_no_hardcoded_vote_or_effective_date():
    out = _render()
    assert "Unanimous approval" not in out
    assert "Immediately upon adoption" not in out
    assert "Effective Date" not in out


def test_a_recorded_vote_is_reported_and_an_absent_one_stated():
    assert "Vote: unanimous written consent" in _render(vote="unanimous written consent")
    assert "Vote: Not recorded" in _render()


# ── defaults must never be filled in ──────────────────────────────────────

def test_an_unrecorded_beneficiary_type_is_not_an_individual():
    out = _render(beneficiary_type="")
    assert "Type: not recorded (beneficiary type)" in out
    assert "an individual" not in out


def test_an_unrecorded_purpose_category_is_not_assistance():
    out = _render(benevolence_purpose="")
    assert "Purpose category: not recorded (purpose category)" in out


def test_no_disbursement_method_is_invented():
    """It used to default to 'check'."""
    assert "check" not in _render().lower().replace("payments", "")
    assert "Disbursement method" not in _render()


def test_a_recorded_disbursement_method_is_reproduced():
    assert "Disbursement method: ACH transfer" in _render(payment_method="ACH transfer")


@pytest.mark.parametrize("recorded,shown", [
    ("individual", "an individual"),
    ("family", "a family"),
    ("organization", "an organization"),
])
def test_beneficiary_type_renders_as_recorded(recorded, shown):
    assert f"Type: {shown}" in _render(beneficiary_type=recorded)


def test_an_unknown_type_is_reproduced_not_mapped():
    assert "Type: estate" in _render(beneficiary_type="estate")


# ── the field the form collects and the generator dropped ──────────────────

def test_the_disbursement_date_the_form_collects_reaches_the_document():
    out = _render(disbursement_date="March 1, 2026")
    assert "Disbursement date: March 1, 2026" in out


def test_an_absent_disbursement_date_is_named():
    assert "Disbursement date: not recorded (disbursement date)" in _render(disbursement_date="")


def test_the_record_does_not_claim_the_disbursement_happened():
    flat = _flat(_render(disbursement_date="March 1, 2026")).lower()
    for claim in ("has been disbursed", "was disbursed", "funds have been paid",
                  "payment has been made", "has been delivered"):
        assert claim not in flat


# ── tax and scope limits ──────────────────────────────────────────────────

def test_the_record_disclaims_tax_and_legal_determination():
    flat = _flat(_render()).lower()
    assert "does not determine the tax treatment" in flat
    assert "not tax or legal advice" in flat


def test_no_brackets_or_na_survive_a_bare_record():
    out = generate_benevolence_approval_content({})
    assert "[" not in out
    assert "]" not in out
    assert "N/A" not in out


# ── the gate ──────────────────────────────────────────────────────────────

def test_the_gate_blocks_a_grant_with_no_beneficiary_need_or_amount():
    missing = missing_spec_facts("benevolence_approval", {})
    assert "Beneficiary Name" in missing
    assert "Purpose Description" in missing
    assert "Grant Amount" in missing


def test_the_gate_accepts_a_complete_grant():
    assert missing_spec_facts("benevolence_approval", dict(BASE)) == []


# ── the registry must describe what the generator needs ───────────────────

def test_the_registry_now_declares_fields_for_this_template():
    """It declared NO fields, which is why the drift gate could not see it."""
    from routers.template_registry import TEMPLATE_REGISTRY

    names = {f["name"] for f in TEMPLATE_REGISTRY["benevolence_approval"]["fields"]}
    assert names, "benevolence_approval must declare its fields"
    assert {"beneficiary_name", "purpose_description", "amount"} <= names


def test_the_registry_does_not_preselect_a_beneficiary_type_or_purpose():
    """Options only — no default value baked into the field definition."""
    from routers.template_registry import TEMPLATE_REGISTRY

    for f in TEMPLATE_REGISTRY["benevolence_approval"]["fields"]:
        assert "default" not in f, f"{f['name']} must not carry a default"
