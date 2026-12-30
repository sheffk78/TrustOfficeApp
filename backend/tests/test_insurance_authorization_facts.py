"""Acceptance tests for insurance_authorization.

The worst defect in this template was a pair of SILENT DEFAULTS. The registry
declared no fields, so the drift gate could see nothing, and the generator did:

    insurance_type = data.get("insurance_type", "property")
    policy_action  = data.get("policy_action", "obtain")

A trustee who opened the form and touched neither dropdown signed a record
authorizing the Trust to "obtain new property and casualty insurance" — an
action and a coverage class nobody selected, in a document that authorizes
spending. Nothing on its face revealed it had been defaulted.

These tests pin the record to what the trustees actually recorded.
"""

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    _SPEC_GATES,
    generate_insurance_authorization_content,
    missing_spec_facts,
)

GEN = generate_insurance_authorization_content
FULL = {
    "insurance_type": "property",
    "policy_action": "obtain",
    "insurer_name": "State Farm",
    "coverage_amount": "1,000,000",
    "premium_amount": "$5,000",
    "coverage_description": "Dwelling and liability",
    "policy_number": "POL-88421",
    "vote": "Unanimous",
    "effective_date": "2026-06-01",
}


# ── the silent defaults ────────────────────────────────────────────────────

def test_an_untouched_form_does_not_authorize_a_property_policy():
    """THE defect. Empty form must not produce "...to obtain new property
    and casualty insurance"."""
    out = GEN({})
    assert "property" not in out.lower()
    assert "obtain new" not in out.lower()
    assert "not recorded (policy action)" in out
    assert "not recorded (insurance type)" in out


def test_action_alone_does_not_imply_a_coverage_class():
    out = GEN({"policy_action": "cancel"})
    assert "cancel insurance of a type not recorded" in out
    assert "property" not in out.lower()


def test_type_alone_does_not_imply_an_action():
    out = GEN({"insurance_type": "life"})
    assert "action not recorded (policy action) regarding life insurance" in out
    assert "obtain" not in out.lower()


@pytest.mark.parametrize("recorded,phrase", [
    ("cyber", "renew existing Cyber insurance"),
    ("cyber_liability", "renew existing Cyber Liability insurance"),
    ("CYBER", "renew existing Cyber insurance"),
])
def test_a_recorded_type_outside_the_label_map_is_still_recorded(recorded, phrase):
    """An unrecognised choice is not an unrecorded one — it must not come back
    as 'type not recorded', and it needs its noun."""
    out = GEN({"policy_action": "renew", "insurance_type": recorded})
    assert phrase in out
    assert "not recorded (insurance type)" not in out


def test_a_type_already_saying_insurance_does_not_double_the_noun():
    out = GEN({"policy_action": "renew", "insurance_type": "cyber insurance"})
    assert "Cyber Insurance insurance" not in out


@pytest.mark.parametrize("action,phrase", [
    ("obtain", "obtain new"),
    ("renew", "renew existing"),
    ("modify", "modify"),
    ("cancel", "cancel"),
])
def test_each_recorded_action_renders_its_own_verb(action, phrase):
    out = GEN({"policy_action": action, "insurance_type": "liability"})
    assert f"authorizes the Trust to {phrase} liability insurance" in out


# ── fabricated content ─────────────────────────────────────────────────────

def test_a_blank_coverage_description_is_not_invented():
    """It used to say 'Standard coverage for Trust assets and operations' —
    a positive statement about what a policy covers, in a document an insurer
    may rely on."""
    out = GEN({"policy_action": "obtain", "insurance_type": "property"})
    assert "Standard coverage for Trust assets and operations" not in out
    assert "not recorded (coverage description)" in out


def test_no_prudential_or_evaluative_findings_are_announced():
    out = GEN(FULL).lower()
    for banned in [
        "prudent trust administration requires",
        "has evaluated the need for",
        "have reviewed available coverage options and determined",
        "is consistent with sound fiduciary",
    ]:
        assert banned not in out, banned


