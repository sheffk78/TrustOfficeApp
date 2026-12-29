"""Spec conformance for beneficiary_request_denial.

Spec: Kit/life/brands/TrustOffice/specs/beneficiary_request_denial.json

A denial is the record most likely to be read adversarially. Each test names the
defect it prevents, so a future edit that reintroduces one fails here with a
reason instead of shipping a plausible-looking record.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_beneficiary_denial_content as gen,
    generate_template_document as gen_full,
)

BASE = {
    "beneficiary_name": "Sarah Chen",
    "request_type": "distribution",
    "request_amount": 40000,
    "request_date": "2026-02-15",
    "request_as_stated": "I need $40,000 to cover the spring semester at BYU plus rent through May.",
    "trust_provision_applied": "Article 5.2 limits distributions to health, education, maintenance and support. A vehicle purchase is not within those categories.",
    "information_reviewed": "Written request of Feb 15; account statement through Feb 28; trustee correspondence of Feb 20.",
    "opportunity_to_supplement": "yes — the beneficiary was asked and given an opportunity to respond",
    "supplement_note": "Asked for a tuition invoice on Feb 20; none provided.",
    "denial_reasons": ["A vehicle purchase is outside the HEMS categories in Article 5.2."],
    "alternative_offered": "A $15,000 distribution toward tuition only, on receipt of an invoice.",
    "decision_date": "2026-02-28",
    "decision_method": "unanimous_written_consent",
    "notice_status": "notice given — date recorded in the record",
    "trustees_present": ["Alan Chen", "Maria Chen"],
}


def _doc(**over):
    d = dict(BASE)
    d.update(over)
    return gen(d)


# ── Defect 1 (the worst one): invented grounds for denial ───────────────────

def test_never_invents_a_reason_when_none_are_given():
    """The prior generator substituted three specific reasons when the trustee
    typed none. A fabricated ground is a false statement about why a
    beneficiary was refused money."""
    doc = _doc(denial_reasons=[])
    assert "does not meet the distribution standards" not in doc
    assert "resources and obligations do not permit" not in doc
    assert "not consistent with the Trustees' fiduciary duties" not in doc


def test_states_the_gap_and_refuses_to_execute_when_no_grounds():
    doc = _doc(denial_reasons=[])
    assert "NO GROUNDS RECORDED" in doc
    assert "do not execute this record" in doc


def test_ignores_whitespace_only_grounds():
    doc = _doc(denial_reasons=["   ", ""])
    assert "NO GROUNDS RECORDED" in doc


def test_states_the_grounds_it_was_given():
    doc = _doc()
    assert "outside the HEMS categories" in doc
    assert "1. A vehicle purchase" in doc


# ── Defect 2: manufactured governance ───────────────────────────────────────

def test_never_hardcodes_a_vote():
    assert "Unanimous approval" not in _doc()
    assert "Vote:" not in _doc()


def test_never_hardcodes_an_effective_date():
    assert "Immediately upon adoption" not in _doc()


def test_states_no_decision_method_when_blank():
    doc = _doc(decision_method="")
    assert "Decision Method" not in doc


def test_states_the_method_it_was_given():
    assert "unanimous written consent" in _doc().lower()


# ── Defect 3: asserted deliberation with nothing behind it ─────────────────

def test_does_not_claim_impartiality():
    doc = _doc()
    assert "acted impartially" not in doc
    assert "not been influenced by improper considerations" not in doc


def test_does_not_claim_finality_or_deny_review_rights():
    doc = _doc()
    assert "is final" not in doc
    assert "does not preclude" not in doc.lower()


def test_states_it_does_not_determine_review_rights():
    doc = _doc()
    assert "does not" in doc and "right of review" in doc


def test_does_not_assert_careful_review_without_substance():
    """'carefully reviewed and considered' was the most attackable line in the
    old record: it claimed deliberation while naming nothing deliberated."""
    doc = _doc()
    assert "carefully reviewed and considered this request in light of" not in doc
    # the substance that replaces it is present instead
    assert "account statement through Feb 28" in doc


# ── The request must be quoted, not paraphrased ─────────────────────────────

def test_quotes_the_beneficiary_in_their_own_words():
    doc = _doc()
    assert "spring semester at BYU" in doc


def test_flags_missing_verbatim_request():
    doc = _doc(request_as_stated="")
    assert "not recorded in their own words" in doc


def test_flags_missing_provision():
    doc = _doc(trust_provision_applied="")
    assert "NO PROVISION RECORDED" in doc


# ── Structural: a resolution, not minutes ───────────────────────────────────

def test_standalone_never_wrapped_in_meeting_shell():
    out = gen_full({"name": "Test Trust"}, "beneficiary_request_denial", dict(BASE))
    assert "OPENING STATEMENT" not in out
    assert "ADJOURNMENT" not in out
    assert "Quorum" not in out
    assert "Location:" not in out
    assert out.startswith("RESOLUTION OF THE TRUSTEES")


# ── Signatures ──────────────────────────────────────────────────────────────

def test_signature_block_names_each_trustee():
    doc = _doc()
    assert "Trustee: Alan Chen" in doc
    assert "Trustee: Maria Chen" in doc


def test_never_renders_an_empty_signature_block():
    doc = _doc(trustees_present=[])
    assert "NO TRUSTEE NAMED" in doc
    assert "do not execute" in doc


# ── Degenerate input ────────────────────────────────────────────────────────

def test_empty_data_fails_naming_the_missing_facts():
    """Execution & Notary Policy (2026-12-29), CLASS 1: an unresolved fact must
    NOT render and generation must FAIL naming it.

    Previously this asserted `gen({})` returned a document reading "NO GROUNDS
    RECORDED" / "NO PROVISION RECORDED". A denial with no beneficiary, no grounds
    and no provision is a document that asserts a decision nobody recorded, so
    it now raises 422 instead. Changed 2026-12-29 with the truth-integrity fixes
    (DEFECT-REGISTER M5: '[Beneficiary Name]' rendered in a signable denial)."""
    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as ei:
        gen({})
    assert ei.value.status_code == 422
    assert "beneficiary" in ei.value.detail.lower()


def test_unknown_request_type_reads_cleanly():
    """Regression: fell through to the label 'a request', producing
    '<name> requested a request'."""
    doc = _doc(request_type="other")
    assert "requested a request" not in doc
    assert "made a request" in doc


# ── Cross-family review findings (glm-5.4:cloud, deleg_b23372c5) ─────────────
# Two required elements the first draft missed. Both are now enforced here.

def test_states_scope_of_denial_when_given():
    """Reviewer: precise scope of denial. A record that does not say whether the
    whole request, the amount, or part of it was denied reads as a refusal of
    everything asked."""
    doc = _doc(scope_of_denial="amount_only")
    assert "SCOPE OF THIS DENIAL" in doc
    assert "the amount requested is denied" in doc.lower()


def test_flags_unrecorded_scope_instead_of_implying_total_denial():
    doc = _doc(scope_of_denial="")
    assert "SCOPE OF THIS DENIAL" in doc
    assert "Scope not recorded" in doc


def test_partial_denial_does_not_read_as_total():
    """The specific failure: a partial denial with an alternative offered must
    not read as a refusal of the whole request."""
    doc = _doc(scope_of_denial="part_with_alternative",
               alternative_offered="$15,000 toward tuition only, on receipt of an invoice.")
    assert "denied in part" in doc
    assert "$15,000 toward tuition only" in doc


def test_each_trustee_attests_they_adopted_the_grounds():
    """Reviewer: per-trustee attestation. One signature on a multi-trustee
    decision does not prove each fiduciary adopted these grounds."""
    doc = _doc()
    assert doc.count("adopted the grounds stated above") == 2
    assert "Trustee: Alan Chen" in doc and "Trustee: Maria Chen" in doc
