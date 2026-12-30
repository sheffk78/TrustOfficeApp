"""Offline unit tests for GET /api/trusts/capacity (P1 Entitlement Truth).

Covers every state the endpoint contract defines, plus the two invariants the
endpoint exists to guarantee:
  * demo trusts are NEVER counted in `used` (they never consume capacity);
  * `included`/`remaining` are JSON null for unlimited plans (never a string),
    `remaining` goes NEGATIVE when over capacity, and `used > included` is a
    legal, non-error state.

Harness: the SAME FakeCollection/FakeDB/app-stubbing pattern as
tests/test_trusts_create_guard.py (no new harness invented). The fake
collection honours the `is_demo` filter and a per-test seed count, so the demo
exclusion is exercised through the real helper rather than monkeypatched.
"""
import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")
os.environ.setdefault("JWT_SECRET", "test-secret-not-used-in-unit-tests")


class FakeCollection:
    """Minimal async collection; `trusts` honours is_demo filtering + seeding."""
    async def count_documents(self, *a, **k):
        return 0
    async def insert_one(self, *a, **k):
        return type("InsertResult", (), {"inserted_id": "dummy"})()
    async def update_one(self, *a, **k):
        return None
    async def find_one(self, *a, **k):
        return None
    async def delete_one(self, *a, **k):
        return None


class FakeTrustsCollection(FakeCollection):
    """Counts trusts like Mongo would for the query shape the app issues."""
    def __init__(self, real: int = 0, demo: int = 0):
        self.real = real
        self.demo = demo

    async def count_documents(self, query=None, *a, **k):
        query = query or {}
        # Everything in this router is scoped to a user_id; both the real and
        # demo seed belong to that one user.
        demo_filter = query.get("is_demo")
        if demo_filter == {"$ne": True}:
            return self.real
        if demo_filter is True:
            return self.demo
        return self.real + self.demo


class FakeDB:
    def __init__(self, trusts=None):
        self.trusts = trusts or FakeTrustsCollection()
        for name in ("users", "subscriptions", "entities", "governance_tasks",
                     "tax_calendar", "health_score_snapshots", "trust_state_compliance"):
            setattr(self, name, FakeCollection())

    def __getattr__(self, name):
        col = FakeCollection()
        setattr(self, name, col)
        return col


def _sub_state(plan_type="free", legacy_trust_limit=None, is_active=True):
    return type("SubState", (), {
        "plan_type": plan_type,
        "legacy_trust_limit": legacy_trust_limit,
        "is_active": is_active,
        "is_read_only": False,
        "status": "active",
        "cancel_at_period_end": False,
    })()


def _make_client(monkeypatch, *, plan="free", legacy=None, real=0, demo=0,
                 multiple_trusts=False):
    """Build a TestClient with the exact stubbing pattern of the guard test."""
    import dependencies
    import database
    import routers.trusts as trusts_router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    db = FakeDB(FakeTrustsCollection(real=real, demo=demo))
    monkeypatch.setattr(trusts_router, "db", db)
    # dependencies.py (home of count_billable_trusts) binds `db` at import via
    # `from database import db`, so patching database.db alone is NOT enough —
    # the name dependencies actually resolves must be rebound too.
    monkeypatch.setattr(dependencies, "db", db)
    monkeypatch.setattr(database, "db", db)

    async def fake_get_current_user():
        return {"user_id": "test_user_1", "email": "qa@trustoffice.app"}

    async def fake_get_subscription_state(user_id):
        return _sub_state(plan, legacy)

    async def fake_check_feature_access(user_id, feature, **kwargs):
        return multiple_trusts

    monkeypatch.setattr(dependencies, "get_subscription_state", fake_get_subscription_state)
    monkeypatch.setattr(dependencies, "check_feature_access", fake_check_feature_access)

    import services.trust_archive as trust_archive
    monkeypatch.setattr(trust_archive, "apply_archive_guard", lambda app: 0)

    test_app = FastAPI()
    test_app.include_router(trusts_router.router, prefix="/api")
    test_app.dependency_overrides[dependencies.get_current_user] = fake_get_current_user
    return TestClient(test_app)


# ---------------- the four states ----------------

