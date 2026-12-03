"""K5 Billing contract golden-path tests.

Tests POST /api/subscription/create-checkout with a documented plan using a
placeholder Stripe key. With a placeholder key the app-level contract is that
the endpoint either returns a checkout URL (Stripe test mode) or errors
gracefully; in either case nothing is persisted as an active subscription, and
GET /api/subscription/state reflects nothing active.
"""
import pytest

pytestmark = pytest.mark.golden


class TestBillingContract:
    def test_create_checkout_with_placeholder_stripe_does_not_activate_subscription(self, client, register_user, auth_headers):
        """Checkout initiation with a placeholder key must not create an active subscription."""
        user = register_user()
        payload = {
            "plan_type": "trustee",
            "billing_period": "monthly",
            "success_url": "http://localhost:3001/success",
            "cancel_url": "http://localhost:3001/cancel",
        }
        resp = client.post("/api/subscription/create-checkout", json=payload, headers=auth_headers(user["token"]))
        # With a placeholder key we expect either a real Stripe test URL or a graceful error.
        assert resp.status_code in (200, 400, 500), f"unexpected checkout status: {resp.status_code}"

        # Regardless of checkout outcome, no active subscription should exist in our DB.
        state_resp = client.get("/api/subscription/state", headers=auth_headers(user["token"]))
        assert state_resp.status_code == 200
        state = state_resp.json()
        assert state["is_active"] is False or state["plan_type"] != "trustee"
        assert state["stripe_subscription_id"] is None

    def test_subscription_state_for_newly_gifted_user_reflects_gift(self, client, register_user, auth_headers):
        """GET /api/subscription/state for a forever_free-gifted user reflects the gifted active state."""
        user = register_user(plan_type="forever_free")
        resp = client.get("/api/subscription/state", headers=auth_headers(user["token"]))
        assert resp.status_code == 200
        state = resp.json()
        assert "plan_type" in state
        assert "status" in state
        assert "is_active" in state
        assert state["plan_type"] == "forever_free"
        assert state["is_active"] is True
        assert state["stripe_subscription_id"] is None

    def test_create_checkout_rejects_invalid_plan(self, client, register_user, auth_headers):
        """Invalid plan type returns 400 before any Stripe call."""
        user = register_user()
        payload = {
            "plan_type": "invalid_plan",
            "billing_period": "monthly",
            "success_url": "http://localhost:3001/success",
            "cancel_url": "http://localhost:3001/cancel",
        }
        resp = client.post("/api/subscription/create-checkout", json=payload, headers=auth_headers(user["token"]))
        assert resp.status_code == 400
        assert "detail" in resp.json()
