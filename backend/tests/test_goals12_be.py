"""Goals 12 backend tests: doctrine hints, attention scan, chat wiring.

Hermetic: mongomock-backed, no live server, no LLM, no network.
Follows the same async mongomock shim pattern as test_multitrust_be.py.
"""
import os
import sys
import types

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_goals12_be")
os.environ.setdefault("JWT_SECRET", "test-secret-goals12-be")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ.setdefault("RATE_LIMIT_DISABLED", "1")
os.environ.setdefault("MAILERCLOUD_API_KEY", "")
os.environ.setdefault("DISCORD_WEBHOOK_URL", "")
os.environ.setdefault("POSTMARK_SERVER_TOKEN", "")
os.environ.setdefault("TIDYCAL_API_TOKEN", "")

import pytest
import pytest_asyncio

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import database  # noqa: E402

pytestmark = pytest.mark.asyncio(loop_scope="function")


# --------------------------------------------------------------------------- #
# Async mongomock shim (copied from test_multitrust_be.py)
# --------------------------------------------------------------------------- #
class _AsyncCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._cursor)
        except StopIteration:
            raise StopAsyncIteration

    async def to_list(self, length=None):
        items = list(self._cursor)
        return items if length is None else items[:length]

    def sort(self, *args, **kwargs):
        self._cursor = self._cursor.sort(*args, **kwargs)
        return self

    def skip(self, *args, **kwargs):
        self._cursor = self._cursor.skip(*args, **kwargs)
        return self

    def limit(self, *args, **kwargs):
        self._cursor = self._cursor.limit(*args, **kwargs)
        return self


class _AsyncCollection:
    def __init__(self, coll):
        self._c = coll

    async def find_one(self, *args, **kwargs):
        return self._c.find_one(*args, **kwargs)

    def find(self, *args, **kwargs):
        return _AsyncCursor(self._c.find(*args, **kwargs))

    def aggregate(self, *args, **kwargs):
        return _AsyncCursor(self._c.aggregate(*args, **kwargs))

    async def insert_one(self, doc):
        return self._c.insert_one(doc)

    async def insert_many(self, docs):
        return self._c.insert_many(docs)

    async def update_one(self, *args, **kwargs):
        return self._c.update_one(*args, **kwargs)

    async def update_many(self, *args, **kwargs):
        return self._c.update_many(*args, **kwargs)

    async def delete_one(self, *args, **kwargs):
        return self._c.delete_one(*args, **kwargs)

    async def delete_many(self, *args, **kwargs):
        return self._c.delete_many(*args, **kwargs)

    async def count_documents(self, *args, **kwargs):
        return self._c.count_documents(*args, **kwargs)

    async def find_one_and_update(self, *args, **kwargs):
        return self._c.find_one_and_update(*args, **kwargs)

    async def distinct(self, *args, **kwargs):
        return self._c.distinct(*args, **kwargs)

    def create_index(self, *args, **kwargs):
        return self._c.create_index(*args, **kwargs)


class _AsyncDatabase:
    def __init__(self, db):
        self._db = db
        self._cols = {}

    def __getitem__(self, name):
        return self._col(name)

    def __getattr__(self, name):
        if name.startswith("_"):
            return object.__getattribute__(self, name)
        return self._col(name)

    def _col(self, name):
        if name not in self._cols:
            self._cols[name] = _AsyncCollection(self._db[name])
        return self._cols[name]

    def get_collection(self, name):
        return self._col(name)

    async def list_collection_names(self):
        return self._db.list_collection_names()


class _AsyncMongoClient:
    def __init__(self, client):
        self._c = client

    def __getitem__(self, name):
        return _AsyncDatabase(self._c[name])

    def __getattr__(self, name):
        return getattr(self._c, name)

    def close(self):
        return self._c.close()


@pytest.fixture(scope="module")
def mongo_client():
    import mongomock
    return mongomock.MongoClient()


@pytest.fixture(scope="module")
def monkeypatch_module():
    from _pytest.monkeypatch import MonkeyPatch
    mp = MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture(scope="module")
def patched_db(mongo_client, monkeypatch_module):
    """Patch the `db` handle on every module that imported it by name."""
    import database
    import routers.chat
    import routers.attention
    import chat_service
    import attention
    import action_execution_ledger
    import dependencies
    import approval_handler
    import exec_hardening
    import utils.audit

    fake = _AsyncDatabase(mongo_client["test_goals12_be"])
    for mod in (
        database, routers.chat, routers.attention, chat_service, attention,
        action_execution_ledger, dependencies, approval_handler,
        exec_hardening, utils.audit,
    ):
        monkeypatch_module.setattr(mod, "db", fake, raising=False)
    return fake


@pytest.fixture(autouse=True)
def _seal_discord(monkeypatch):
    """Never let a unit test page a real Discord channel."""
    import discord_service

    async def _capture_alert(*a, **k):
        return {"ok": True, "captured": True}

    async def _capture_deliver(*a, **k):
        raise AssertionError("unit test attempted REAL Discord delivery")

    monkeypatch.setattr(discord_service, "notify_alert", _capture_alert)
    monkeypatch.setattr(discord_service, "send_discord_message", _capture_deliver)


