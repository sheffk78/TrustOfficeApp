#!/usr/bin/env python3
"""Backend tests for exact-proration WingPoint annual switch fixes.

Covers all P1/P2 findings from REVIEW.md:
- guard parity
- proration_date match via preview token
- non-member already-on-wp_trustee execution
- preview read-only (no upsert)
- multi-item guard
- idempotency key presence
- monthly label / negative credit (backend data shape)
- inactive/cancelled blocking
- token tamper/expiry/wrong user
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_wp_change")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-wp-change")
os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_placeholder")
for _stripe_env in (
    "STRIPE_TRUSTEE_MONTHLY_PRICE_ID", "STRIPE_TRUSTEE_ANNUAL_PRICE_ID",
    "STRIPE_ESTATE_MONTHLY_PRICE_ID", "STRIPE_ESTATE_ANNUAL_PRICE_ID",
    "STRIPE_ADVISOR_MONTHLY_PRICE_ID", "STRIPE_ADVISOR_ANNUAL_PRICE_ID",
    "STRIPE_WINGPOINT_MONTHLY_PRICE_ID", "STRIPE_WINGPOINT_ANNUAL_PRICE_ID",
    "STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID", "STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID",
):
    # Override conftest placeholder (conftest setsdefault before collection)
    os.environ[_stripe_env] = _stripe_env.lower().replace("stripe_", "price_test_")

import motor.motor_asyncio
import mongomock_motor
motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from datetime import datetime, timezone, timedelta
import pytest
import pytest_asyncio
import jwt as pyjwt
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from dependencies import get_current_user, JWT_SECRET, JWT_ALGORITHM
from routers import subscriptions as sub_mod

db = database.db


def _now():
    return datetime.now(timezone.utc).isoformat()


@pytest_asyncio.fixture
async def seeded():
    for coll in ("users", "trusts", "subscriptions"):
        await db[coll].delete_many({})
    return {}


def _client(user):
    app = FastAPI()
    app.include_router(sub_mod.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: dict(user)
    return TestClient(app, raise_server_exceptions=False)


async def _insert_user(user_id, email, name="User", extra=None):
    doc = {
        "user_id": user_id, "email": email, "name": name,
        "is_admin": False, "created_at": _now(),
    }
    if extra:
        doc.update(extra)
    await db.users.insert_one(doc)


# Registry to let sync fake retrieve know what price_id to return
_test_sub_registry = {}

async def _insert_sub(user_id, plan_type="trustee", billing_period="monthly",
                      status="active", stripe_sub_id="sub_test",
                      stripe_cust_id="cus_test", cancel_at_period_end=None):
    await db.subscriptions.delete_many({"user_id": user_id})
    doc = {
        "subscription_id": f"sub_{user_id}",
        "user_id": user_id,
        "plan_type": plan_type,
        "billing_period": billing_period,
        "status": status,
        "stripe_customer_id": stripe_cust_id,
        "stripe_subscription_id": stripe_sub_id,
        "created_at": _now(),
        "updated_at": _now(),
    }
    if cancel_at_period_end is not None:
        doc["cancel_at_period_end"] = cancel_at_period_end
    await db.subscriptions.insert_one(doc)
    price_id = sub_mod.PRICE_IDS.get((plan_type, billing_period))
    _test_sub_registry[stripe_sub_id] = price_id or "price_test_placeholder"


def _make_preview_token(user_id, plan, period, proration_date, amount, expires_in=60,
                                  stripe_sub_id="sub_test", from_plan=None, from_period=None,
                                  future_iat=False, long_lifetime=False):
    now = datetime.now(timezone.utc)
    iat = now + timedelta(seconds=10) if future_iat else now
    if long_lifetime:
        exp = now + timedelta(seconds=120)
    else:
        exp = now + timedelta(seconds=expires_in)
    payload = {
        "jti": "test-jti",
        "sub": user_id,
        "stripe_subscription_id": stripe_sub_id,
        "from_plan": from_plan if from_plan is not None else plan,
        "from_period": from_period if from_period is not None else ("monthly" if period == "annual" else "annual"),
        "plan": plan,
        "period": period,
        "proration_date": proration_date,
        "amount": amount,
        "exp": exp,
        "iat": iat,
    }
    return pyjwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


# ============================================================
# Preview tests
# ============================================================
class TestChangePlanPreview:
    @pytest.fixture
    def stripe_preview_probe(self, monkeypatch):
        calls = []

        class _FakeInvoice:
            @staticmethod
            def create_preview(**kwargs):
                calls.append(("invoice_preview", kwargs))
                class FakeInvoice:
                    def to_dict(self):
                        return {
                            "amount_due": 4200,
                            "currency": "usd",
                            "period_end": 1767292800,
                            "lines": {
                                "data": [
                                    {"amount": -2400, "proration": True, "description": "Unused time"},
                                    {"amount": 6600, "proration": True, "description": "Remaining time"},
                                    {"amount": 94800, "proration": False, "description": "Annual plan"},
                                ]
                            },
                        }
                return FakeInvoice()

        class _FakeSubscription:
            @staticmethod
            def retrieve(sub_id):
                price_id = _test_sub_registry.get(sub_id, "price_test_placeholder")
                return {
                    "id": sub_id,
                    "items": {"data": [{"id": "si_test", "price": {"id": price_id}}]},
                }

        monkeypatch.setattr(sub_mod.stripe, "Invoice", _FakeInvoice)
        monkeypatch.setattr(sub_mod.stripe, "Subscription", _FakeSubscription)
        return calls

    @pytest.mark.asyncio
    async def test_preview_monthly_to_annual(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev1", "email": "prev1@t.test", "name": "Prev1"}
        await _insert_user("u_prev1", "prev1@t.test")
        await _insert_sub("u_prev1", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "trustee", "billing_period": "annual",
        })
        assert res.status_code == 200, res.text[:200]
        data = res.json()
        assert data["current_plan"] == "trustee"
        assert data["current_billing_period"] == "monthly"
        assert data["target_plan"] == "trustee"
        assert data["target_billing_period"] == "annual"
        assert data["amount_due_now_cents"] == 4200
        assert data["currency"] == "usd"
        assert data["proration_credit_cents"] == 2400
        assert data["next_renewal_price_cents"] == 94800
        assert data["next_renewal_period_start"] == "2026-01-01"
        assert not data["is_downgrade"]
        assert data.get("preview_token") is not None
        # No mutation
        sub_after = await db.subscriptions.find_one({"user_id": "u_prev1"})
        assert sub_after["plan_type"] == "trustee"
        assert sub_after["billing_period"] == "monthly"

    @pytest.mark.asyncio
    async def test_preview_non_member_wingpoint_403(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev2", "email": "prev2@t.test", "name": "Prev2"}
        await _insert_user("u_prev2", "prev2@t.test")
        await _insert_sub("u_prev2", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "wingpoint", "billing_period": "annual",
        })
        assert res.status_code == 403, res.text[:200]
        assert "WingPoint" in res.json()["detail"] or "not available" in res.json()["detail"]
        assert not stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_member_wingpoint_ok(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev3", "email": "prev3@t.test", "name": "Prev3"}
        await _insert_user("u_prev3", "prev3@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_prev3", plan_type="wingpoint", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "wingpoint", "billing_period": "annual",
        })
        assert res.status_code == 200, res.text[:200]
        data = res.json()
        assert data["target_plan"] == "wingpoint"
        assert data["target_billing_period"] == "annual"
        assert data.get("preview_token") is not None
        assert stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_trial_blocked(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev4", "email": "prev4@t.test", "name": "Prev4"}
        await _insert_user("u_prev4", "prev4@t.test")
        await _insert_sub("u_prev4", plan_type="trial", billing_period="monthly", status="trialing")
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "trustee", "billing_period": "annual",
        })
        assert res.status_code == 400, res.text[:200]
        assert "active" in res.json()["detail"].lower()
        assert not stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_cancel_blocked(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev5", "email": "prev5@t.test", "name": "Prev5"}
        await _insert_user("u_prev5", "prev5@t.test")
        await _insert_sub("u_prev5", plan_type="trustee", billing_period="monthly",
                          status="active", cancel_at_period_end=True)
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "estate", "billing_period": "monthly",
        })
        assert res.status_code == 400, res.text[:200]
        assert "cancel" in res.json()["detail"].lower()
        assert not stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_no_stripe_sub_blocked(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev6", "email": "prev6@t.test", "name": "Prev6"}
        await _insert_user("u_prev6", "prev6@t.test")
        await db.subscriptions.delete_many({"user_id": "u_prev6"})
        await db.subscriptions.insert_one({
            "subscription_id": "sub_prev6", "user_id": "u_prev6",
            "plan_type": "none", "status": "expired",
            "stripe_customer_id": None, "stripe_subscription_id": None,
            "created_at": _now(), "updated_at": _now(),
        })
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "trustee", "billing_period": "annual",
        })
        assert res.status_code == 400, res.text[:200]
        assert "No active subscription" in res.json()["detail"]
        assert not stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_wingpoint_trustee_not_already_blocked(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev7", "email": "prev7@t.test", "name": "Prev7"}
        await _insert_user("u_prev7", "prev7@t.test")
        await _insert_sub("u_prev7", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "wingpoint_trustee", "billing_period": "annual",
        })
        assert res.status_code == 403, res.text[:200]
        assert "not available" in res.json()["detail"].lower()
        assert not stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_wingpoint_trustee_already_on_it_ok(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev8", "email": "prev8@t.test", "name": "Prev8"}
        await _insert_user("u_prev8", "prev8@t.test")
        await _insert_sub("u_prev8", plan_type="wingpoint_trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "wingpoint_trustee", "billing_period": "annual",
        })
        assert res.status_code == 200, res.text[:200]
        data = res.json()
        assert data["target_plan"] == "wingpoint_trustee"
        assert stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_annual_to_monthly_shows_credit(self, seeded):
        u = {"user_id": "u_prev9", "email": "prev9@t.test", "name": "Prev9"}
        await _insert_user("u_prev9", "prev9@t.test")
        await _insert_sub("u_prev9", plan_type="trustee", billing_period="annual")
        orig_invoice = sub_mod.stripe.Invoice
        orig_sub = sub_mod.stripe.Subscription

        class FakeDowngradeInvoice:
            def to_dict(self):
                return {
                    "amount_due": -5000,
                    "currency": "usd",
                    "period_end": 1767292800,
                    "lines": {
                        "data": [
                            {"amount": -15000, "proration": True, "description": "Unused annual time"},
                            {"amount": 10000, "proration": True, "description": "Remaining monthly time"},
                            {"amount": 9900, "proration": False, "description": "Monthly plan"},
                        ]
                    },
                }

        class FakeInvoice:
            @staticmethod
            def create_preview(**kwargs):
                return FakeDowngradeInvoice()

        class FakeSubscription:
            @staticmethod
            def retrieve(sub_id):
                return {
                    "id": sub_id,
                    "items": {"data": [{"id": "si_test", "price": {"id": "price_test_placeholder"}}]},
                }

        sub_mod.stripe.Invoice = FakeInvoice
        sub_mod.stripe.Subscription = FakeSubscription
        try:
            c = _client(u)
            res = c.post("/api/subscription/change-plan-preview", json={
                "plan_type": "trustee", "billing_period": "monthly",
            })
            assert res.status_code == 200, res.text[:200]
            data = res.json()
            assert data["is_downgrade"] is True
            assert data["proration_credit_cents"] == 15000
            assert data["amount_due_now_cents"] == -5000
            assert "credit" in data["explanation"].lower()
        finally:
            sub_mod.stripe.Invoice = orig_invoice
            sub_mod.stripe.Subscription = orig_sub

    @pytest.mark.asyncio
    async def test_preview_same_plan_same_period_400(self, seeded, stripe_preview_probe):
        u = {"user_id": "u_prev10", "email": "prev10@t.test", "name": "Prev10"}
        await _insert_user("u_prev10", "prev10@t.test")
        await _insert_sub("u_prev10", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "trustee", "billing_period": "monthly",
        })
        assert res.status_code == 400, res.text[:200]
        assert "already on this plan" in res.json()["detail"].lower()
        assert not stripe_preview_probe

    @pytest.mark.asyncio
    async def test_preview_no_upsert_when_missing_doc(self, seeded, stripe_preview_probe):
        """Preview must NOT create a subscription doc via upsert."""
        u = {"user_id": "u_prev11", "email": "prev11@t.test", "name": "Prev11"}
        await _insert_user("u_prev11", "prev11@t.test")
        # No subscription doc at all
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "trustee", "billing_period": "annual",
        })
        assert res.status_code == 400, res.text[:200]
        assert "No active subscription" in res.json()["detail"]
        # Ensure no doc was created
        doc = await db.subscriptions.find_one({"user_id": "u_prev11"})
        assert doc is None

    @pytest.mark.asyncio
    async def test_preview_multi_item_guard(self, seeded, monkeypatch):
        u = {"user_id": "u_prev12", "email": "prev12@t.test", "name": "Prev12"}
        await _insert_user("u_prev12", "prev12@t.test")
        await _insert_sub("u_prev12", plan_type="trustee", billing_period="monthly")

        class FakeMultiSub:
            @staticmethod
            def retrieve(sub_id):
                return {
                    "id": sub_id,
                    "items": {"data": [
                        {"id": "si_1", "price": {"id": "price_test_placeholder"}},
                        {"id": "si_2", "price": {"id": "price_addon"}},
                    ]},
                }

        monkeypatch.setattr(sub_mod.stripe, "Subscription", FakeMultiSub)
        c = _client(u)
        res = c.post("/api/subscription/change-plan-preview", json={
            "plan_type": "estate", "billing_period": "annual",
        })
        assert res.status_code == 400, res.text[:200]
        assert "multiple items" in res.json()["detail"].lower()


# ============================================================
# Execution tests
# ============================================================
class TestChangePlanExecute:
    @pytest.fixture
    def stripe_exec_probe(self, monkeypatch):
        calls = []

        class _FakeSubscription:
            @staticmethod
            def retrieve(sub_id):
                price_id = _test_sub_registry.get(sub_id, "price_test_placeholder")
                return {
                    "id": sub_id,
                    "items": {"data": [{"id": "si_test", "price": {"id": price_id}}]},
                }

            @staticmethod
            def modify(sub_id, **kwargs):
                calls.append(("modify", kwargs))
                return {"id": sub_id}

        monkeypatch.setattr(sub_mod.stripe, "Subscription", _FakeSubscription)
        return calls

    @pytest.mark.asyncio
    async def test_change_plan_wingpoint_annual_member(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec1", "email": "exec1@t.test", "name": "Exec1"}
        await _insert_user("u_exec1", "exec1@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec1", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec1", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                    stripe_sub_id="sub_test", from_plan="wingpoint", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 200, res.text[:200]
        data = res.json()
        assert data["status"] == "changed"
        assert data["new_plan"] == "wingpoint"
        assert data["billing_period"] == "annual"
        assert stripe_exec_probe
        _, kwargs = stripe_exec_probe[0]
        assert kwargs.get("proration_behavior") == "create_prorations"
        assert kwargs.get("idempotency_key", "").startswith("change_plan_u_exec1_wingpoint_annual_")
        sub_after = await db.subscriptions.find_one({"user_id": "u_exec1"})
        assert sub_after["plan_type"] == "wingpoint"
        assert sub_after["billing_period"] == "annual"

    @pytest.mark.asyncio
    async def test_change_plan_wingpoint_trustee_member_can_upgrade_to_unlimited(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec_wp_upgrade", "email": "wp-upgrade@t.test", "name": "WP Upgrade"}
        await _insert_user("u_exec_wp_upgrade", "wp-upgrade@t.test", extra={"wp_ref": "WP-TEST-UPGRADE"})
        await _insert_sub("u_exec_wp_upgrade", plan_type="wingpoint_trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "monthly",
        })
        assert res.status_code == 200, res.text[:200]
        assert res.json()["new_plan"] == "wingpoint"
        assert stripe_exec_probe
        sub_after = await db.subscriptions.find_one({"user_id": "u_exec_wp_upgrade"})
        assert sub_after["plan_type"] == "wingpoint"
        assert sub_after["billing_period"] == "monthly"

    @pytest.mark.asyncio
    async def test_change_plan_wingpoint_annual_non_member_403(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec2", "email": "exec2@t.test", "name": "Exec2"}
        await _insert_user("u_exec2", "exec2@t.test")
        await _insert_sub("u_exec2", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual",
        })
        assert res.status_code == 403, res.text[:200]
        assert not stripe_exec_probe
        sub_after = await db.subscriptions.find_one({"user_id": "u_exec2"})
        assert sub_after["plan_type"] == "trustee"
        assert sub_after["billing_period"] == "monthly"

    @pytest.mark.asyncio
    async def test_change_plan_non_wingpoint_tiers_untouched(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec3", "email": "exec3@t.test", "name": "Exec3"}
        await _insert_user("u_exec3", "exec3@t.test")
        await _insert_sub("u_exec3", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "estate", "billing_period": "annual",
        })
        assert res.status_code == 200, res.text[:200]
        assert stripe_exec_probe
        sub_after = await db.subscriptions.find_one({"user_id": "u_exec3"})
        assert sub_after["plan_type"] == "estate"
        assert sub_after["billing_period"] == "annual"

    @pytest.mark.asyncio
    async def test_change_plan_guard_parity_past_due(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec4", "email": "exec4@t.test", "name": "Exec4"}
        await _insert_user("u_exec4", "exec4@t.test")
        await _insert_sub("u_exec4", plan_type="trustee", billing_period="monthly", status="past_due")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "estate", "billing_period": "monthly",
        })
        assert res.status_code == 400, res.text[:200]
        assert "active" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_guard_parity_cancel_at_period_end(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec5", "email": "exec5@t.test", "name": "Exec5"}
        await _insert_user("u_exec5", "exec5@t.test")
        await _insert_sub("u_exec5", plan_type="trustee", billing_period="monthly",
                          status="active", cancel_at_period_end=True)
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "estate", "billing_period": "monthly",
        })
        assert res.status_code == 400, res.text[:200]
        assert "cancel" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_non_member_already_on_wingpoint_trustee_ok(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec6", "email": "exec6@t.test", "name": "Exec6"}
        await _insert_user("u_exec6", "exec6@t.test")  # no wp_ref
        await _insert_sub("u_exec6", plan_type="wingpoint_trustee", billing_period="monthly")
        token = _make_preview_token("u_exec6", "wingpoint_trustee", "annual", proration_date=1764000000, amount=4200,
                                    stripe_sub_id="sub_test", from_plan="wingpoint_trustee", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint_trustee", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 200, res.text[:200]
        data = res.json()
        assert data["status"] == "changed"
        assert data["billing_period"] == "annual"
        assert stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_multi_item_guard(self, seeded, monkeypatch):
        u = {"user_id": "u_exec7", "email": "exec7@t.test", "name": "Exec7"}
        await _insert_user("u_exec7", "exec7@t.test")
        await _insert_sub("u_exec7", plan_type="trustee", billing_period="monthly")

        class FakeMultiSub:
            @staticmethod
            def retrieve(sub_id):
                return {
                    "id": sub_id,
                    "items": {"data": [
                        {"id": "si_1", "price": {"id": "price_test_placeholder"}},
                        {"id": "si_2", "price": {"id": "price_addon"}},
                    ]},
                }

            @staticmethod
            def modify(sub_id, **kwargs):
                return {"id": sub_id}

        monkeypatch.setattr(sub_mod.stripe, "Subscription", FakeMultiSub)
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "estate", "billing_period": "annual",
        })
        assert res.status_code == 400, res.text[:200]
        assert "multiple items" in res.json()["detail"].lower()

    @pytest.mark.asyncio
    async def test_change_plan_proration_date_from_token(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec8", "email": "exec8@t.test", "name": "Exec8"}
        await _insert_user("u_exec8", "exec8@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec8", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec8", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                    from_plan="wingpoint", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 200, res.text[:200]
        _, kwargs = stripe_exec_probe[0]
        assert kwargs.get("proration_date") == 1764000000

    @pytest.mark.asyncio
    async def test_change_plan_token_wrong_user(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec9", "email": "exec9@t.test", "name": "Exec9"}
        await _insert_user("u_exec9", "exec9@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec9", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("OTHER_USER", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                    from_plan="wingpoint", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 400, res.text[:200]
        assert "mismatch" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_token_wrong_plan(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec10", "email": "exec10@t.test", "name": "Exec10"}
        await _insert_user("u_exec10", "exec10@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec10", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec10", "wingpoint", "monthly", proration_date=1764000000, amount=0,
                                     from_plan="wingpoint", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 400, res.text[:200]
        assert "mismatch" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_token_expired(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec11", "email": "exec11@t.test", "name": "Exec11"}
        await _insert_user("u_exec11", "exec11@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec11", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec11", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                     expires_in=-1, from_plan="wingpoint", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 400, res.text[:200]
        assert "expired" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_idempotency_key_present(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec12", "email": "exec12@t.test", "name": "Exec12"}
        await _insert_user("u_exec12", "exec12@t.test")
        await _insert_sub("u_exec12", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "estate", "billing_period": "annual",
        })
        assert res.status_code == 200, res.text[:200]
        _, kwargs = stripe_exec_probe[0]
        assert "idempotency_key" in kwargs
        assert kwargs["idempotency_key"].startswith("change_plan_u_exec12_estate_annual_")

    @pytest.mark.asyncio
    async def test_change_plan_copy_says_immediate(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec13", "email": "exec13@t.test", "name": "Exec13"}
        await _insert_user("u_exec13", "exec13@t.test")
        await _insert_sub("u_exec13", plan_type="trustee", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "estate", "billing_period": "annual",
        })
        assert res.status_code == 200, res.text[:200]
        msg = res.json()["message"]
        assert "immediately" in msg.lower()
        assert "charged" in msg.lower() or "credited" in msg.lower()

    @pytest.mark.asyncio
    async def test_change_plan_token_wrong_subscription(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec14", "email": "exec14@t.test", "name": "Exec14"}
        await _insert_user("u_exec14", "exec14@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec14", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec14", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                    stripe_sub_id="OTHER_SUB", from_plan="wingpoint", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 400, res.text[:200]
        assert "subscription" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_token_source_plan_changed(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec15", "email": "exec15@t.test", "name": "Exec15"}
        await _insert_user("u_exec15", "exec15@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec15", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec15", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                    from_plan="trustee", from_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 400, res.text[:200]
        assert "source plan" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_token_future_iat(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec16", "email": "exec16@t.test", "name": "Exec16"}
        await _insert_user("u_exec16", "exec16@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec16", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec16", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                    from_plan="wingpoint", from_period="monthly", future_iat=True)
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 400, res.text[:200]
        assert "future" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_token_long_lifetime(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec17", "email": "exec17@t.test", "name": "Exec17"}
        await _insert_user("u_exec17", "exec17@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec17", plan_type="wingpoint", billing_period="monthly")
        token = _make_preview_token("u_exec17", "wingpoint", "annual", proration_date=1764000000, amount=4200,
                                    from_plan="wingpoint", from_period="monthly", long_lifetime=True)
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual", "preview_token": token,
        })
        assert res.status_code == 400, res.text[:200]
        assert "lifetime" in res.json()["detail"].lower()
        assert not stripe_exec_probe

    @pytest.mark.asyncio
    async def test_change_plan_null_preview_blocked(self, seeded, stripe_exec_probe):
        u = {"user_id": "u_exec18", "email": "exec18@t.test", "name": "Exec18"}
        await _insert_user("u_exec18", "exec18@t.test", extra={"wp_ref": "WP-TEST"})
        await _insert_sub("u_exec18", plan_type="wingpoint", billing_period="monthly")
        c = _client(u)
        res = c.post("/api/subscription/change-plan", json={
            "plan_type": "wingpoint", "billing_period": "annual",
        })
        assert res.status_code == 400, res.text[:200]
        assert "preview token required" in res.json()["detail"].lower()
        assert not stripe_exec_probe


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
