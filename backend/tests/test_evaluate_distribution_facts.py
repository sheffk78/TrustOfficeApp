"""Acceptance tests: evaluate_distribution.

This template records the facts the trustees had before them on a distribution
request. It is not a determination — the decision and its grounds belong to the
distribution record.

What it used to do (all found 2026-12-29):

  * "The Board of Trustees has completed its evaluation" — the record announcing
    that a deliberation had concluded.
  * "The Trustees affirm that this evaluation was conducted in good faith and in
    accordance with the Trustee's fiduciary duties of loyalty, prudence, and
    impartiality" — the trustees certifying their own compliance with their own
    duties, in the document they sign. That finding belongs to a court or the
    beneficiaries, never to the record that does the acting.
  * "Vote: Unanimous approval" and "Effective Date: Immediately upon adoption" —
    a vote nobody took and a date nobody set, hardcoded.
  * "the Trust's distribution standards" — presupposing the instrument says
    something the template cannot know.
  * "None" for past distributions and "Not specified" for the beneficiary's
    circumstances — each asserts a finding (there were none / they disclosed
    nothing) rather than naming an absence of records.
  * ``hems_category`` defaulted to "support" when unrecorded, silently choosing
    the standard the request is measured against.
  * ``"${requested_amount}"`` re-prefixed a dollar sign, so "$5,000" rendered as
    "$$5,000".
  * '[Beneficiary Name]' and '[Amount]' in a signable page when empty.
"""

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_evaluate_distribution_content,
    generate_template_document,
    missing_spec_facts,
)

TRUST = {"trustees": ["Alan Chen"], "name": "The Vane Family Trust"}

BASE = {
    "trustees_present": ["Alan Chen"],
    "meeting_date": "2026-01-30",
    "beneficiary_name": "Nadia Vane",
    "requested_amount": "5000",
    "hems_category": "education",
}


def _render(**over):
    return generate_template_document(TRUST, "evaluate_distribution", dict(BASE, **over))


def _flat(text):
    return " ".join(text.split())


# ── no determination, no self-certification ─────────────────────────────────

@pytest.mark.parametrize("phrase", [
    "has completed its evaluation",
    "completed its evaluation",
    "fiduciary duties",
    "good faith",
    "loyalty, prudence",
    "impartiality",
])
def test_the_record_never_certifies_the_trustees_own_conduct(phrase):
    out = _render()
    assert phrase not in _flat(out).lower()


def test_the_record_states_that_it_is_not_a_determination():
    flat = _flat(_render())
    assert "does not record a determination" in flat
    assert "whether a distribution is made" in flat


def test_the_record_does_not_state_the_request_was_approved_or_denied():
    """Affirmative wording only — the disclaimer itself uses the two words."""
    flat = _flat(_render())
    assert "granted or denied" in flat  # the disclaimer
    low = flat.lower()
    for claim in ("is approved", "is denied", "was approved", "was denied",
                  "request approved", "request denied", "distribution approved",
                  "distribution denied", "hereby approve", "hereby deny"):
        assert claim not in low
    assert "nothing in this record states that the request was granted or denied" in low


def test_no_hardcoded_vote_or_effective_date():
    out = _render()
    assert "Unanimous approval" not in out
    assert "Immediately upon adoption" not in out
    assert "Effective Date" not in out


def test_a_recorded_vote_is_reported_and_an_absent_one_stated():
    assert "Vote: unanimous written consent" in _render(vote="unanimous written consent")
    assert "Vote: Not recorded" in _render()


def test_no_reference_to_distribution_standards_the_template_cannot_know():
    assert "distribution standards" not in _flat(_render()).lower()


# ── the HEMS category must never be invented ────────────────────────────────

def test_an_unrecorded_category_is_not_resolved_to_a_prong():
    out = _render(hems_category="")
    assert "not recorded (HEMS category)" in out
    for prong in ("Support", "Education", "Maintenance", "Health"):
        assert f"HEMS category: {prong}" not in out


def test_the_gate_requires_a_category():
    assert "HEMS Category" in missing_spec_facts("evaluate_distribution", dict(BASE, hems_category=""))