@pytest.fixture(autouse=True)
def _no_ai_budget(monkeypatch):
    import ai_budget
    async def _fake_guard(*a, **k):
        return None
    async def _fake_record(*a, **k):
        return None
    monkeypatch.setattr(ai_budget, "guard_chat_ai_call", _fake_guard)
    monkeypatch.setattr(ai_budget, "record_ai_usage", _fake_record)


@pytest.fixture(autouse=True)
def _fake_classify_intent(monkeypatch):
    import chat_service
    import routers.chat
    async def _classify(user_message, _client=None):
        msg = (user_message or "").lower()
        if any(phrase in msg for phrase in ("what needs attention", "quick scan", "what am i missing", "catch me up")):
            return {"intent": "whats_needs_attention", "entities": {}}
        return {"intent": "general_chat", "entities": {}}
    monkeypatch.setattr(chat_service, "classify_intent", _classify)
    monkeypatch.setattr(routers.chat, "classify_intent", _classify)


@pytest.fixture(autouse=True)
def _no_trust_retrieval(monkeypatch):
    import trust_retrieval
    async def _fake_retrieve(*a, **k):
        return ""
    monkeypatch.setattr(trust_retrieval, "retrieve_for_message", _fake_retrieve)
    monkeypatch.setattr(trust_retrieval, "inject_into_user_content", lambda msg, _block=None, **_: msg)


@pytest_asyncio.fixture
async def user_and_trust(patched_db, mongo_client):
    client_db = mongo_client["test_goals12_be"]
    for coll in ("users", "trusts", "subscriptions", "chat_conversations",
                 "minutes_records", "schedule_a_items", "distribution_records",
                 "attention_dismissals"):
        client_db[coll].drop()

    user_id = "user_g12_1"
    trust_id = "trust_g12_1"
    client_db.users.insert_one({
        "user_id": user_id,
        "email": "g12@test.com",
        "name": "G12 Tester",
        "is_admin": False,
        "created_at": "2026-01-01T00:00:00+00:00",
    })
    client_db.subscriptions.insert_one({
        "user_id": user_id,
        "plan_type": "trustee",
        "status": "active",
        "current_period_end": "2027-01-01T00:00:00+00:00",
        "is_legacy_price": False,
    })
    client_db.trusts.insert_one({
        "trust_id": trust_id,
        "user_id": user_id,
        "name": "G12 Trust",
        "created_at": "2026-01-01T00:00:00+00:00",
    })
    return user_id, trust_id


# --------------------------------------------------------------------------- #
# Doctrine hint tests
# --------------------------------------------------------------------------- #
def test_doctrine_hint_present_on_distribution_action():
    from attention import doctrine_hint_for_action

    hint = doctrine_hint_for_action("distribution_preview")
    assert hint is not None
    assert hint["topic_id"] == "01-hems-standard"
    assert hint["cite"] == "01-hems-standard"
    assert "HEMS" in hint["text"] or "Health, Education" in hint["text"]
    assert "General fiduciary standards — confirm with your counsel or the trust instrument." in hint["text"]


def test_doctrine_hint_present_on_asset_action():
    from attention import doctrine_hint_for_action

    hint = doctrine_hint_for_action("asset_preview")
    assert hint is not None
    assert hint["topic_id"] == "04-schedule-a-assets"
    assert "Schedule A" in hint["text"]
    assert "General fiduciary standards — confirm with your counsel or the trust instrument." in hint["text"]


def test_doctrine_hint_absent_on_unmapped_action():
    from attention import doctrine_hint_for_action

    assert doctrine_hint_for_action("upload_document") is None
    assert doctrine_hint_for_action("general_chat") is None


# --------------------------------------------------------------------------- #
# Attention scan tests
# --------------------------------------------------------------------------- #
async def test_scan_finds_stale_minutes_missing_valuation_and_undocumented_distribution(user_and_trust):
    user_id, trust_id = user_and_trust
    from datetime import datetime, timezone, timedelta

    old = (datetime.now(timezone.utc) - timedelta(days=100)).isoformat()
    await database.db.minutes_records.insert_one({
        "minutes_id": "m1", "trust_id": trust_id, "user_id": user_id,
        "meeting_date": old, "minutes_type": "annual",
    })
    await database.db.schedule_a_items.insert_one({
        "item_id": "a1", "trust_id": trust_id, "user_id": user_id,
        "description": "Lake Cabin", "status": "active",
        # no last_valued_date, no date_conveyed → never recorded
    })
    await database.db.distribution_records.insert_one({
        "distribution_id": "d1", "trust_id": trust_id, "user_id": user_id,
        "beneficiary_name": "River", "amount": 5000, "date": "2026-11-01",
    })

    from attention import scan_needs_attention
    findings = await scan_needs_attention(trust_id, user_id)
    ids = {f["check_id"] for f in findings}
    assert ids == {"minutes-cadence", "asset-valuation", "distribution-documentation"}

    minutes = next(f for f in findings if f["check_id"] == "minutes-cadence")
    assert "not recorded recently" in minutes["title"].lower()
    assert any(
        "no minutes recorded in TrustOffice" in str(e["value"]) or "2026-" in str(e["value"])
        for e in minutes["evidence"]
    )

    assets = next(f for f in findings if f["check_id"] == "asset-valuation")
    assert "pending" in assets["title"].lower()
    assert "never recorded" in assets["detail"]
    assert "no recent valuation record in TrustOffice" in assets["detail"]

    dists = next(f for f in findings if f["check_id"] == "distribution-documentation")
    assert "without linked documents" in dists["title"].lower()
    assert "no linked minutes record in TrustOffice" in dists["detail"]


