"""Duplicate-subscription guard on the AUTHENTICATED checkout path.

Origin: council 37fc1918802c (2026-12-30), defect D5. The only guard lived in
create_guest_checkout_session, so a signed-in member holding an active paid plan
could still mint a Stripe session. The frontend redirect guard (a6b5292) hid the
payment page; it did not prevent the purchase.

Requirement this file pins:
  - an entitled member must NOT be able to create a second paid subscription
  - a member who needs to pay (lapsed, past_due, free, brand new) MUST get through

These tests exercise the real endpoint with a fake Stripe so a failure here is a
billing failure, not a mock artifact.
"""

import os
import sys
import types
from types import SimpleNamespace

import pytest

os.environ.setdefault("JWT_SECRET", "test-jwt-secret-duplicate-checkout")
os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_dummy")
os.environ.setdefault("STRIPE_WEBHOOK_SECRET", "whsec_dummy")

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


# ---------------------------------------------------------------- fake stripe


class _FakeSubs:
    def __init__(self, live=None):
        self._live = live or []

    def list(self, **kwargs):
        self.last_kwargs = kwargs
        return SimpleNamespace(data=list(self._live))


def _install_fake_stripe(monkeypatch, live_subs=None, customer_sessions=True):
    """Replace the stripe module's mutating calls with recordable no-ops."""
    import stripe as real_stripe

    calls = {"checkout_create": 0, "subscription_list": 0}

    class _Session:
        @staticmethod
        def create(**kwargs):
            calls["checkout_create"] += 1
            return SimpleNamespace(id="cs_test_fake", url="https://stripe.test/x")

    def _list(**kwargs):
        calls["subscription_list"] += 1
        return SimpleNamespace(data=list(live_subs or []))

    # `stripe.checkout` is a real submodule object; give it a Session attr and
    # restore it afterwards so we never leak a broken stripe into other tests.
    fake_checkout = SimpleNamespace(Session=_Session)
    monkeypatch.setattr(real_stripe, "checkout", fake_checkout, raising=False)
    monkeypatch.setitem(sys.modules, "stripe.checkout", fake_checkout)
    monkeypatch.setattr(real_stripe, "Subscription", SimpleNamespace(list=_list), raising=False)
    monkeypatch.setattr(
        real_stripe, "Customer",
        SimpleNamespace(
            retrieve=lambda cid, **k: SimpleNamespace(id=cid),
            create=lambda **k: SimpleNamespace(id="cus_test_new"),
        ),
        raising=False,
    )
    monkeypatch.setattr(
        real_stripe, "Coupon", SimpleNamespace(retrieve=lambda c: None), raising=False
    )
    monkeypatch.setattr(
        real_stripe, "PromotionCode", SimpleNamespace(list=lambda **k: SimpleNamespace(data=[])),
        raising=False,
    )
    return calls


# ------------------------------------------------------------------ fixtures


@pytest.fixture
def env(monkeypatch):
    """Wire the router to an in-memory fake db with one user + subscription."""
    import routers.subscriptions as subs_mod

    store = {}

    class _Cursor:
        def __init__(self, docs):
            self._docs = docs

        async def to_list(self, n=None):
            return list(self._docs) if n is None else list(self._docs)[:n]

    class _Collection:
        def __init__(self):
            self.docs = []

        async def find_one(self, flt, proj=None):
            for d in self.docs:
                if all(d.get(k) == v for k, v in flt.items()):
                    out = dict(d)
                    out.pop("_id", None)
                    if proj and any(v == 0 for v in proj.values()):
                        keep = {k for k, v in proj.items() if v == 1}
                        if keep:
                            out = {k: out.get(k) for k in keep}
                    return out
            return None

        def find(self, flt=None, proj=None):
            flt = flt or {}
            hits = [d for d in self.docs if all(d.get(k) == v for k, v in flt.items())]
            return _Cursor(hits)

        async def update_one(self, flt, update, upsert=False):
            for d in self.docs:
                if all(d.get(k) == v for k, v in flt.items()):
                    d.update(update.get("$set", {}))
                    return SimpleNamespace(modified_count=1)
            if upsert:
                new = dict(flt)
                new.update(update.get("$set", {}))
                self.docs.append(new)
            return SimpleNamespace(modified_count=0, upserted_id="x")

        async def insert_one(self, doc):
            self.docs.append(dict(doc))
            return SimpleNamespace(inserted_id="x")

        async def find_one_and_update(self, flt, update, upsert=False, **kwargs):
            for d in self.docs:
                if all(d.get(k) == v for k, v in flt.items()):
                    d.update(update.get("$set", {}))
                    out = dict(d)
                    out.pop("_id", None)
                    return out
            if upsert:
                new = dict(flt)
                new.update(update.get("$setOnInsert", {}))
                new.update(update.get("$set", {}))
                self.docs.append(new)
                out = dict(new)
                out.pop("_id", None)
                return out
            return None

        async def count_documents(self, flt=None):
            flt = flt or {}
            return sum(1 for d in self.docs if all(d.get(k) == v for k, v in flt.items()))

    class _DB:
        def __getattr__(self, name):
            if name not in store:
                store[name] = _Collection()
            return store[name]

    db = _DB()
    monkeypatch.setattr(subs_mod, "db", db, raising=False)

    async def _count(user_id):
        return 0

    monkeypatch.setattr(subs_mod, "count_billable_trusts", _count, raising=False)

    async def _noop_audit(*a, **k):
        return None

    if hasattr(subs_mod, "log_audit_event"):
        monkeypatch.setattr(subs_mod, "log_audit_event", _noop_audit, raising=False)

    return db, store