def test_each_prong_renders_as_recorded():
    for prong, shown in [
        ("health", "Health (medical)"),
        ("education", "Education"),
        ("maintenance", "Maintenance"),
        ("support", "Support"),
        ("other", "Other"),
    ]:
        assert f"HEMS category: {shown}" in _render(hems_category=prong)


def test_an_unknown_prong_is_reproduced_not_mapped():
    """"whatever the trustees typed" beats "whatever we think they meant"."""
    assert "HEMS category: hardship" in _render(hems_category="hardship")


# ── money ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("entered,shown", [
    ("5000", "$5,000.00"),
    ("5,000", "$5,000.00"),
    ("$5,000", "$5,000.00"),
    ("18500", "$18,500.00"),
    ("0", "$0.00"),
])
def test_amount_renders_once_from_any_form_the_trustee_types(entered, shown):
    line = [l for l in _render(requested_amount=entered).splitlines() if "Requested amount" in l][0]
    assert line.strip() == f"Requested amount: {shown}"


def test_no_double_currency_symbol():
    """The defect: ``"${requested_amount}"`` over a user-typed "$5,000"."""
    out = _render(requested_amount="$5,000")
    assert "$$" not in out
    assert "$$5,000" not in out


@pytest.mark.parametrize("entered", ["", "   ", "abc", None])
def test_an_unparseable_amount_is_a_stated_absence_never_zero(entered):
    out = _render(requested_amount=entered)
    assert "not recorded (requested amount)" in out
    assert "$0.00" not in out


# ── absences, not findings ─────────────────────────────────────────────────

@pytest.mark.parametrize("field,label", [
    ("request_purpose", "purpose"),
    ("beneficiary_financial_situation", "beneficiary financial situation"),
    ("beneficiary_other_resources", "other resources"),
    ("past_distributions_note", "past distributions"),
])
def test_unrecorded_facts_are_named_not_characterized(field, label):
    out = _render(**{field: ""})
    assert f"not recorded ({label})" in out


def test_past_distributions_is_never_reported_as_none():
    """'None' asserts there were no prior distributions; that is a finding."""
    out = _render(past_distributions_note="")
    assert "Past distributions: None" not in out
    assert "not recorded (past distributions)" in out


def test_circumstances_are_never_reported_as_not_specified():
    out = _render(beneficiary_financial_situation="", beneficiary_other_resources="")
    assert "Not specified" not in out


def test_no_brackets_survive_a_bare_record():
    out = generate_evaluate_distribution_content({"trustees_present": ["Alan Chen"]})
    assert "[" not in out
    assert "]" not in out
    assert "N/A" not in out


# ── the gate ───────────────────────────────────────────────────────────────

def test_the_gate_blocks_a_request_with_no_beneficiary_or_amount():
    missing = missing_spec_facts("evaluate_distribution", {"trustees_present": ["Alan Chen"]})
    assert "Beneficiary Name" in missing
    assert "Requested Amount" in missing
    assert "HEMS Category" in missing


def test_the_gate_accepts_a_complete_request():
    assert missing_spec_facts("evaluate_distribution", dict(BASE)) == []


# ── the form must not pre-select the prong either ──────────────────────────

def test_the_frontend_does_not_default_the_hems_category():
    """The same defect existed in the UI: ``hems_category: 'education'``."""
    form = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "frontend", "src", "pages", "MinutesTemplateFormPage.js",
    )
    if not os.path.exists(form):
        pytest.skip("frontend not present")
    src = open(form).read()
    # Locate the evaluation state block and assert its category starts empty.
    start = src.index("const [evalData, setEvalData] = useState({")
    block = src[start:start + 600]
    assert re.search(r"hems_category:\s*''", block), (
        "the evaluation form pre-selects a HEMS category, deciding the prong "
        "before the trustee reads the request"
    )


def test_the_registry_offers_every_option_the_spec_requires():
    """The registry typed the field 'select' with no options at all."""
    from routers.template_registry import TEMPLATE_REGISTRY

    field = [f for f in TEMPLATE_REGISTRY["evaluate_distribution"]["fields"]
             if f["name"] == "hems_category"][0]
    assert field["type"] == "select"
    assert field.get("options") == ["health", "education", "maintenance", "support", "other"]