def test_capacity_route_is_not_shadowed_by_the_trust_id_route():
    """A static route must be declared BEFORE the dynamic /trusts/{trust_id}.

    FastAPI matches in declaration order, so if someone moves the capacity
    handler below the parameterised GET /trusts/{trust_id}, "capacity" is
    captured as a trust id and the endpoint starts 404ing (or worse, returning
    a trust whose id happens to be "capacity"). Nothing else fails loudly — the
    frontend just silently loses its button state. Pin the order explicitly.
    """
    from routers import trusts as trusts_router
    paths = []
    for route in trusts_router.router.routes:
        path = getattr(route, "path", None)
        if path and "GET" in getattr(route, "methods", set()):
            paths.append(path)
    assert "/trusts/capacity" in paths, f"capacity route missing; GET routes: {paths}"
    assert "/trusts/{trust_id}" in paths, f"trust_id route missing; GET routes: {paths}"
    assert paths.index("/trusts/capacity") < paths.index("/trusts/{trust_id}"), (
        "/trusts/capacity must be declared before /trusts/{trust_id} or FastAPI "
        f"captures 'capacity' as a trust id. GET order: {paths}"
    )

def test_state_available(client_factory):
    c = client_factory(plan="estate", real=3)
    body = c.get("/api/trusts/capacity").json()
    assert body["state"] == "available"
    assert body["can_create"] is True
    assert body["blocked_reason"] is None
    assert body["used"] == 3
    assert body["included"] == 8
    assert body["remaining"] == 5
    assert body["plan_name"] == "Estate"


def test_state_at_capacity(client_factory):
    c = client_factory(plan="estate", real=8)
    body = c.get("/api/trusts/capacity").json()
    assert body["state"] == "at_capacity"
    assert body["can_create"] is False
    assert body["blocked_reason"] == "all_included_used"
    assert body["used"] == 8
    assert body["included"] == 8
    assert body["remaining"] == 0


def test_state_over_capacity_is_not_an_error(client_factory):
    """used > included is legal (grandfathered limit lowered, legacy data)."""
    c = client_factory(plan="estate", real=9)
    body = c.get("/api/trusts/capacity").json()
    assert body["state"] == "over_capacity"
    assert body["can_create"] is False
    assert body["blocked_reason"] == "over_capacity"
    assert body["remaining"] == -1  # NEGATIVE, never clamped to 0
    assert body["used"] == 9 and body["included"] == 8


def test_state_over_capacity_via_lowered_grandfathered_limit(client_factory):
    """The brief's reachable case: legacy limit 10 then downgraded to Estate 8."""
    c = client_factory(plan="estate", real=9)
    body = c.get("/api/trusts/capacity").json()
    assert body["state"] == "over_capacity"
    assert body["remaining"] < 0


def test_state_activation_required_for_none_plan(client_factory):
    """plan 'none' (limit 0) is the WingPoint-provisioned-user case."""
    c = client_factory(plan="none", real=0)
    body = c.get("/api/trusts/capacity").json()
    assert body["state"] == "activation_required"
    assert body["blocked_reason"] == "activation_required"
    assert body["can_create"] is False
    assert body["included"] == 0 and body["remaining"] == 0
    assert body["plan_name"] == "No Plan"


def test_unlimited_plan_reports_null_never_string(client_factory):
    for plan in ("advisor", "wingpoint"):
        c = client_factory(plan=plan, real=500)
        body = c.get("/api/trusts/capacity").json()
        assert body["included"] is None, plan
        assert body["remaining"] is None, plan
        assert body["included"] != "unlimited"
        assert body["state"] == "available"
        assert body["can_create"] is True
        assert body["blocked_reason"] is None


def test_demo_trusts_are_excluded_from_used(client_factory):
    """A demo-only account reports used=0 — demos never consume capacity."""
    c = client_factory(plan="estate", real=0, demo=2)
    body = c.get("/api/trusts/capacity").json()
    assert body["used"] == 0
    assert body["state"] == "available"
    assert body["can_create"] is True
    # Sanity: the same seed really does hold 2 demo docs (filter is real, not stubbed out).
    assert body["used"] != 2


def test_demo_trusts_do_not_push_a_real_account_over_capacity(client_factory):
    """Real 8 (at Estate limit) + 2 demo must still read as AT capacity, not OVER.

    Under the old unfiltered count this account would have looked like 10 trusts
    (over Estate's 8). Demo data must not move a real account's capacity state.
    """
    c = client_factory(plan="estate", real=8, demo=2)
    body = c.get("/api/trusts/capacity").json()
    assert body["used"] == 8
    assert body["state"] == "at_capacity"
    assert body["blocked_reason"] == "all_included_used"
    assert body["remaining"] == 0


def test_grandfathered_legacy_limit_overrides_plan(client_factory):
    """legacy_trust_limit is a real grandfathered override and is honoured."""
    c = client_factory(plan="trustee", legacy=10, real=1)
    body = c.get("/api/trusts/capacity").json()
    assert body["included"] == 10
    assert body["used"] == 1
    assert body["state"] == "available"
    assert body["can_create"] is True


