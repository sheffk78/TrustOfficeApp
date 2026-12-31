"""Spec conformance for bank_account_authorization.

Spec: Kit/life/brands/TrustOffice/specs/bank_account_authorization.json

This is the document a bank opens an account on, so the account title and the
signatory list are load-bearing in a way prose is not. Each test names the defect
it prevents.

DESIGN (council 2026-12-30): an incomplete record is REFUSED, not rendered with a
warning banner. A banner is an informational control, and a signature page
circulated alone never sees it. _SPEC_GATES blocks the product path earlier; the
generator raises 422 itself so a direct caller cannot obtain a body either.

Defects live in the ORIGINAL generator at 16e3b2f4, all reproduced before being
closed:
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

Defects that SURVIVED the first rewrite (adversarial review 2026-12-30):
 10. a bracket sentinel ('[Bank Name]', '[Institution Name]') passed the gate
     because the gate tested truthiness and a sentinel is non-empty
 11. the threshold path used int() on a field the registry declares 'currency',
     so the field's own output ('$10,000.00') raised ValueError — a 500
 12. an absent threshold silently became a $10,000 signing limit nobody recorded
 13. a negative threshold printed as '$-5,000.00'
 14. a fractional threshold truncated (5000.99 -> $5,000.00), changing the rule
 15. a recorded-but-unmapped account type ('cd') was discarded and the document
     claimed nothing was recorded
 16. 'ANY_ONE' reported a recorded signature requirement as unrecorded
 17. a string authorized_signers was iterated character by character into
     signatories named 'J', 'e', 'f'
 18. whitespace initial_deposit raised TypeError
 19. int 0 rendered as an absence while the string '0' rendered $0.00
 20. placeholder and impossible dates ('2027-02-30', '[Effective Date]') were
     printed into the signature line
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import HTTPException  # noqa: E402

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


def _refused(**over):
    """Generate with an override and return the refusal detail."""
    with pytest.raises(HTTPException) as exc:
        gen(dict(BASE, **over), TRUST)
    assert exc.value.status_code == 422
    return str(exc.value.detail)


# ── The hard block (council 2026-12-30) ───────────────────────────────────

def test_missing_bank_name_refuses_instead_of_rendering_a_slot():
    """'[Bank Name]' is truthy, so the old gate let it through and printed it
    into the resolution as the institution the account sits at."""
    assert "Bank Name" in _refused(bank_name="")


def test_bracket_sentinel_is_treated_as_absent_not_as_a_fact():
    """The frontend seeds unfilled fields with a bracket sentinel. A sentinel is
    an unrecorded fact, and this template was rewritten precisely to stop it
    reaching the signature line — yet it survived the gate's truthiness test."""
    for sentinel in ("[Bank Name]", "[bank name]", "[Institution Name]", "  [Bank Name]  "):
        assert "Bank Name" in _refused(bank_name=sentinel), sentinel


def test_missing_account_type_refuses():
    assert "Account Type" in _refused(account_type="")


def test_missing_signers_refuses():
    """authorized_signers is mandatory in the spec but was absent from the old
    gate, so an empty list rendered 'No trustee is recorded' inside a full
    signable resolution."""
    assert "Authorized Signers" in _refused(authorized_signers=[])


def test_empty_record_refuses_naming_all_three_facts():
    with pytest.raises(HTTPException) as exc:
        gen({}, {})
    detail = str(exc.value.detail)
    assert "Bank Name" in detail
    assert "Account Type" in detail
    assert "Authorized Signers" in detail


def test_whitespace_and_placeholder_values_are_not_facts():
    """A hard gate invites 'TBD' and 'N/A' to unlock the document. Neither is a
    recorded fact, so neither may satisfy the gate."""
    for junk in ("   ", "\n", "TBD", "tbd", "N/A", "None", "unknown", "?", "-"):
        assert "Bank Name" in _refused(bank_name=junk), repr(junk)


def test_refusal_never_leaks_a_document_body():
    """The refusal must not hand back a signable resolution alongside the error."""
    with pytest.raises(HTTPException) as exc:
        gen({}, {})
    detail = str(exc.value.detail)
    assert "NOW, THEREFORE" not in detail
    assert "TRUSTEE SIGNATURES" not in detail


# ── Defect 1: the trust's own descriptor, never an assumed one ─────────────

def test_revocable_trust_is_never_described_as_irrevocable():
    doc = _doc()
    assert "Private Revocable Trust" in doc
    assert "Irrevocable" not in doc


def test_irrevocable_trust_is_described_as_irrevocable():
    doc = gen(BASE, {"name": "Kohler Family Trust", "trust_type": "irrevocable"})
    assert "Private Irrevocable Trust" in doc


