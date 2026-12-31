"""Unit tests: forever-free/admin eligibility must win over the placeholder row.

Regression for the 2026-12-30 defect found live while wiring the gate-6 minutes
harness. _ensure_subscription_exists creates a placeholder row with
plan_type="none", status="expired" for any user with no billing record, and
_resolve_effective_plan_type returned raw_plan for anything outside
{trial, forever_free, free}. So a user whose email is forever-free — or an admin
— was handed plan "none" and refused every GET with 403, despite the eligibility
check just above having decided they were entitled.

This is a pure-function test: no server, no database.
"""
import pytest

from dependencies import _resolve_effective_plan_type


class TestForeverFreeEligibilityWinsOverPlaceholderRow:
    def test_placeholder_none_row_does_not_discard_forever_free(self):
        """The exact production shape: no billing record -> plan_type 'none'."""
        sub = {"plan_type": "none", "status": "expired"}
        assert _resolve_effective_plan_type(sub, is_forever_free=True) == "forever_free"

    def test_admin_with_no_subscription_is_not_locked_out(self):
        """An admin is eligibility, not a plan — the row must not override it."""
        sub = {"plan_type": "none", "status": "expired"}
        assert _resolve_effective_plan_type(sub, is_forever_free=True) != "none"

    @pytest.mark.parametrize("plan", ["none", "expired", "canceled", None, ""])
    def test_every_non_billing_plan_yields_forever_free_when_eligible(self, plan):
        sub = {"plan_type": plan, "status": "expired"}
        assert _resolve_effective_plan_type(sub, is_forever_free=True) == "forever_free"

    def test_missing_plan_key_when_eligible(self):
        assert _resolve_effective_plan_type({}, is_forever_free=True) == "forever_free"


class TestNonEligibleUsersUnchanged:
    """The fix must not hand premium access to someone who is not entitled."""

    def test_placeholder_row_stays_non_entitled(self):
        sub = {"plan_type": "none", "status": "expired"}
        assert _resolve_effective_plan_type(sub, is_forever_free=False) == "none"

    def test_active_trial_stays_trial_for_non_eligible(self):
        sub = {"plan_type": "trial"}
        assert _resolve_effective_plan_type(sub, is_forever_free=False) == "free"

    def test_paid_plan_is_preserved(self):
        sub = {"plan_type": "premium"}
        assert _resolve_effective_plan_type(sub, is_forever_free=False) == "premium"

    def test_missing_plan_defaults_to_trial(self):
        assert _resolve_effective_plan_type({}, is_forever_free=False) == "trial"


class TestEligibilityDoesNotDowngradeALivePaidPlan:
    """Defect M4 (Sonnet review, 2026-12-30).

    The first version of this fix returned "forever_free" before ever reading
    plan_type, so an admin or forever-free email holding a paid tier silently
    dropped to the forever-free state and lost paid entitlements and billing
    controls. The pre-fix behaviour kept the paid plan; eligibility is only meant
    to rescue the placeholder row a user cannot actually be billed for.
    """

    @pytest.mark.parametrize("plan", ["trustee", "estate", "advisor", "premium", "wingpoint"])
    def test_paid_tier_survives_eligibility(self, plan):
        sub = {"plan_type": plan, "status": "active"}
        assert _resolve_effective_plan_type(sub, is_forever_free=True) == plan

    def test_paid_tier_survives_primary_admin_eligibility(self):
        """The primary admin is the most likely to also hold a real plan."""
        sub = {"plan_type": "trustee", "status": "active"}
        assert _resolve_effective_plan_type(sub, is_forever_free=True) != "forever_free"
