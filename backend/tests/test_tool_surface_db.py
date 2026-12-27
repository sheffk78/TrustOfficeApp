"""Tool handlers against a real (local) Mongo, with real isolation assertions.

The unit tests fake the db. These do not: they insert documents with the same
shape the app writes and check what the handlers actually return. That covers
the failure mode unit tests miss -- a query with the wrong field name returns
zero rows and looks like "the member has no assets" rather than an error.

Isolation is the point. request.trust_id arrives from the client, so it is
attacker-controlled; user_id comes from the authenticated JWT and is the last
line of defence. USER_B therefore holds a trust with the SAME trust_id as
USER_A's, and an asset on it. A query that filters by trust_id alone returns
that asset. Verified by mutation: removing "user_id" from the assets query
makes test_schedule_a_isolates_forged_trust_id fail. Without this fixture shape
the whole isolation suite passed with the guard deleted.
"""

import os
import sys
import uuid

import pytest
import pytest_asyncio

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tool_surface import Scope, list_schedule_a_assets, list_upcoming_deadlines, get_trust_overview

RUN = uuid.uuid4().hex[:8]
USER_A = f"user_a_{RUN}"
USER_B = f"user_b_{RUN}"
TRUST_A1 = f"trust_a1_{RUN}"
TRUST_A2 = f"trust_a2_{RUN}"
# Deliberately the same id USER_A's active trust has: a forged/shared trust_id.
TRUST_COLLIDE = TRUST_A1


def _soon(days: int) -> str:
    """Due date inside the handler's 365-day horizon, so it is actually visible."""
    from datetime import date, timedelta
    return (date.today() + timedelta(days=days)).isoformat()


@pytest_asyncio.fixture(autouse=True)
async def seed():
    from database import db

    await db.trusts.insert_many([
        {"user_id": USER_A, "trust_id": TRUST_A1, "name": "Alpha Family Trust",
         "trust_type": "revocable", "status": "active", "jurisdiction": "Utah"},
        {"user_id": USER_A, "trust_id": TRUST_A2, "name": "Beach House Trust",
         "trust_type": "irrevocable", "status": "active", "jurisdiction": "Utah"},
        # Another member holding the SAME trust_id -- the forgery case.
        {"user_id": USER_B, "trust_id": TRUST_COLLIDE, "name": "Victim Trust",
         "trust_type": "revocable", "status": "active"},
    ])
    await db.schedule_a_items.insert_many([
        {"user_id": USER_A, "trust_id": TRUST_A1, "description": "Primary residence",
         "category": "real_estate", "approximate_value": 850000, "status": "active"},
        {"user_id": USER_A, "trust_id": TRUST_A1, "description": "Brokerage account",
         "category": "financial", "approximate_value": 240000, "status": "active"},
        # Same user, DIFFERENT trust -- must never surface in TRUST_A1's answer.
        {"user_id": USER_A, "trust_id": TRUST_A2, "description": "Beach cottage",
         "category": "real_estate", "approximate_value": 1200000, "status": "active"},
        # Different user, SAME trust_id -- only the user_id filter excludes this.
        {"user_id": USER_B, "trust_id": TRUST_COLLIDE, "description": "TOP SECRET ASSET",
         "category": "financial", "approximate_value": 9999999, "status": "active"},
    ])
    await db.deadlines.insert_many([
        {"user_id": USER_A, "trust_id": TRUST_A1, "title": "File Form 3520",
         "due_date": _soon(30), "status": "pending", "category": "tax"},
        {"user_id": USER_A, "trust_id": TRUST_A1, "title": "Old completed task",
         "due_date": _soon(60), "status": "completed"},
        {"user_id": USER_B, "trust_id": TRUST_COLLIDE, "title": "SECRET DEADLINE",
         "due_date": _soon(10), "status": "pending"},
    ])
    yield


def _scope():
    return Scope(user_id=USER_A, trust_id=TRUST_A1)


async def test_schedule_a_returns_this_trusts_assets():
    r = await list_schedule_a_assets(_scope())
    names = {i["description"] for i in r["items"]}
    assert "Primary residence" in names
    assert "Brokerage account" in names
    assert r["total"] == 2, f"expected 2, got {r['total']}"


async def test_schedule_a_isolates_sibling_trust():
    """An asset on the member's OTHER trust must not appear here."""
    r = await list_schedule_a_assets(_scope())
    assert "Beach cottage" not in {i["description"] for i in r["items"]}


async def test_schedule_a_isolates_forged_trust_id():
    """The load-bearing one: trust_id is client-supplied, user_id must still hold."""
    import json
    r = await list_schedule_a_assets(_scope())
    assert "TOP SECRET ASSET" not in json.dumps(r)


async def test_schedule_a_category_filter():
    r = await list_schedule_a_assets(_scope(), category="financial")
    assert r["total"] == 1
    assert r["items"][0]["description"] == "Brokerage account"


async def test_deadlines_exclude_completed_and_other_users():
    r = await list_upcoming_deadlines(_scope(), days=365)
    titles = [i["title"] for i in r["items"]]
    assert "File Form 3520" in titles
    assert "Old completed task" not in titles
    assert "SECRET DEADLINE" not in titles


async def test_deadlines_bad_days_value_is_tolerated():
    # A model can emit any garbage for `days`; the handler must coerce, not 500.
    r = await list_upcoming_deadlines(_scope(), days="not-a-number")  # type: ignore[arg-type]
    assert r["horizon_days"] == 90


async def test_trust_overview_flags_active_and_lists_siblings():
    r = await get_trust_overview(_scope())
    assert r["trust_count"] == 2
    assert r["active_trust"]["name"] == "Alpha Family Trust"
    assert r["other_trusts"] == ["Beach House Trust"]


async def test_trust_overview_excludes_other_members_trusts():
    import json
    r = await get_trust_overview(_scope())
    assert "Victim Trust" not in json.dumps(r, default=str)


async def test_empty_scope_rejected_before_query():
    with pytest.raises(ValueError):
        Scope(user_id="", trust_id=TRUST_A1)