def test_unrecorded_type_asserts_no_descriptor():
    doc = gen(BASE, {"name": "Kohler Family Trust"})
    assert "Kohler Family Trust" in doc
    assert "Revocable" not in doc
    assert "Irrevocable" not in doc


def test_embedded_bracket_in_trust_name_does_not_reach_the_title():
    """The guard was startswith('[') and endswith(']'), so '[Trust Name] Family
    Trust' survived into the account title — the line the bank opens on."""
    doc = gen(BASE, {"name": "[Trust Name] Family Trust", "trust_type": "revocable"})
    assert "[Trust Name]" not in doc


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


# ── Defects 2 and 15: account type ────────────────────────────────────────

def test_every_registry_account_type_actually_renders():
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


def test_unmapped_but_recorded_type_is_reproduced_not_discarded():
    """A recorded 'cd' was silently dropped and the document claimed no type was
    recorded — asserting an absence about a value the trustee actually supplied."""
    doc = gen(dict(BASE, account_type="cd"), TRUST)
    assert 'recorded as "cd"' in doc
    assert "type is not recorded" not in doc


# ── Defect 3: the vote the trustees actually recorded ─────────────────────

def test_never_hardcodes_a_unanimous_vote():
    doc = _doc(decision_method="")
    assert "Unanimous approval" not in doc
    assert "does not state how it was adopted" in doc


def test_reproduces_the_recorded_vote():
    assert "Unanimous approval" in _doc(decision_method="unanimous")
    assert "majority" in _doc(decision_method="majority").lower()


# ── Defect 4 and 20: the effective date ───────────────────────────────────

def test_never_hardcodes_immediately_upon_adoption():
    doc = _doc(effective_date="")
    assert "Immediately upon adoption" not in doc
    assert "states no date on which it takes effect" in doc


def test_formats_the_effective_date_for_prose():
    """'2027-01-15' in a signature document is a data leak, not a date."""
    doc = _doc()
    assert "January 15, 2027" in doc
    assert "2027-01-15" not in doc


def test_impossible_or_placeholder_dates_are_absent_not_rendered():
    """_fmt_iso_date returns unparseable input unchanged so it never substitutes
    a date, which means the caller cannot tell a date from garbage. It must."""
    for bad in ("2027-02-30", "2027-13-45", "not a date", "[Effective Date]", "[Date]"):
        doc = _doc(effective_date=bad)
        assert "states no date on which it takes effect" in doc, bad
        line = doc.split("Effective Date:")[1].split("\n")[0]
        assert bad not in line, bad


# ── Defects 5 and 6: no blank-fill slots ──────────────────────────────────

def test_never_renders_an_amount_slot():
    doc = _doc(initial_deposit=None)
    assert "[Amount]" not in doc
    assert "No initial deposit is recorded" in doc


def test_recorded_zero_is_a_zero_not_an_absence():
    """int 0 was an absence and the string '0' a recorded zero — the same input
    decided by Python type. A genuine zero is a fact."""
    for zero in (0, "0", "0.00", 0.0):
        doc = _doc(initial_deposit=zero)
        assert "$0.00" in doc, zero
        assert "No initial deposit is recorded" not in doc, zero


def test_whitespace_deposit_is_absent_not_a_crash():
    """_parse_asset_amount returned None for '  ' and the caller formatted it."""
    doc = _doc(initial_deposit="  ")
    assert "No initial deposit is recorded" in doc


def test_negative_deposit_is_not_rendered():
    doc = _doc(initial_deposit="-500")
    assert "No initial deposit is recorded" in doc
    assert "$-500" not in doc


# ── Defect 7: no invented purpose ─────────────────────────────────────────

def test_never_invents_a_purpose():
    doc = _doc(purpose="")
    assert "general trust administration" not in doc
    assert "no purpose for the account being recorded" in doc


def test_purpose_sentinel_is_absent_not_rendered():
    doc = _doc(purpose="[Purpose]")
    assert "[Purpose]" not in doc
    assert "no purpose for the account being recorded" in doc


def test_states_the_recorded_purpose():
    assert "paying trust expenses" in _doc()


# ── Defect 8: no claim about an instrument never read ─────────────────────

def test_makes_no_claim_about_the_trust_indenture():
    """Assert the assertion itself, not just the word: a WHEREAS may name the
    instrument without claiming it authorizes anything, and that is fine."""
    doc = _doc().lower()
    assert "authorizes the trustees" not in doc
    assert "the trust indenture authorizes" not in doc
    # RECORD LIMITS legitimately says the record "makes no finding about whether
    # the instrument permits the account". That is a denial, not a claim.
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