def test_the_record_states_its_own_limits():
    out = GEN(FULL)
    assert "RECORD LIMITS" in out
    for limit in ["adequate", "reasonable", "solvent", "admitted"]:
        assert limit in out.lower(), limit


def test_no_recurring_duty_is_imposed_on_trustees():
    out = GEN(FULL).lower()
    assert "annually" not in out
    assert "shall review insurance coverage" not in out


def test_the_record_does_not_confer_signing_authority():
    out = GEN(FULL)
    assert "does not itself confer a signing authority" in out


# ── hardcoded findings ─────────────────────────────────────────────────────

def test_vote_is_not_hardcoded():
    out = GEN(FULL)
    assert "Vote: Unanimous approval" not in out
    assert "Vote: Unanimous" in out  # recorded vote is reproduced


def test_an_absent_vote_is_stated_not_silent():
    out = GEN({"policy_action": "obtain", "insurance_type": "property"})
    assert "does not state a vote count or decision method" in out


def test_effective_date_is_not_hardcoded():
    out = GEN({"policy_action": "obtain", "insurance_type": "property"})
    assert "Immediately upon adoption" not in out
    assert "not recorded (effective date)" in out


# ── money and parties ──────────────────────────────────────────────────────

@pytest.mark.parametrize("typed", ["1000000", "1,000,000", "$1,000,000", 1000000])
def test_typed_amounts_are_accepted_not_crashed(typed):
    out = GEN({**FULL, "coverage_amount": typed})
    assert "$1,000,000.00" in out


def test_absent_amounts_are_stated_not_zeroed():
    out = GEN({"policy_action": "obtain", "insurance_type": "property"})
    assert "$0.00" not in out
    assert "not recorded (coverage amount)" in out
    assert "not recorded (annual premium)" in out


def test_no_premium_recorded_means_no_payment_authorized():
    out = GEN({"policy_action": "obtain", "insurance_type": "property"})
    assert "this record authorizes no payment" in out


def test_a_recorded_zero_premium_renders_as_zero():
    out = GEN({**FULL, "premium_amount": "0"})
    assert "$0.00" in out


def test_no_bracket_placeholders_survive():
    for data in [{}, FULL, {"policy_action": "renew"}]:
        out = GEN(data)
        assert not re.findall(r"\[[A-Za-z][^\]]{2,40}\]", out), data


def test_no_duplicated_currency_symbol():
    out = GEN(FULL)
    assert "$$" not in out


def test_policy_number_is_printed_only_when_recorded():
    assert "POL-88421" in GEN(FULL)
    assert "Policy Number" not in GEN({"policy_action": "obtain", "insurance_type": "property"})


def test_no_claim_that_a_policy_exists():
    out = GEN(FULL).lower()
    assert "is in force" not in out
    assert "was bound" not in out


# ── the gate ───────────────────────────────────────────────────────────────

def test_the_gate_blocks_an_incomplete_authorization():
    missing = missing_spec_facts("insurance_authorization", {"trustees_present": ["A"]})
    assert "Policy Action" in missing
    assert "Insurance Type" in missing


def test_the_gate_spec_matches_the_spec_file_labels():
    """Gate labels must be byte-identical to the spec's label fields."""
    import json
    from pathlib import Path

    spec = json.loads(
        (Path(__file__).resolve().parent.parent / "specs" / "insurance_authorization.json").read_text()
    )
    mandatory = {f["label"] for f in spec["required_facts"] if f["mandatory"]}
    gate = {label for _field, label in _SPEC_GATES["insurance_authorization"]}
    assert gate == mandatory


def test_the_gate_passes_once_both_choices_are_recorded():
    missing = missing_spec_facts(
        "insurance_authorization",
        {"trustees_present": ["Alan Chen"], "policy_action": "renew", "insurance_type": "life"},
    )
    assert "Policy Action" not in missing
    assert "Insurance Type" not in missing
