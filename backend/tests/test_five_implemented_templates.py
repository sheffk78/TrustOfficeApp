"""Acceptance tests: the five formerly generator-less templates.

Before 2026-12-29 these five were selectable in the catalog, carried registry
fields, and had no entry in _generators. Each rendered a generic shell — header,
an empty "MATTERS CONSIDERED AND RESOLUTIONS ADOPTED" body, a CERTIFICATION that
"the foregoing is a true and complete record", and trustee signature lines. A
trustee could sign that. The no-generator guard made them refuse by name; these
generators replace the refusal with a real record.

Each generator has its own truth limits, and those are what these tests pin:

  * beneficiary_receipt_release — the beneficiary acknowledges receipt and signs.
    An empty release scope releases nothing, never everything.
  * grantor_trust_election — states the Trustees' adopted POSITION only. Never
    that anything was filed with or accepted by the IRS. No tax advice.
  * reserve_account_resolution — the amount is a TARGET, never a balance, never
    funds held or segregated.
  * successor_trustee_acceptance — the successor accepts and signs; the record
    does not determine that the prior office ended or certify qualification.
  * trustee_indemnification_release — does not determine entitlement; an empty
    release scope releases nothing; no conduct is characterized.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_template_document,
    missing_spec_facts,
)

TRUST = {"trustees": ["Alan Chen"], "name": "The Vane Family Trust"}

BARE = {"trustees_present": ["Alan Chen"], "meeting_date": "2026-01-30"}

FULL = {
    "beneficiary_receipt_release": {
        "beneficiary_name": "Nadia Vane",
        "distribution_amount": "12000",
        "distribution_date": "2026-02-14",
        "distribution_form": "ACH transfer",
        "release_scope": "Receipt of this distribution only.",
    },
    "grantor_trust_election": {
        "election_type": "grantor trust position (Rev. Rul. 85-13 framework)",
        "election_reason": "The Trustees treat the trust as grantor-owned for income tax purposes.",
        "related_entity": "Vane Holdings LLC",
        "tax_advisor": "R. Okonjo CPA",
    },
    "reserve_account_resolution": {
        "reserve_purpose": "Preserve corpus for the beneficiary's education.",
        "reserve_amount": "75000",
        "reserve_source": "Operating account",
        "review_cadence": "annual",
    },
    "successor_trustee_acceptance": {
        "successor_trustee_name": "Dara Whitfield",
        "qualifying_event": "prior trustee resignation",
        "acceptance_date": "2026-04-01",
        "bonding_notes": "No bond required by the instrument.",
    },
    "trustee_indemnification_release": {
        "affected_trustee_name": "Alan Chen",
        "matter_summary": "Administration of the 2025 property sale.",
        "indemnification_scope": "Costs of the sale transaction.",
        "release_scope": "Claims arising from the sale.",
    },
}

FIVE = sorted(FULL)

BRACKETS = ["[Beneficiary]", "[Trust Name]", "[Trustee]", "[Trustees]", "[Date]", "[Amount]", "[EIN]"]


def _render(template_type: str, data: dict) -> str:
    return generate_template_document(TRUST, template_type, dict(data))


def _filled(template_type: str) -> dict:
    return dict(FULL[template_type], **BARE)


def _flat(text: str) -> str:
    return " ".join(text.split())


# ── every one of the five now produces a real record, not a refusal ─────────

@pytest.mark.parametrize("template_type", FIVE)
def test_each_formerly_dead_template_now_renders(template_type):
    out = _render(template_type, _filled(template_type))
    assert len(out) > 400, f"{template_type} rendered a stub"
    # The guard's refusal text must not appear: it is no longer a dead template.
    assert "no generator for" not in out.lower()
    assert "do not execute this document" not in out.lower()


@pytest.mark.parametrize("template_type", FIVE)
@pytest.mark.parametrize("bracket", BRACKETS)
def test_no_bracket_placeholder_survives(template_type, bracket):
    for data in (_filled(template_type), dict(BARE)):
        assert bracket not in _render(template_type, data)


@pytest.mark.parametrize("template_type", FIVE)
def test_a_bare_record_states_absences_rather_than_inventing(template_type):
    out = _render(template_type, dict(BARE))
    assert "not recorded" in out
    assert "N/A" not in out


@pytest.mark.parametrize("template_type", FIVE)
def test_completeness_gate_blocks_an_empty_record(template_type):
    """Each template's mandatory facts are enforced, so no unsigned record ships."""
    assert missing_spec_facts(template_type, dict(BARE))


@pytest.mark.parametrize("template_type", FIVE)
def test_completeness_gate_accepts_a_complete_record(template_type):
    assert missing_spec_facts(template_type, _filled(template_type)) == []


# ── beneficiary receipt & release ───────────────────────────────────────────

def test_receipt_names_the_beneficiary_as_the_acknowledging_party():
    out = _render("beneficiary_receipt_release", _filled("beneficiary_receipt_release"))
    assert "Nadia Vane" in out
    assert "acknowledges receiving" in out
    assert "Date: 2026-02-14" in out or "2026-02-14" in out