# ── Defect 16: signature authority ────────────────────────────────────────

def test_signature_requirement_is_normalised():
    """'ANY_ONE' reported a recorded choice as unrecorded — reporting a fact as
    missing is the same class of defect as inventing one."""
    for variant in ("ANY_ONE", "Any One", " any one ", "any-one"):
        doc = gen(dict(BASE, signature_requirement=variant), TRUST)
        assert "Any one authorized Trustee" in doc, variant
        line = doc.split("Signature Authority:")[1].split("\n")[0]
        assert "is not recorded" not in line, variant


def test_every_signature_requirement_renders():
    assert "Any one authorized Trustee" in _doc(signature_requirement="any_one")
    assert "Any two authorized Trustees" in _doc(signature_requirement="any_two")


# ── Defects 11, 12, 13, 14: the threshold ─────────────────────────────────

def test_threshold_accepts_the_currency_field_format():
    """The field is declared type 'currency', so the value arriving is
    '$10,000.00'. int() raised ValueError on the field's own output — a 500."""
    for value, expect in [
        ("$10,000.00", "$10,000.00"),
        ("10,000", "$10,000.00"),
        ("10 000", "$10,000.00"),
        (5000, "$5,000.00"),
        ("5000.75", "$5,000.75"),
    ]:
        doc = gen(dict(BASE, signature_requirement="threshold",
                       signature_threshold=value), TRUST)
        assert expect in doc, value


def test_absent_threshold_is_stated_not_defaulted():
    """'or 10000' asserted a $10,000 two-signature rule no trustee recorded."""
    doc = _doc(signature_requirement="threshold", signature_threshold=None)
    assert "$10,000.00" not in doc
    assert "threshold is not recorded" in doc


def test_negative_threshold_is_refused_not_printed():
    for bad in (-5000, "-5000"):
        doc = _doc(signature_requirement="threshold", signature_threshold=bad)
        assert "$-" not in doc, bad
        assert "negative dollar threshold" in doc, bad


def test_fractional_threshold_is_not_truncated():
    """int() truncated 5000.99 to $5,000.00, changing the signing rule."""
    doc = _doc(signature_requirement="threshold", signature_threshold=5000.99)
    assert "$5,000.99" in doc
    assert "$5,000.00" not in doc


def test_unrecorded_signature_authority_is_not_assumed():
    doc = _doc(signature_requirement="")
    assert "Any one authorized Trustee may sign individually" not in doc
    assert "signature authority for this account is not recorded" in doc


# ── Defects 17, 18: the signatory snapshot ────────────────────────────────

def test_record_snapshot_beats_the_trust_trustee_list():
    """A trustee the form removed must not be restored by falling back to the
    trust's live list — that is a re-appointment nobody voted for."""
    doc = gen(dict(BASE, authorized_signers=["Jeff Kohler"],
                   trustees_present=["Jeff Kohler"]), TRUST)
    assert "Jeff Kohler, Trustee" in doc
    assert "Marcia Kohler" not in doc


def test_falls_back_to_the_trust_only_with_no_trustee_fact_at_all():
    doc = gen({k: v for k, v in BASE.items() if k != "authorized_signers"}, TRUST)
    assert "Jeff Kohler, Trustee" in doc
    assert "Marcia Kohler, Trustee" in doc


def test_string_signers_are_not_split_into_characters():
    """Iterating a string produced signatories named 'J', 'e', 'f' — people who
    do not exist, printed as trustees of a bank account."""
    doc = gen(dict(BASE, authorized_signers="Jeff Kohler"), TRUST)
    assert "• Jeff Kohler, Trustee" in doc
    for letter in ("• J, Trustee", "• e, Trustee", "• f, Trustee"):
        assert letter not in doc, letter


def test_comma_string_signers_split_into_names():
    doc = gen(dict(BASE, authorized_signers="Jeff Kohler, Marcia Kohler"), TRUST)
    assert "• Jeff Kohler, Trustee" in doc
    assert "• Marcia Kohler, Trustee" in doc
    assert "[" not in doc.split("designated as authorized")[1].split("Signature")[0]


def test_dict_signers_render_their_name_not_their_repr():
    doc = gen(dict(BASE, authorized_signers=[{"name": "Jeff Kohler"}]), TRUST)
    assert "• Jeff Kohler, Trustee" in doc
    assert "{" not in doc


def test_whitespace_signers_are_dropped_not_rendered_as_names():
    doc = _doc(authorized_signers=["Jeff Kohler", "  ", ""])
    assert "• Jeff Kohler, Trustee" in doc
    assert ", Trustee\n    • , Trustee" not in doc
