"""Spec conformance for trust_termination.

Spec: Kit/life/brands/TrustOffice/specs/trust_termination.json

These assert STRUCTURE, not prose. Each test names the defect it prevents, so a
future change that reintroduces the defect fails here with a reason rather than
shipping a plausible-looking record with a hole in it.

The defect register closed 14 classes in code but shipped no test, so nothing
stopped them coming back. This file is that stop. Trust termination is the
highest-stakes record in the set: it ends the trust and moves everything left.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import generate_trust_termination_content as gen  # noqa: E402


BASE = {
    "termination_date": "2026-06-30",
    "termination_reason": "The trust term expired by its own terms on June 30, 2026.",
    "distribution_plan": (
        "Remaining principal to be distributed in equal shares to the two named "
        "beneficiaries, per the schedule the trustees adopted June 12, 2026."
    ),
    "final_accounting_date": "within 90 days of termination",
    "outstanding_obligations": "Two invoices outstanding to counsel; amount disputed.",
}


def _doc(**over):
    d = dict(BASE)
    d.update(over)
    return gen(d)


# ── Banned 1: bracket placeholders ──────────────────────────────────────────

def test_never_emits_bracket_placeholders():
    """A bracket is a blank-fill slot in a document a trustee signs. Every
    unrecorded fact must be a stated absence naming what is missing."""
    doc = _doc(termination_reason="", distribution_plan="", outstanding_obligations="")
    for slot in ("[Date]", "[Trust Name]", "[Trustee Name]", "[Beneficiary Name]", "[Amount]"):
        assert slot not in doc


# ── Banned 2: 'N/A' / 'None' / 'Not specified' as a fact substitute ─────────

def test_never_substitutes_na_for_an_unrecorded_fact():
    doc = _doc(termination_reason="", final_accounting_date="", outstanding_obligations="")
    assert "N/A" not in doc
    assert "Not specified" not in doc


# ── Banned 3 + 4: invented distribution scheme ──────────────────────────────

def test_never_invents_a_distribution_scheme():
    """The prior text supplied 'pro rata to beneficiaries according to their
    interests' — a scheme nobody chose, in the clause that moves the money."""
    doc = _doc(distribution_plan="")
    assert "pro rata" not in doc.lower()
    assert "according to their interests" not in doc.lower()
    assert "Not recorded (distribution plan)" in doc


def test_states_the_distribution_plan_it_was_given():
    assert "equal shares to the two named beneficiaries" in _doc()


# ── Banned 5: invented statement that no debts exist ────────────────────────

def test_never_asserts_that_no_obligations_exist():
    """'None known at this time' is an affirmative statement about the trust's
    debts. A blank field is not evidence of solvency."""
    doc = _doc(outstanding_obligations="")
    assert "None known" not in doc
    assert "Not recorded (outstanding obligations)" in doc


def test_states_the_obligations_it_was_given():
    assert "Two invoices outstanding to counsel" in _doc()


# ── Banned 6: finding that conditions precedent were satisfied ──────────────

def test_makes_no_finding_of_compliance():
    """The template holds no condition and has never read the instrument. A
    finding of compliance is for the trustees and their counsel."""
    doc = _doc()
    assert "conditions precedent have been satisfied" not in doc.lower()
    assert "in accordance with the trust indenture" not in doc.lower()


# ── Banned 8: assertion that notice was given ───────────────────────────────

def test_never_asserts_notice_was_given():
    """There is no notice field. Any statement about notice is manufactured."""
    doc = _doc()
    assert "proper notice has been provided" not in doc.lower()
    assert "given to all beneficiaries" not in doc.lower()


# ── Banned 9 + 10: imposed duties / discharge ───────────────────────────────

def test_imposes_no_duty_and_discharges_nobody():
    """Liquidating assets, filing final returns and discharging trustees are
    legal effects this record cannot declare."""
    doc = _doc()
    assert "are hereby discharged" not in doc.lower()
    assert "shall liquidate" not in doc.lower()
    assert "must file" not in doc.lower()


def test_states_its_own_limits():
    """The record must carry the disclaimer that keeps it a record of action
    rather than a legal determination."""
    doc = _doc()
    assert "RECORD LIMITS" in doc
    assert "makes no finding" in doc.lower()


# ── Banned 11: hardcoded vote ───────────────────────────────────────────────

def test_never_hardcodes_a_vote():
    """'Unanimous approval' cannot appear unless the trustees recorded it."""
    doc = _doc()
    assert "Unanimous approval" not in doc


def test_states_the_vote_when_recorded():
    assert "unanimous" in _doc(decision_method="unanimous_written_consent").lower()


# ── Banned 12: effective date under two labels ──────────────────────────────

def test_prints_the_effective_date_under_one_label():
    """The prior text stated the date under both 'Termination Date' and a
    separate 'Effective' label. Two labels for one date invite a reading that
    they differ. Repeated mention inside a sentence is not a second label."""
    doc = _doc()
    labels = [ln for ln in doc.split("\n") if ln.strip().lower().startswith("effective")]
    assert labels == []
    assert "Termination Date: June 30, 2026" in doc
    assert "terminated effective June 30, 2026" in doc


# ── Banned 13: bare ISO date in signed prose ────────────────────────────────

def test_formats_dates_for_prose():
    """'2026-06-30' in a signature document is a data leak, not a date."""
    doc = _doc()
    assert "2026-06-30" not in doc
    assert "June 30, 2026" in doc


# ── Banned 14: dangling clause from a blank field ───────────────────────────

def test_leaves_no_dangling_clause():
    """'WHEREAS ; and' and 'shall be prepared .' are what an empty field
    renders as when absence is not handled explicitly."""
    doc = _doc(termination_reason="", distribution_plan="", final_accounting_date="",
               outstanding_obligations="")
    assert "; and" not in doc
    assert " ." not in doc
    assert "  " not in doc.split("\n")[0]


# ── Banned 15: certification of the trustees' own conduct ───────────────────

def test_certifies_no_conduct():
    doc = _doc().lower()
    for claim in ("acted prudently", "in good faith", "with due diligence", "acted loyally"):
        assert claim not in doc


# ── The execution gate ──────────────────────────────────────────────────────

def test_refuses_to_render_an_executable_record_without_a_date():
    """A termination resolution with no effective date is not signable. It must
    say so in the document, not render a blank."""
    doc = _doc(termination_date="")
    assert "do not execute this record" in doc.lower()


def test_resolution_without_a_reason_says_so_inline():
    """Pointing at a reason block that states its own absence reads as a
    cross-reference to a reason that exists."""
    doc = _doc(termination_reason="")
    assert "No reason for the termination is recorded" in doc


def test_a_date_alone_still_terminates():
    doc = _doc(termination_reason="")
    assert "is terminated effective June 30, 2026" in doc


# ── Nothing is defaulted ────────────────────────────────────────────────────

def test_empty_input_states_absences_and_invents_nothing():
    """The crash-on-empty regression plus every manufactured default at once."""
    doc = gen({})
    assert "do not execute this record" in doc.lower()
    assert "pro rata" not in doc.lower()
    assert "None known" not in doc
    assert "Not recorded (reason for termination)" in doc
    assert "Not recorded (distribution plan)" in doc
    assert "Not recorded (outstanding obligations)" in doc
    assert "Not recorded (final accounting due)" in doc


def test_whitespace_only_input_is_treated_as_absent():
    doc = _doc(termination_reason="   ", distribution_plan="\n\n")
    assert "Not recorded (reason for termination)" in doc
    assert "Not recorded (distribution plan)" in doc