def _add_user(db, user_id="user_test", email="member@example.com"):
    db.users.docs.append({"user_id": user_id, "email": email})


def _add_sub(db, user_id="user_test", **overrides):
    doc = {
        "user_id": user_id,
        "plan_type": "estate",
        "status": "active",
        "is_active": True,
        "stripe_customer_id": "cus_test",
        "stripe_subscription_id": "sub_test",
    }
    doc.update(overrides)
    db.subscriptions.docs.append(doc)
    return doc


def _request(plan_type="estate"):
    import routers.subscriptions as subs_mod

    return subs_mod.CheckoutRequest(
        plan_type=plan_type,
        billing_period="monthly",
        success_url="https://app.trustoffice.app/settings/billing?success=1",
        cancel_url="https://app.trustoffice.app/settings/billing?canceled=1",
    )


def _run(coro):
    import asyncio

    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


# --------------------------------------------------------------------- tests


def test_entitled_member_cannot_create_second_subscription(monkeypatch, env):
    """THE D5 REGRESSION: active paid plan => 409, no Stripe session minted."""
    import routers.subscriptions as subs_mod

    db, _ = env
    _add_user(db)
    _add_sub(db, plan_type="estate", status="active", is_active=True)
    calls = _install_fake_stripe(monkeypatch, live_subs=[])

    with pytest.raises(subs_mod.HTTPException) as exc:
        _run(subs_mod.create_checkout_session(_request("estate"), {"user_id": "user_test",
                                                                  "email": "member@example.com"}))

    assert exc.value.status_code == 409, "an entitled member must be refused, not charged"
    assert "already has an active subscription" in exc.value.detail
    assert calls["checkout_create"] == 0, "no Stripe checkout session may be created"


def test_entitled_member_refused_even_when_local_row_is_stale(monkeypatch, env):
    """Local row says expired, but Stripe still holds a live subscription."""
    import routers.subscriptions as subs_mod

    db, _ = env
    _add_user(db)
    _add_sub(db, plan_type="estate", status="expired", is_active=False)
    calls = _install_fake_stripe(monkeypatch, live_subs=[SimpleNamespace(id="sub_live")])

    with pytest.raises(subs_mod.HTTPException) as exc:
        _run(subs_mod.create_checkout_session(_request("estate"), {"user_id": "user_test",
                                                                  "email": "member@example.com"}))

    assert exc.value.status_code == 409
    assert calls["checkout_create"] == 0


@pytest.mark.parametrize(
    "sub_overrides,label",
    [
        ({"plan_type": "none", "status": "expired", "is_active": False}, "never bought"),
        ({"plan_type": "estate", "status": "past_due", "is_active": True}, "past_due"),
        ({"plan_type": "estate", "status": "canceled", "is_active": False}, "canceled"),
        ({"plan_type": "forever_free", "status": "active", "is_active": True}, "forever_free"),
        ({"plan_type": "free", "status": "active", "is_active": True}, "free"),
        ({"plan_type": "estate", "status": "active", "is_active": True, "is_trial": True}, "trial"),
    ],
)
def test_members_who_need_to_pay_are_never_blocked(monkeypatch, env, sub_overrides, label):
    """The guard must not become a paywall for members who genuinely owe money."""
    import routers.subscriptions as subs_mod

    db, _ = env
    _add_user(db)
    _add_sub(db, **sub_overrides)
    calls = _install_fake_stripe(monkeypatch, live_subs=[])

    result = _run(subs_mod.create_checkout_session(
        _request("estate"), {"user_id": "user_test", "email": "member@example.com"}
    ))

    assert result is not None, f"{label}: checkout must proceed"
    assert calls["checkout_create"] == 1, f"{label}: a Stripe session must be created"


def test_brand_new_member_with_no_subscription_row_can_buy(monkeypatch, env):
    import routers.subscriptions as subs_mod

    db, _ = env
    _add_user(db)
    calls = _install_fake_stripe(monkeypatch, live_subs=[])

    result = _run(subs_mod.create_checkout_session(
        _request("estate"), {"user_id": "user_test", "email": "member@example.com"}
    ))

    assert result is not None
    assert calls["checkout_create"] == 1


def test_stripe_outage_does_not_block_a_sale(monkeypatch, env):
    """The Stripe lookup is a backstop; if it errors we must still let them pay."""
    import stripe as real_stripe
    import routers.subscriptions as subs_mod

    db, _ = env
    _add_user(db)
    _add_sub(db, plan_type="estate", status="expired", is_active=False)
    calls = _install_fake_stripe(monkeypatch, live_subs=[])

    def _boom(**kwargs):
        raise real_stripe.StripeError("stripe is down")

    monkeypatch.setattr(real_stripe, "Subscription", SimpleNamespace(list=_boom), raising=False)

    result = _run(subs_mod.create_checkout_session(
        _request("estate"), {"user_id": "user_test", "email": "member@example.com"}
    ))

    assert result is not None, "a Stripe outage must not block a legitimate purchase"
    assert calls["checkout_create"] == 1