async def test_scan_empty_for_fresh_minutes_and_valued_assets(user_and_trust):
    user_id, trust_id = user_and_trust
    from datetime import datetime, timezone, timedelta

    now = datetime.now(timezone.utc)
    await database.db.minutes_records.insert_one({
        "minutes_id": "m2", "trust_id": trust_id, "user_id": user_id,
        "meeting_date": (now - timedelta(days=10)).isoformat(), "minutes_type": "quarterly",
    })
    await database.db.schedule_a_items.insert_one({
        "item_id": "a2", "trust_id": trust_id, "user_id": user_id,
        "description": "Brokerage", "status": "active",
        "last_valued_date": (now - timedelta(days=30)).isoformat(),
        "date_conveyed": "2020-01-01",
    })
    await database.db.distribution_records.insert_one({
        "distribution_id": "d2", "trust_id": trust_id, "user_id": user_id,
        "beneficiary_name": "Sky", "amount": 1000, "date": "2026-11-15",
        "minutes_record_id": "m2",
    })

    from attention import scan_needs_attention
    findings = await scan_needs_attention(trust_id, user_id)
    assert findings == []


async def test_dismissal_hides_check(user_and_trust):
    user_id, trust_id = user_and_trust
    from datetime import datetime, timezone, timedelta

    await database.db.minutes_records.insert_one({
        "minutes_id": "m3", "trust_id": trust_id, "user_id": user_id,
        "meeting_date": (datetime.now(timezone.utc) - timedelta(days=100)).isoformat(),
        "minutes_type": "annual",
    })

    from attention import scan_needs_attention
    assert any(f["check_id"] == "minutes-cadence" for f in await scan_needs_attention(trust_id, user_id))

    await database.db.attention_dismissals.insert_one({
        "user_id": user_id, "trust_id": trust_id, "check_id": "minutes-cadence",
        "dismissed_until": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
    })

    findings = await scan_needs_attention(trust_id, user_id)
    assert not any(f["check_id"] == "minutes-cadence" for f in findings)


# --------------------------------------------------------------------------- #
# Router / chat wiring tests
# --------------------------------------------------------------------------- #
async def test_whats_needs_attention_intent_returns_summary_without_action_card(user_and_trust):
    user_id, trust_id = user_and_trust
    from datetime import datetime, timezone, timedelta

    await database.db.minutes_records.insert_one({
        "minutes_id": "m4", "trust_id": trust_id, "user_id": user_id,
        "meeting_date": (datetime.now(timezone.utc) - timedelta(days=100)).isoformat(),
        "minutes_type": "annual",
    })

    from routers.chat import chat, ChatRequest
    user = {"user_id": user_id, "email": "g12@test.com"}
    req = ChatRequest(message="what needs attention", trust_id=trust_id)
    resp = await chat(req, user=user)

    assert resp.message.content.startswith("• Minutes not recorded recently")
    assert "Based on records within TrustOffice only." in resp.message.content
    assert resp.message.action_card is None
    assert resp.has_pending_actions is False


async def test_attention_router_foreign_trust_returns_403(user_and_trust):
    user_id, trust_id = user_and_trust
    foreign_trust_id = "trust_foreign_1"
    await database.db.trusts.insert_one({
        "trust_id": foreign_trust_id,
        "user_id": "other_user",
        "name": "Foreign Trust",
        "created_at": "2026-01-01T00:00:00+00:00",
    })

    from routers.attention import get_attention
    from fastapi import HTTPException
    user = {"user_id": user_id, "email": "g12@test.com"}
    with pytest.raises(HTTPException) as exc:
        await get_attention(trust_id=foreign_trust_id, user=user)
    assert exc.value.status_code == 403


def test_system_prompt_carries_reactive_only_persona(build_system_prompt_fn=None):
    """Jeff rule 2026-12-01: assistant must not push clients — reactive-only persona in prompt."""
    from chat_service import _build_system_prompt
    import inspect
    src = inspect.getsource(_build_system_prompt)
    assert "INTERACTION STYLE (non-negotiable)" in src
    assert "Do NOT volunteer suggestions" in src
    assert "member drives" in src
    # injected into the shared header for both modes:
    assert "{persona_rules}" in src