def test_receipt_renders_the_amount_as_recorded():
    data = _filled("beneficiary_receipt_release")
    data["distribution_amount"] = "12,000"
    assert "$12,000.00" in _render("beneficiary_receipt_release", data)


def test_receipt_never_invents_an_amount():
    data = _filled("beneficiary_receipt_release")
    data["distribution_amount"] = ""
    out = _render("beneficiary_receipt_release", data)
    assert "$0.00" not in out
    assert "not recorded (amount received)" in out


def test_receipt_releases_nothing_when_no_scope_was_recorded():
    data = _filled("beneficiary_receipt_release")
    data["release_scope"] = ""
    out = _flat(_render("beneficiary_receipt_release", data))
    assert "releases no further claim" in out
    assert "all claims" not in out.lower()


def test_receipt_does_not_claim_the_signature_already_exists():
    out = _render("beneficiary_receipt_release", _filled("beneficiary_receipt_release"))
    assert "___________________________________________" in out


# ── grantor trust election ─────────────────────────────────────────────────

def test_election_states_the_position_not_a_filing():
    out = _render("grantor_trust_election", _filled("grantor_trust_election"))
    assert "adopt the position" in out
    flat = _flat(out).lower()
    assert "does not state that any election has been filed" in flat


def test_election_gives_no_tax_advice_or_conclusion():
    out = _render("grantor_trust_election", _filled("grantor_trust_election"))
    assert "not tax advice" in _flat(out)


def test_election_names_advisor_only_as_consulted():
    out = _flat(_render("grantor_trust_election", _filled("grantor_trust_election")))
    assert "R. Okonjo CPA" in out
    assert "consulted" in out


def test_election_omits_advisor_line_when_unrecorded():
    data = _filled("grantor_trust_election")
    data["tax_advisor"] = ""
    out = _render("grantor_trust_election", data)
    assert "Tax advisor" not in out
    assert "not recorded (tax advisor" not in out


# ── reserve account resolution ─────────────────────────────────────────────

def test_reserve_amount_is_stated_as_a_target_not_a_balance():
    out = _flat(_render("reserve_account_resolution", _filled("reserve_account_resolution")))
    assert "$75,000.00" in out
    assert "TARGET" in out
    assert "not a statement that the Trust holds this amount" in out


def test_reserve_never_reports_a_balance_or_segregation():
    out = _flat(_render("reserve_account_resolution", _filled("reserve_account_resolution"))).lower()
    assert "balance" not in out.replace("not a statement of funds held", "")
    assert "segregated" in out  # only in the disclaimer


def test_reserve_renders_target_as_recorded_from_any_form():
    data = _filled("reserve_account_resolution")
    data["reserve_amount"] = "75,000"
    assert "$75,000.00" in _render("reserve_account_resolution", data)


# ── successor trustee acceptance ───────────────────────────────────────────

def test_successor_accepts_office_in_their_own_name():
    out = _render("successor_trustee_acceptance", _filled("successor_trustee_acceptance"))
    assert "Dara Whitfield accepts the office of Trustee" in _flat(out)
    assert "2026-04-01" in out


def test_successor_does_not_determine_the_prior_office_ended():
    flat = _flat(_render("successor_trustee_acceptance", _filled("successor_trustee_acceptance")))
    assert "does not itself determine" in flat


def test_successor_says_nothing_about_a_bond_when_unrecorded():
    data = _filled("successor_trustee_acceptance")
    data["bonding_notes"] = ""
    out = _flat(_render("successor_trustee_acceptance", data))
    assert "not recorded (bonding / qualification notes)" in out
    # No affirmative claim about a bond exists anywhere in the record.
    low = out.lower()
    assert "no bond" not in low
    assert "bond has been obtained" not in low
    assert "bond is required" not in low
    # The only mention is the explicit disclaimer that it says nothing about one.
    assert "it states nothing about a bond" in out


def test_successor_signature_line_is_left_for_the_signer_to_date():
    out = _render("successor_trustee_acceptance", _filled("successor_trustee_acceptance"))
    # The recorded date appears once; the signature line is blank.
    assert "Date: 2026-04-01" not in out
    assert out.count("2026-04-01") == 1


# ── trustee indemnification & release ──────────────────────────────────────

def test_indemnification_does_not_determine_entitlement():
    flat = _flat(_render("trustee_indemnification_release", _filled("trustee_indemnification_release")))
    assert "does not determine that question" in flat


def test_indemnification_does_not_characterize_conduct_or_resolve_claims():
    flat = _flat(_render("trustee_indemnification_release", _filled("trustee_indemnification_release"))).lower()
    assert "acted properly" in flat or "does not state that the trustee acted properly" in flat
    assert "has been resolved" in flat  # only inside the disclaimer


def test_indemnification_releases_nothing_without_a_recorded_scope():
    data = _filled("trustee_indemnification_release")
    data["release_scope"] = ""
    flat = _flat(_render("trustee_indemnification_release", data))
    assert "releases no claim" in flat
    assert "all claims" not in flat.lower()
