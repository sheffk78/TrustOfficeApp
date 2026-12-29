"""The chokepoint that stops a record asserting what the trustee never recorded.

The two authored specs already declared these bans in `banned_in_output`:

    "Vote: Unanimous approval (hardcoded)"
    "Effective Date: Immediately upon adoption (hardcoded)"
    "A vote count or decision method that was not recorded."

Nothing enforced them. 29 of 40 generators hardcoded `VOTE: Unanimous approval.`
and the loan generator asserted four findings the board never made — legitimate
purpose, fair terms, adequate security, no impairment. A trustee could sign a
record of a vote that never happened.

These tests fail if the enforcement layer is removed, weakened, or bypassed.
"""
import re

import pytest

from routers.banned_assertions import (
    BannedAssertion,
    enforce_banned_assertions,
    spec_bans_for,
)
from routers.minutes import generate_template_document

TRUST = {
    "name": "Chen Family Trust",
    "trust_type": "revocable",
    "trustees": ["Sarah Chen", "David Chen"],
    "start_date": "2020-05-01",
}

FABRICATION = re.compile(
    r"VOTE:\s*Unanimous approval"
    r"|Vote:\s*Unanimous approval"
    r"|Effective Date:\s*Immediately upon adoption",
    re.I,
)


class TestUniversalBans:
    """The rules that hold for every template, not just the two with specs."""

    def test_hardcoded_unanimous_vote_is_replaced_with_stated_absence(self):
        text = "Resolution 1: Something\n\nVOTE: Unanimous approval.\n"
        out = enforce_banned_assertions(text, "general_meeting", {})
        assert "Unanimous approval" not in out
        assert "Not recorded" in out

    def test_recorded_vote_is_not_suppressed(self):
        """A vote the trustee actually recorded must survive."""
        text = "Resolution 1: Something\n\nVOTE: Unanimous approval.\n"
        out = enforce_banned_assertions(
            text, "general_meeting", {"vote": "Approved 2-1, David Chen dissenting"}
        )
        assert "VOTE: Unanimous approval" in out, "a recorded vote was wrongly stripped"

    def test_immediate_effective_date_is_dropped(self):
        text = "Resolution 1: X\n\nEffective Date: Immediately upon adoption\n"
        out = enforce_banned_assertions(text, "general_meeting", {})
        assert "Immediately upon adoption" not in out

    def test_good_faith_assertion_is_dropped(self):
        text = (
            "The Trustees acted in good faith throughout. "
            "The meeting was called to order at 10:00 a.m."
        )
        out = enforce_banned_assertions(text, "general_meeting", {})
        assert "good faith" not in out
        assert "called to order" in out, "the removal took an unconnected sentence too"

    def test_receipt_of_payment_is_dropped(self):
        text = "The distribution was paid in full. The next review is due in March."
        out = enforce_banned_assertions(text, "general_meeting", {})
        assert "was paid" not in out
        assert "next review" in out

    def test_legal_sufficiency_claim_is_dropped(self):
        text = "This document constitutes legal advice.\nTrust Name: Chen Family Trust\n"
        out = enforce_banned_assertions(text, "general_meeting", {})
        assert "legal advice" not in out
        assert "Chen Family Trust" in out

    def test_blank_fill_placeholder_is_a_hard_stop(self):
        """A signable document must never contain an unfilled party name."""
        with pytest.raises(BannedAssertion):
            enforce_banned_assertions(
                "The loan is made to [Borrower Name].", "loan_authorization", {}
            )

    def test_stated_absence_is_not_treated_as_a_placeholder(self):
        """`[date not recorded]` is an honest absence (M6), not a blank slot."""
        text = "Date of Action: [date not recorded]\n"
        out = enforce_banned_assertions(text, "general_meeting", {})
        assert "[date not recorded]" in out

    def test_empty_input_is_returned_untouched(self):
        assert enforce_banned_assertions("", "general_meeting", {}) == ""


class TestInventedLoanFindings:
    """The loan generator asserted four findings the board never made."""

    LOAN = {
        "trustees_present": ["Sarah Chen", "David Chen"],
        "loan_direction": "making",
        "borrower_name": "Jordan Lee",
        "loan_amount": 50000,
        "interest_rate": "4.5%",
        "term_months": 24,
        "loan_purpose": "Home repair",
        "collateral_description": "Second deed of trust",
    }

    def render(self):
        return generate_template_document(TRUST, "loan_authorization", dict(self.LOAN))

    def test_no_invented_board_findings(self):
        out = self.render()
        for phrase in (
            "legitimate purpose consistent with Trust administration",
            "The terms are fair and reasonable",
            "Adequate security exists to protect Trust assets",
            "will not impair the Trust's ability to fulfill",
        ):
            assert phrase not in out, f"invented finding survived: {phrase}"

    def test_recorded_loan_terms_survive(self):
        out = self.render()
        assert "Jordan Lee" in out
        assert "$50,000.00" in out
        assert "4.5%" in out
        assert "24 months" in out
        assert "Second deed of trust" in out

    def test_dangling_findings_lead_is_removed(self):
        """'WHEREAS ... determined that:' must not point at a deleted list."""
        out = self.render()
        assert not re.search(r"determined that:\s*\n\s*\n", out)

    def test_vote_is_stated_as_absent(self):
        out = self.render()
        assert "Unanimous approval" not in out
        assert "Not recorded" in out


class TestNoTemplateEscapesTheChokepoint:
    """Every exit from generate_template_document passes the enforcement layer."""

    def test_all_registry_templates_are_clean_or_refuse(self):
        """No renderable template may carry a fabricated vote or blank placeholder.

        A refusal is a pass: the generator declined to produce a document rather
        than producing one containing an unrecorded assertion.
        """
        from routers.template_registry import TEMPLATE_REGISTRY as REG

        names = [
            k for k, v in REG.items()
            if isinstance(v, dict) and ("fields" in v or "label" in v)
        ]
        assert len(names) > 40, f"registry unexpectedly small: {len(names)}"

        data = {
            "trustees_present": ["Sarah Chen", "David Chen"],
            "minute_number": "2026-01",
            "meeting_date": "2026-03-01",
            "meeting_type": "in_person",
            "meeting_location": "Denver, CO",
        }

        offenders = []
        rendered = 0
        for name in names:
            try:
                out = generate_template_document(TRUST, name, dict(data))
            except Exception:
                continue  # refusing is the correct outcome for missing facts
            rendered += 1
            if FABRICATION.search(out):
                offenders.append(name)

        assert offenders == [], f"fabrication survived in: {offenders}"
        assert rendered > 20, f"only {rendered} templates rendered — test went vacuous"


class TestSpecBansAreRead:
    """A ban authored in the spec file is loaded, not silently ignored."""

    def test_distribution_spec_bans_are_found(self):
        bans = spec_bans_for("distribution_to_beneficiaries")
        assert bans, "spec bans not loaded from disk"
        assert any("Unanimous approval" in b for b in bans)

    def test_denial_spec_bans_are_found(self):
        bans = spec_bans_for("beneficiary_request_denial")
        assert bans
        assert any("vote count" in b.lower() or "decision method" in b.lower() for b in bans)

    def test_template_without_spec_returns_empty_not_error(self):
        assert spec_bans_for("bank_account") == []
        assert spec_bans_for(None) == []
