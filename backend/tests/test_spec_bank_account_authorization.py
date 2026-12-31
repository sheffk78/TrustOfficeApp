"""Spec conformance for bank_account_authorization.

Spec: Kit/life/brands/TrustOffice/specs/bank_account_authorization.json

This is the document a bank opens an account on, so the account title and the
signatory list are load-bearing in a way prose is not. Each test names the defect
it prevents.

Nine defects were live in the shipped generator at 16e3b2f4, all reproduced
before being closed:
  1. ', a Private Irrevocable Trust' hardcoded on every trust — a revocable
     trust's banking document described itself as irrevocable
  2. the registry offers 'investment', the generator only mapped 'brokerage',
     so the UI's own option rendered 'a account'
  3. 'Vote: Unanimous approval' hardcoded regardless of how trustees acted
  4. 'Effective Date: Immediately upon adoption' hardcoded
  5. '[Bank Name]' bracket rendered into a signable resolution
  6. '[Amount]' bracket for an unrecorded deposit
  7. 'general trust administration' invented as a purpose
  8. a claim that the Trust Indenture authorizes the account — an instrument
     this template has never read
  9. no record-limits block, so the record read as a legal determination
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_bank_account_content as gen,
    trust_type_descriptor,
)

TRUST = {
    "name": "Kohler Family Trust",
    "trust_type": "revocable",
    "trustees": "Jeff Kohler, Marcia Kohler",
}

BASE = {
    "bank_name": "Zions Bank",
    "account_type": "checking",
    "purpose": "paying trust expenses",
    "authorized_signers": ["Jeff Kohler"],
    "signature_requirement": "any_one",
    "initial_deposit": 25000,
    "decision_method": "unanimous",
    "effective_date": "2027-01-15",
}


def _doc(**over):
    d = dict(BASE)
    d.update(over)
    return gen(d, TRUST)


# ── Defect 1: the trust's own descriptor, never an assumed one ──────────────

def test_revocable_trust_is_never_described_as_irrevocable():
    """The prior title hardcoded ', a Private Irrevocable Trust'. A bank opening
    an account titled that way has been told something materially false about
    the instrument, in the line the account is opened on."""
    doc = _doc()
    assert "Private Revocable Trust" in doc
    assert "Irrevocable" not in doc


def test_irrevocable_trust_is_described_as_irrevocable():
    doc = gen(BASE, {"name": "Kohler Family Trust", "trust_type": "irrevocable"})
    assert "Private Irrevocable Trust" in doc


def test_unrecorded_type_asserts_no_descriptor():
    """A type the trust does not state is not guessed. The title is the name
    alone rather than a wrong descriptor."""
    doc = gen(BASE, {"name": "Kohler Family Trust"})
    assert "Kohler Family Trust" in doc
    assert "Revocable" not in doc
    assert "Irrevocable" not in doc


def test_every_enum_type_maps_and_unknown_returns_empty():
    for t, expect in [
        ("revocable", "Private Revocable Trust"),
        ("revocable_living", "Private Revocable Living Trust"),
        ("irrevocable", "Private Irrevocable Trust"),
        ("irrevocable_family", "Private Irrevocable Family Trust"),
        ("family", "Private Family Trust"),
        ("charitable", "Private Charitable Trust"),
        ("special_needs", "Special Needs Trust"),
        ("land", "Land Trust"),
    ]:
        assert trust_type_descriptor({"trust_type": t}) == expect
    assert trust_type_descriptor({"trust_type": "nonsense"}) == ""
    assert trust_type_descriptor({}) == ""
    assert trust_type_descriptor(None) == ""


# ── Defect 2: the UI's own account types must all render ────────────────────

def test_every_registry_account_type_actually_renders():
    """The registry offers checking/savings/investment. The generator mapped
    'brokerage' and not 'investment', so a user picking the UI's own option got
    'a account'. Asserting only that the output is grammatical is not enough:
    an unmapped type degrades to 'type is not recorded', which reads fine and
    silently discards what the trustee chose. Each option must render its OWN
    noun phrase."""
    expect = {
        "checking": "a checking account",
        "savings": "a savings account",
        "investment": "a brokerage or investment account",
        "brokerage": "a brokerage or investment account",
        "money_market": "a money market account",
    }
    for at, phrase in expect.items():
        doc = gen(dict(BASE, account_type=at), TRUST)
        assert phrase in doc, f"{at} did not render as {phrase!r}"
        assert "type is not recorded" not in doc, f"{at} was discarded as unrecorded"
        assert "a account" not in doc, at
        assert "a investment" not in doc, at


def test_unrecorded_account_type_is_not_a_blank():
    doc = _doc(account_type="")
    assert "a account" not in doc
    assert "type is not recorded" in doc


# ── Defect 3: the vote the trustees actually recorded ──────────────────────

def test_never_hardcodes_a_unanimous_vote():
    """'Unanimous approval' on a resolution adopted by one trustee asserts a vote
    nobody took, in a document a bank relies on."""
    doc = _doc(decision_method="")
    assert "Unanimous approval" not in doc
    assert "does not state how it was adopted" in doc


def test_reproduces_the_recorded_vote():
    assert "Unanimous approval" in _doc(decision_method="unanimous")
    assert "majority" in _doc(decision_method="majority").lower()


# ── Defect 4: the effective date ───────────────────────────────────────────

def test_never_hardcodes_immediately_upon_adoption():
    doc = _doc(effective_date="")
    assert "Immediately upon adoption" not in doc
    assert "states no date on which it takes effect" in doc


def test_formats_the_effective_date_for_prose():
    """'2027-01-15' in a signature document is a data leak, not a date."""
    doc = _doc()
    assert "January 15, 2027" in doc
    assert "2027-01-15" not in doc


# ── Defects 5 and 6: no blank-fill slots ───────────────────────────────────

def test_never_renders_a_bank_name_slot():
    doc = _doc(bank_name="")
    assert "[Bank Name]" not in doc
    assert "an institution not recorded" in doc


def test_never_renders_an_amount_slot():
    doc = _doc(initial_deposit=0)
    assert "[Amount]" not in doc
    assert "No initial deposit is recorded" in doc


# ── Defect 7: no invented purpose ─────────────────────────────────────────

def test_never_invents_a_purpose():
    doc = _doc(purpose="")
    assert "general trust administration" not in doc
    assert "no purpose for the account being recorded" in doc


def test_states_the_recorded_purpose():
    assert "paying trust expenses" in _doc()


# ── Defect 8: no claim about an instrument never read ─────────────────────

def test_makes_no_claim_about_the_trust_indenture():
    """The resolution asserted 'the Trust Indenture authorizes the Trustees to
    open and maintain bank accounts'. The template has never read the Indenture.
    Assert the assertion itself, not just the word: a WHEREAS may name the
    instrument without claiming it authorizes anything, and that is fine."""
    doc = _doc().lower()
    assert "authorizes the trustees" not in doc
    assert "authorizes the trustees to open" not in doc
    assert "the trust indenture authorizes" not in doc
    # The RECORD LIMITS block legitimately says the record "makes no finding
    # about whether the instrument permits the account". That is a denial, not a
    # claim, so assert the affirmative form only.
    assert "indenture permits" not in doc
    assert "instrument authorizes" not in doc


# ── Defect 9: the record states its own limits ────────────────────────────

def test_carries_its_record_limits():
    doc = _doc()
    assert "RECORD LIMITS" in doc
    assert "makes no finding" in doc.lower()


def test_states_no_legal_conclusion():
    doc = _doc().lower()
    for claim in ("is valid", "validly", "in full force and effect", "duly authorized hereby"):
        assert claim not in doc


# ── The signatory snapshot ────────────────────────────────────────────────

def test_record_snapshot_beats_the_trust_trustee_list():
    """A trustee the form removed must not be restored by falling back to the
    trust's live list — that is a re-appointment nobody voted for."""
    doc = gen(dict(BASE, authorized_signers=["Jeff Kohler"], trustees_present=["Jeff Kohler"]), TRUST)
    assert "Jeff Kohler, Trustee" in doc
    assert "Marcia Kohler" not in doc


