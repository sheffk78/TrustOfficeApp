"""
Tests for the single trust-ownership predicate.

Each ownership test fails if the ``user_id`` filter is dropped from the query —
the precise relaxation that turns an ownership check into a trust-existence
check.

Deliberately SYNCHRONOUS. An earlier version used @pytest.mark.asyncio, and
because this suite sorts before test_trust_cap_checkout / test_capacity_endpoint
it left a closed event loop behind: 18 downstream "Event loop is closed" setup
errors that disappeared the moment this file was removed from the selection.
The predicate is three lines of query building; it does not need a live loop.
``asyncio.run`` drives the real coroutine, so nothing is stubbed or bypassed.
"""

import asyncio

import pytest


class FakeTrustsCollection:
    """Mimics the one query shape get_owned_trust issues."""

    def __init__(self, docs):
        self.docs = docs
        self.last_query = None
        self.last_projection = None

    async def find_one(self, query, projection=None):
        self.last_query = query
        self.last_projection = projection
        for doc in self.docs:
            if all(doc.get(k) == v for k, v in query.items()):
                result = dict(doc)
                if projection and projection.get("_id") == 0:
                    result.pop("_id", None)
                return result
        return None


class FakeDB:
    def __init__(self, docs):
        self.trusts = FakeTrustsCollection(docs)


@pytest.fixture
def db(monkeypatch):
    """Install a fake DB; seed via seed(db, ...).

    trust_ownership is imported HERE, not at module top, on purpose:
    importing it during collection would create ``database.db`` before
    test_trust_cap_checkout replaces AsyncIOMotorClient with mongomock, so that
    suite's shared handle would stay bound to the real motor client and every
    later async fixture died with "Event loop is closed". Importing inside the
    fixture keeps this file from touching module import order at all.

    The patch target is ``database.db``, not ``trust_ownership.db``:
    trust_ownership resolves the handle at call time via the ``database``
    module so that it observes whatever database is currently installed.
    Patching ``trust_ownership.db`` would create an unused attribute and the
    real database would still be queried.
    """
    import database
    import trust_ownership  # noqa: F401  (ensure import order is established)

    fake = FakeDB([])
    monkeypatch.setattr(database, "db", fake)
    return fake


def seed(db, **doc):
    doc.setdefault("trust_id", "t_1")
    doc.setdefault("_id", "mongo-object-id")
    db.trusts.docs.append(dict(doc))
    return doc


def owned(trust_id, user_id):
    """Drive the real coroutine to completion in a private, closed loop."""
    import trust_ownership

    return asyncio.run(trust_ownership.get_owned_trust(trust_id, user_id))


def test_returns_trust_when_owned(db):
    seed(db, trust_id="t_1", user_id="u_1", name="Family Trust")

    got = owned("t_1", "u_1")

    assert got is not None
    assert got["trust_id"] == "t_1"
    assert got["name"] == "Family Trust"


def test_excludes_mongo_id(db):
    seed(db, trust_id="t_1", user_id="u_1")

    got = owned("t_1", "u_1")

    assert got is not None
    assert "_id" not in got


def test_returns_none_for_another_users_trust(db):
    seed(db, trust_id="t_1", user_id="u_owner")

    assert owned("t_1", "u_intruder") is None


def test_returns_none_when_trust_missing(db):
    assert owned("nope", "u_1") is None


def test_trust_without_user_id_is_not_owned_by_anyone(db):
    # An ownerless document must not be claimable by a caller passing a falsy
    # id. Mongo's {"user_id": None} also matches "field absent", so the
    # predicate short-circuits instead of letting None through to the query.
    seed(db, trust_id="t_1", name="Orphan Trust")

    assert owned("t_1", None) is None
    assert owned("t_1", "") is None


def test_empty_arguments_short_circuit_without_querying(db):
    seed(db, trust_id="t_1", user_id="u_1")

    assert owned("", "u_1") is None
    assert owned("t_1", "") is None
    assert owned(None, "u_1") is None
    assert owned(None, None) is None
    assert db.trusts.last_query is None


def test_query_is_keyed_on_both_trust_and_user(db):
    seed(db, trust_id="t_1", user_id="u_1")

    owned("t_1", "u_1")

    assert db.trusts.last_query == {"trust_id": "t_1", "user_id": "u_1"}


def test_does_not_match_on_trust_id_alone(db):
    # The regression this module exists to prevent: a query keyed only on
    # trust_id hands someone else's trust to any caller.
    seed(db, trust_id="t_shared", user_id="u_owner")

    for intruder in ("u_a", "u_b", "u_c"):
        assert owned("t_shared", intruder) is None
