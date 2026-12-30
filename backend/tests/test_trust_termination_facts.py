"""trust_termination — a termination record may not find facts nobody recorded.

Background (defect register 2026-12-30). The trust_termination generator was one
of the zero-field templates: TEMPLATE_REGISTRY declared no fields, minutes._SPEC_GATES
had no entry, and the drift gate therefore had nothing to compare. Inside that blind
spot the generator emitted a signable instrument that:

  1. Announced four findings of fact the trustees recorded nowhere — that "all
     conditions precedent to termination have been satisfied", that termination was
     "in accordance with the Trust Indenture", and that "proper notice has been
     provided to all beneficiaries and interested parties".
  2. Defaulted every blank: reason -> "the Trust has accomplished its purposes",
     distribution_plan -> "pro rata to beneficiaries according to their interests",
     final_accounting_date -> "within 60 days", outstanding_obligations -> "None
     known at this time".
  3. Hardcoded "Vote: Unanimous approval" and printed the effective date twice.
  4. Rendered a bare ISO date into signed prose.
  5. Imposed six duties (liquidation, receipts and releases, final tax returns, tax
     clearance, discharge, record retention) and left dangling clauses when a field
     was blank ("WHEREAS ; and", "shall be prepared .").

Each test below fails on the old generator and names the defect it closes.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from routers.minutes import (  # noqa: E402
    generate_trust_termination_content,
    missing_spec_facts,
)

FULL = {
    "trustees_present": ["Jeff Kohler", "Ann Kohler"],
    "termination_date": "2026-03-01",
    "termination_reason": "All trust purposes have been accomplished and the sole beneficiary requests distribution.",
    "distribution_plan": "The remaining balance of account ...4471 is distributed to Ann Kohler outright.",
    "outstanding_obligations": "No debts are known. The 2026 income tax return remains to be filed.",
    "final_accounting_date": "June 30, 2026",
}


def _gen(**overrides):
    data = dict(FULL)
    data.update(overrides)
    return generate_trust_termination_content(data)


def _body(doc: str) -> str:
    """The document above the RECORD LIMITS disclaimer.

    The disclaimer necessarily names each finding the record does NOT make, so
    assertions about what the record states must be scoped to the body; a
    substring check over the whole document would pass for the wrong reason.
    """
    return doc.split("RECORD LIMITS", 1)[0]


# ── Class 1: no finding of fact ────────────────────────────────────────────────

def test_no_conditions_precedent_finding():
    """'All conditions precedent ... have been satisfied' was asserted unconditionally."""
    doc = _gen()
    assert "conditions precedent" not in doc.lower().replace(
        "any condition precedent", ""
    ), "the generator still asserts that conditions precedent were satisfied"


def test_no_instrument_conformity_finding():
    """The template has never read the trust instrument."""
    doc = _gen()
    assert "in accordance with the Trust Indenture" not in doc
    assert "consistent with the trust instrument" not in doc.lower().replace(
        "is authorized by or consistent with the trust instrument", ""
    )


def test_no_notice_finding():
    """There is no notice field, so notice was never recorded — and never asserted."""
    doc = _body(_gen())
    assert "proper notice has been provided" not in doc.lower()
    assert "notice has been given to" not in doc.lower()
    assert "notified" not in doc.lower()


def test_record_limits_block_states_what_is_not_determined():
    """A record that removes findings must say so, not fall silent."""
    doc = _gen()
    assert "RECORD LIMITS" in doc
    limits = doc.split("RECORD LIMITS", 1)[1]
    for phrase in (
        "condition precedent",
        "notice has been given",
        "final accounting has been prepared",
        "tax clearance",
        "discharged",
    ):
        assert phrase in limits, f"RECORD LIMITS does not disclaim {phrase!r}"


# ── Class 2: no defaulted fact ─────────────────────────────────────────────────

def test_blank_reason_is_not_defaulted():
    doc = _gen(termination_reason="")
    assert "accomplished its purposes" not in doc
    assert "not recorded (reason for termination)" in doc.lower()


def test_blank_distribution_plan_is_not_defaulted():
    """The invented pro rata scheme sat in the clause that distributes the money."""
    doc = _gen(distribution_plan="")
    assert "pro rata" not in doc.lower()
    assert "not recorded (distribution plan)" in doc.lower()


def test_blank_obligations_is_not_an_affirmative_claim():
    """'None known at this time' asserted that no debts exist."""
    doc = _gen(outstanding_obligations="")
    assert "none known" not in doc.lower()
    assert "not recorded (outstanding obligations)" in doc.lower()


def test_blank_final_accounting_is_not_defaulted():
    doc = _gen(final_accounting_date="")
    assert "within 60 days" not in doc
    assert "not recorded (final accounting due)" in doc.lower()


def test_untouched_form_defaults_nothing():
    """The realistic worst case: no field recorded at all.

    An untouched form serializes its fields as undefined, so the keys never
    reach the backend and dict.get(key, default) supplied all four defaults at
    once. This is the payload that produced a signable document terminating the
    trust for an invented reason, distributing it on an invented scheme, and
    stating that no obligations existed.
    """
    doc = generate_trust_termination_content({})
    low = doc.lower()
    assert "accomplished its purposes" not in low
    assert "pro rata" not in low
    assert "none known" not in low
    assert "within 60 days" not in doc
    assert "[Date]" not in doc
    # With no date recorded the record refuses to be executable rather than
    # inventing one.
    assert "NO TERMINATION DATE RECORDED" in doc
    assert "do not execute" in low


def test_no_dangling_clause_when_fields_are_blank():
    """The old text produced 'WHEREAS ; and' and 'shall be prepared .'."""
    doc = _gen(termination_reason="", distribution_plan="", final_accounting_date="")
    assert not re.search(r"WHEREAS\s*;", doc)
    assert not re.search(r"prepared\s*\.", doc)
    assert not re.search(r":\s*\n\s*\n\s*\n", doc)


# ── Class 3: no imposed duty, no discharge ─────────────────────────────────────

@pytest.mark.parametrize(
    "phrase",
    [
        "liquidate assets",
        "receipt and release",
        "final tax returns",
        "tax clearance",
        "discharged from further duty",
        "retained for the period required",
    ],
)
def test_no_imposed_duty(phrase):
    doc = _gen().lower()
    # The phrase may appear only inside the RECORD LIMITS disclaimer.
    body = doc.split("record limits", 1)[0]
    assert phrase not in body, f"the record still imposes: {phrase!r}"


# ── Class 4: vote and effective date ──────────────────────────────────────────

def test_vote_is_never_hardcoded():
    doc = _gen()
    assert "Unanimous approval" not in doc
    assert "Vote: Not recorded" in doc


def test_recorded_vote_is_reproduced():
    doc = _gen(vote="Unanimous written consent of all trustees")
    assert "Vote: Unanimous written consent of all trustees" in doc


def test_effective_date_appears_once():
    """The old text printed the termination date as both 'Effective' and a header."""
    doc = _gen()
    assert doc.count("March 01, 2026") == 2  # header fact + operative RESOLVED clause
    assert "Effective:" not in doc
    assert "Effective Date:" not in doc


# ── Class 5: date rendering ───────────────────────────────────────────────────

def test_iso_date_is_formatted_for_prose():
    doc = _gen(termination_date="2026-03-01")
    assert "2026-03-01" not in doc
    assert "March 01, 2026" in doc


def test_recorded_long_form_date_is_preserved():
    """A long-form date is re-rendered in the house format, never shifted.

    _fmt_iso_date normalizes zero-padding ("March 1" -> "March 01"). That is
    formatting, not a change of fact: the day must be the day recorded, and no
    other date may appear in its place.
    """
    doc = _gen(termination_date="March 1, 2026")
    assert "March 01, 2026" in doc
    assert "March 02, 2026" not in doc and "February" not in doc


# ── Class 6: the fact travels, verbatim ───────────────────────────────────────

def test_recorded_reason_is_reproduced_verbatim():
    doc = _gen()
    assert FULL["termination_reason"] in doc


def test_recorded_distribution_plan_is_reproduced_verbatim():
    doc = _gen()
    assert FULL["distribution_plan"] in doc


def test_recorded_obligations_are_reproduced_verbatim():
    doc = _gen()
    assert FULL["outstanding_obligations"] in doc


def test_multiline_plan_keeps_its_lines():
    plan = "First: the residence to Ann Kohler.\nSecond: the residue in equal shares."
    doc = _gen(distribution_plan=plan)
    assert "First: the residence to Ann Kohler." in doc
    assert "Second: the residue in equal shares." in doc


# ── Class 7: the gate that makes all of the above reachable ───────────────────

@pytest.mark.parametrize(
    "field,label",
    [
        ("termination_date", "Termination Date"),
        ("termination_reason", "Reason for Termination"),
        ("distribution_plan", "Distribution Plan"),
        ("outstanding_obligations", "Outstanding Obligations"),
    ],
)
def test_required_facts_are_gated(field, label):
    """With no registry fields and no gate, every one of these could ship blank."""
    data = dict(FULL)
    data[field] = ""
    missing = missing_spec_facts("trust_termination", data)
    assert label in missing, f"{field} is not enforced by _SPEC_GATES"


def test_a_complete_record_passes_the_gate():
    assert missing_spec_facts("trust_termination", FULL) == []


def test_blank_final_accounting_is_allowed():
    """The accounting deadline is optional — but it is never invented."""
    data = dict(FULL)
    data["final_accounting_date"] = ""
    assert "Final Accounting Due" not in missing_spec_facts("trust_termination", data)