def test_falls_back_to_the_trust_only_with_no_trustee_fact_at_all():
    doc = gen({k: v for k, v in BASE.items() if k != "authorized_signers"}, TRUST)
    assert "Jeff Kohler, Trustee" in doc
    assert "Marcia Kohler, Trustee" in doc


def test_empty_snapshot_states_the_absence():
    doc = gen(dict(BASE, authorized_signers=[], trustees_present=[]), TRUST)
    assert "No trustee is recorded in this resolution" in doc


# ── Signature authority ───────────────────────────────────────────────────

def test_every_signature_requirement_renders():
    assert "Any one authorized Trustee" in _doc(signature_requirement="any_one")
    assert "Any two authorized Trustees" in _doc(signature_requirement="any_two")
    assert "$10,000.00" in _doc(signature_requirement="threshold")


def test_unrecorded_signature_authority_is_not_assumed():
    doc = _doc(signature_requirement="")
    assert "Any one authorized Trustee may sign individually" not in doc
    assert "signature authority for this account is not recorded" in doc


def test_threshold_respects_a_recorded_limit():
    doc = _doc(signature_requirement="threshold", signature_threshold=5000)
    assert "$5,000.00" in doc


# ── Nothing is defaulted ─────────────────────────────────────────────────

def test_empty_input_gates_and_invents_nothing():
    """The crash-on-empty and every manufactured default at once."""
    doc = gen({}, {})
    assert "NOT READY TO EXECUTE" in doc
    assert "[Bank Name]" not in doc
    assert "[Amount]" not in doc
    assert "Unanimous approval" not in doc
    assert "Immediately upon adoption" not in doc
    assert "general trust administration" not in doc
    assert "Indenture" not in doc


def test_whitespace_only_input_is_treated_as_absent():
    doc = _doc(bank_name="   ", purpose="  \n ", authorized_signers=["  "])
    assert "[Bank Name]" not in doc
    assert "an institution not recorded" in doc
    assert "no purpose for the account being recorded" in doc


def test_whitespace_signers_are_dropped_not_rendered_as_names():
    doc = _doc(authorized_signers=["Jeff Kohler", "  ", ""])
    assert "• Jeff Kohler, Trustee" in doc
    assert ", Trustee\n    • , Trustee" not in doc
