"""TAS gift status access + WP completed-trust reminder anchors.

Hermetic middleware tests: in-memory DB, fixed identity, no production calls.
"""
import asyncio
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

import server
import routers.trust_admin_service as tas_router
from server import SubscriptionMiddleware


# Must be the SAME secret the app actually verifies against. The previous
# fixture used a hardcoded string ("tas-test-only-secret-not-for-production-123")
# that never matched os.environ["JWT_SECRET"]; jwt.decode raised, the middleware
# took its "invalid token -> let the endpoint decide" early return, and EVERY
# path returned 200. The "/api/trusts must be blocked" assertion then could not
# fail, so this test proved nothing while reporting green (found 2026-12-31).
TEST_SECRET = server.JWT_SECRET or "tas-test-only-secret-not-for-production-123"
assert server.JWT_SECRET, "JWT_SECRET must be set before importing this module"

# The middleware verifies with the module-level server.JWT_SECRET captured at
# import, while other test modules in this suite rewrite os.environ["JWT_SECRET"].
# Under the canonical runner's fixed ordering (pytest -p no:randomly) a sibling
# module's rewrite lands between import and this test, so a token signed with
# TEST_SECRET stops verifying — the middleware takes its invalid-token early
# return and both the allowed AND blocked cases report 200. Re-pin the secret on
# the module for the duration of each test, so the test depends on its own state
# and not on which module happened to run first.

class AsyncCursor:
    def __init__(self, docs):
        self.docs = docs

    def __aiter__(self):
        self.iterator = iter(self.docs)
        return self

    async def __anext__(self):
        try:
            return next(self.iterator)
        except StopIteration:
            raise StopAsyncIteration


def test_active_gift_with_inactive_base_plan_can_read_status():
    sub = {"status": "expired", "plan_type": "none", "trust_admin_service": {
        "source": "gifted", "status": "active",
        "anchor_first_trust_at": "2026-11-20T23:03:14.740718+00:00",
    }}
    assert tas_router._tas_status_read_allowed(sub, now=date(2026, 12, 13)) is True


def test_expired_gift_and_cancelled_purchase_cannot_use_status_exemption():
    expired = {"trust_admin_service": {
        "source": "gifted", "status": "active",
        "anchor_first_trust_at": "2026-07-01T00:00:00+00:00",
    }}
    cancelled = {"trust_admin_service": {"source": "purchased", "status": "cancelled"}}
    assert tas_router._tas_status_read_allowed(expired, now=date(2026, 12, 13)) is False
    assert tas_router._tas_status_read_allowed(cancelled, now=date(2026, 12, 13)) is False


@pytest.mark.parametrize("path,expected", [
    ("/api/trust-admin-service/scheduling", "allowed"),
    ("/api/trusts", "blocked"),
])
def test_status_exemption_does_not_open_other_reads(path, expected):
    app = FastAPI()
    app.add_middleware(SubscriptionMiddleware)

    @app.api_route("/{full_path:path}", methods=["GET", "POST"])
    async def downstream():
        return {"result": "allowed"}

    async def run():
        token = jwt.encode({"user_id": "gifted-member", "type": "access"}, TEST_SECRET, algorithm="HS256")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.get(path, headers={"Authorization": "Bearer " + token})

    # The middleware decodes the same signed access token used in production.
    async def inactive_state(_uid):
        return SimpleNamespace(status="expired", is_active=False, trial_days_remaining=None)
    async def gift_allowed(_uid):
        return True
    async def no_payment(_uid):
        return False
    with patch.object(server, "get_subscription_state", inactive_state), \
         patch.object(server, "_user_has_tas_status_access", gift_allowed), \
         patch.object(server, "_user_has_payment_history", no_payment), \
         patch.object(server, "JWT_SECRET", TEST_SECRET):
        response = asyncio.run(run())
    actual = response.json().get("result") if response.status_code == 200 else "blocked"
    assert actual == expected


def test_invites_due_honors_explicit_completion_anchor():
    subscriptions = SimpleNamespace(find=lambda *args, **kwargs: AsyncCursor([
        {"user_id": "gifted-member", "trust_admin_service": {
            "source": "gifted", "status": "active",
            "anchor_first_trust_at": "2026-11-20T23:03:14.740718+00:00",
        }},
    ]))

    async def user_lookup(*args, **kwargs):
        return {"name": "Gifted Member", "email": "member@example.com"}

    db = SimpleNamespace(
        subscriptions=subscriptions,
        users=SimpleNamespace(find_one=user_lookup),
    )
    with patch.object(tas_router, "db", db), \
         patch.object(tas_router, "_first_trust_created_at", side_effect=AssertionError(
             "Explicit anchor must not fall back to the earlier TO record"
         )):
        result = asyncio.run(tas_router.list_invites_due({"is_admin": True}))
    assert result["count"] == 0
    assert result["invites"] == []
