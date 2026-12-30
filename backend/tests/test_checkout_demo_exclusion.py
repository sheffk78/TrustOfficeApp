"""P1 Entitlement Truth — demo trusts must never block a purchase.

The bug (verified at origin/main): the checkout gate counted a user's DEMO
trusts as real capacity, so a prospect whose account held ONLY demo sample data
was refused the Trustee plan (limit 1) by their own sample documents.

These tests drive the REAL create-checkout handler through the same mongomock
harness as tests/test_trust_cap_checkout.py (reused, not re-invented) and
define "guard passed" the same way that suite does: Stripe's session-create is
REACHED (the cap guard runs before Stripe).

Matrix:
  demo-only account (2 demo, 0 real) + trustee   -> NOT blocked (the fix)
  demo + 1 real            + trustee (limit 1)  -> NOT blocked (1 == limit fits)
  2 REAL trusts             + trustee (limit 1)  -> BLOCKED, 400, message names
                                                  BOTH numbers (2 and 1)
  demo-only                 + estate            -> NOT blocked
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_trust_cap")
os.environ.setdefault("JWT_SECRET", "test-jwt-cap")
# Same tier-price placeholders test_trust_cap_checkout.py feeds subscriptions.py.
for _stripe_env in (
    "STRIPE_TRUSTEE_MONTHLY_PRICE_ID", "STRIPE_TRUSTEE_ANNUAL_PRICE_ID",
    "STRIPE_ESTATE_MONTHLY_PRICE_ID", "STRIPE_ESTATE_ANNUAL_PRICE_ID",
    "STRIPE_ADVISOR_MONTHLY_PRICE_ID", "STRIPE_ADVISOR_ANNUAL_PRICE_ID",
    "STRIPE_WINGPOINT_MONTHLY_PRICE_ID", "STRIPE_WINGPOINT_ANNUAL_PRICE_ID",
):
    os.environ[_stripe_env] = _stripe_env.lower().replace("stripe_", "price_test_")
import motor.motor_asyncio
import mongomock_motor
motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio

# Reuse the already-proven harness: db handle, client factory, Stripe probe.
import tests.test_trust_cap_checkout as cap


async def _seed(uid, real=0, demo=0):
    """Seed `real` real trusts and `demo` demo trusts exactly as the app stamps them."""
    await cap.db.trusts.delete_many({"user_id": uid})
    for i in range(real):
        await cap.db.trusts.insert_one({
            "trust_id": f"t_real_{uid}_{i}", "user_id": uid, "name": f"R{i}",
            "trust_type": "family", "jurisdiction": "UT", "created_at": cap._now(),
            "status": "active"})
    for i in range(demo):
        await cap.db.trusts.insert_one({
            "trust_id": f"t_demo_{uid}_{i}", "user_id": uid, "name": f"Demo {i}",
            "trust_type": "family", "jurisdiction": "UT", "created_at": cap._now(),
            "status": "active", "is_demo": True})


@pytest_asyncio.fixture
async def seeded():
    for coll in ("users", "trusts", "subscriptions"):
        await cap.db[coll].delete_many({})
    await cap.db.users.insert_one({
        "user_id": "u_demo", "email": "demo@t.test", "name": "Demo",
        "is_admin": False, "created_at": cap._now(), "wp_ref": "WP-TEST", "source": "wingpoint"})
    return {"user_id": "u_demo", "email": "demo@t.test", "name": "Demo", "wp_ref": "WP-TEST"}


@pytest.fixture
def stripe_probe(monkeypatch):
    """Records whether Stripe session-create was reached (= guard passed)."""
    return _stripe_probe(monkeypatch)


def _stripe_probe(monkeypatch):
    """Minimal probe: records whether Stripe session-create was reached."""
    calls = []

    class _FakeSession:
        @staticmethod
        def create(**kwargs):
            calls.append(("checkout", kwargs))
            return type("S", (), {"url": "https://stripe.test/checkout", "id": "cs_test_1"})

    class _FakeCustomer:
        @staticmethod
        def retrieve(customer_id):
            return {"id": customer_id}

        @staticmethod
        def create(**kwargs):
            calls.append(("customer", kwargs))
            return {"id": "cus_test"}

    monkeypatch.setattr(cap.sub_mod.stripe.checkout, "Session", _FakeSession)
    monkeypatch.setattr(cap.sub_mod.stripe, "Customer", _FakeCustomer)
    return calls


def _checkout(u, plan):
    c = cap._client(u)
    return c.post("/api/subscription/create-checkout", json={
        "plan_type": plan, "billing_period": "monthly",
        "success_url": "https://app.test/return", "cancel_url": "https://app.test/cancel"})


def _detail(res) -> str:
    """Tolerant detail extraction — mirrors test_trust_cap_checkout.py.

    On the PASS path the placeholder Stripe key makes the *post-guard* Stripe
    call error (500 'Payment service unavailable'), which that suite documents
    as env-dependent. A 500 there is fine; what matters is the cap-guard
    message is absent and Stripe was reached.
    """
    try:
        return str(res.json().get("detail", ""))
    except Exception:
        return ""


@pytest.mark.asyncio
async def test_demo_only_account_is_not_blocked_from_buying_trustee(seeded, stripe_probe):
    """THE BUG: 2 demo + 0 real must reach Stripe for Trustee (limit 1)."""
    u = seeded
    await _seed(u["user_id"], real=0, demo=2)
    res = _checkout(u, "trustee")
    detail = ""
    try:
        detail = str(res.json().get("detail", ""))
    except Exception:
        pass
    assert "select a higher tier" not in detail, detail[:200]
    assert stripe_probe, f"Stripe not reached (guard wrongly blocked): {res.status_code} {detail[:160]}"


@pytest.mark.asyncio
async def test_demo_trusts_do_not_push_an_exactly_fitting_account_over(seeded, stripe_probe):
    """1 real (== Trustee limit) + 2 demo: must still pass (1 fits limit 1)."""
    u = seeded
    await _seed(u["user_id"], real=1, demo=2)
    res = _checkout(u, "trustee")
    assert "select a higher tier" not in _detail(res)
    assert stripe_probe, "Stripe not reached"


@pytest.mark.asyncio
async def test_two_real_trusts_are_still_blocked_from_trustee(seeded, stripe_probe):
    """Fraud/abuse check intact: 2 REAL > limit 1 -> 400, message names 2 and 1."""
    u = seeded
    await _seed(u["user_id"], real=2, demo=0)
    res = _checkout(u, "trustee")
    assert res.status_code == 400, res.text[:200]
    detail = res.json()["detail"]
    assert "select a higher tier" in detail
    # message must name BOTH numbers: the user's count (2) and the limit (1)
    assert "2 trusts" in detail, detail
    assert "up to 1" in detail, detail
    assert not stripe_probe, "Stripe reached despite a genuine cap block"


@pytest.mark.asyncio
async def test_demo_only_account_can_buy_estate(seeded, stripe_probe):
    u = seeded
    await _seed(u["user_id"], real=0, demo=2)
    res = _checkout(u, "estate")
    assert "select a higher tier" not in _detail(res)
    assert stripe_probe


@pytest.mark.asyncio
async def test_count_billable_trusts_ignores_demo_documents(seeded):
    """Unit-prove the helper itself against the seeded docs."""
    from dependencies import count_billable_trusts
    u = seeded
    await _seed(u["user_id"], real=3, demo=2)
    assert await count_billable_trusts(u["user_id"]) == 3