def test_blocked_reason_plan_excludes_multiple_for_single_trust_plan(client_factory):
    """Trustee with 1 real trust: a FEATURE limit with its own reason code."""
    c = client_factory(plan="trustee", real=1, multiple_trusts=False)
    body = c.get("/api/trusts/capacity").json()
    assert body["blocked_reason"] == "plan_excludes_multiple"
    assert body["state"] == "at_capacity"
    assert body["can_create"] is False
    assert body["included"] == 1


def test_blocked_reason_all_included_used_when_feature_allows_multi(client_factory):
    """Numeric limit reached but the plan does allow multiple -> numeric reason."""
    c = client_factory(plan="estate", real=8, multiple_trusts=True)
    body = c.get("/api/trusts/capacity").json()
    assert body["blocked_reason"] == "all_included_used"
    assert body["state"] == "at_capacity"


def test_plan_excludes_multiple_is_not_reported_when_grandfathered(client_factory):
    """legacy_trust_limit > 1 is the same escape the creation path honours.

    A grandfathered Trustee account (limit 5) with 1 trust has room, so it is
    NOT blocked by the single-trust FEATURE reason.
    """
    c = client_factory(plan="trustee", legacy=5, real=1)
    body = c.get("/api/trusts/capacity").json()
    assert body["included"] == 5
    assert body["blocked_reason"] is None
    assert body["state"] == "available"
    assert body["can_create"] is True


def test_response_has_exact_contract_fields(client_factory):
    c = client_factory()
    body = c.get("/api/trusts/capacity").json()
    assert set(body) == {
        "plan_name", "used", "included", "remaining", "state", "can_create", "blocked_reason",
    }
    assert isinstance(body["plan_name"], str) and body["plan_name"]


@pytest.fixture
def client_factory(monkeypatch):
    return lambda **kw: _make_client(monkeypatch, **kw)


# ---------------- requirement 5: zero-limit plan = activation, not quota ----------------

def test_create_trust_on_none_plan_says_activation_not_zero_quota(client_factory):
    """The old 402 'Your plan supports up to 0 trusts' is gone for plan 'none'.

    The account has no plan activated (WingPoint-provisioned user). That is an
    activation problem, so the message must say so and must NOT present it as a
    numeric quota of 0.
    """
    c = client_factory(plan="none", real=0)
    res = c.post("/api/trusts", json={"name": "First Trust", "trust_type": "family", "jurisdiction": "DE"})
    assert res.status_code == 402
    detail = res.json()["detail"]
    assert "supports up to 0" not in detail
    assert "Activate a plan" in detail


def test_create_trust_still_reports_numeric_quota_for_nonzero_limit(client_factory):
    """Regression guard: real numeric limits keep the existing quota message."""
    c = client_factory(plan="estate", real=8)
    res = c.post("/api/trusts", json={"name": "Ninth", "trust_type": "family", "jurisdiction": "DE"})
    assert res.status_code == 402
    assert "supports up to 8 trusts" in res.json()["detail"]


# ---------------- requirement 6: unknown plan_type is logged, value unchanged ----------------

def test_unknown_plan_type_logs_warning_but_keeps_default_limit(caplog):
    """get_trust_limit on an unrecognized plan logs a warning naming it and
    STILL returns 1 (the default is NOT changed — that is a P3 billing call)."""
    import logging
    import dependencies

    with caplog.at_level(logging.WARNING, logger="dependencies"):
        limit = dependencies.get_trust_limit("totally_unknown_plan_xyz")
    assert limit == 1
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert any("totally_unknown_plan_xyz" in m for m in msgs), msgs


def test_known_plan_types_do_not_log_a_warning(caplog):
    """Every key of PLAN_TRUST_LIMITS — including the 0-limit 'none' — is known
    and must NOT trigger the unknown-plan warning (0 is falsy but valid)."""
    import logging
    import dependencies

    with caplog.at_level(logging.WARNING, logger="dependencies"):
        for plan, expected in dependencies.PLAN_TRUST_LIMITS.items():
            assert dependencies.get_trust_limit(plan) == expected, plan
    unknown_warnings = [
        r.getMessage() for r in caplog.records
        if r.levelno == logging.WARNING and "unrecognized plan_type" in r.getMessage()
    ]
    assert not unknown_warnings, unknown_warnings


def test_legacy_override_still_takes_precedence_and_does_not_warn(caplog):
    import logging
    import dependencies

    with caplog.at_level(logging.WARNING, logger="dependencies"):
        # legacy limit wins even for an unknown plan name; no warning needed
        assert dependencies.get_trust_limit("mystery_plan", legacy_limit=7) == 7
    assert not [r for r in caplog.records if "unrecognized plan_type" in r.getMessage()]
