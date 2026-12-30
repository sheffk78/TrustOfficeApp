"""Multi-trust Trust Assistant backend tests.

Covers:
  1. ACTIVE-TRUST ORIENTATION block in the assistant system prompt.
  2. switch_trust intent is registered SAFE and its approve path returns a
     client_side envelope.
  3. Explicit foreign trust_id returns HTTPException 403; missing trust_id
     still falls back to the user's most recent trust.

Hermetic: mongomock-backed, no live server, no LLM, no network.
"""
import os
import sys
import types

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_multitrust_be")
os.environ.setdefault("JWT_SECRET", "test-secret-multitrust-be")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ.setdefault("RATE_LIMIT_DISABLED", "1")
os.environ.setdefault("MAILERCLOUD_API_KEY", "")
os.environ.setdefault("DISCORD_WEBHOOK_URL", "")
os.environ.setdefault("POSTMARK_SERVER_TOKEN", "")

import pytest
import pytest_asyncio

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

pytestmark = pytest.mark.asyncio(loop_scope="function")


# --------------------------------------------------------------------------- #
# Async mongomock shim (motor-style API over sync mongomock)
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
    import chat_service
    import actions_seed
    import action_execution_ledger
    import dependencies
    import approval_handler
    import exec_hardening
    import utils.audit

    fake = _AsyncDatabase(mongo_client["test_multitrust_be"])
    for mod in (
        database, routers.chat, chat_service, actions_seed,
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
    monkeypatch.setattr(ai_budget, "guard_chat_ai_call", lambda *a, **k: None)
    monkeypatch.setattr(ai_budget, "record_ai_usage", lambda *a, **k: None)


@pytest_asyncio.fixture
async def seeded(patched_db, mongo_client):
    client_db = mongo_client["test_multitrust_be"]
    for coll in ("users", "trusts", "subscriptions", "chat_conversations",
                 "action_executions", "audit_logs"):
        client_db[coll].drop()

    now = "2026-12-01T00:00:00+00:00"
    client_db.users.insert_one({
        "user_id": "user_mt",
        "email": "mt@example.com",
        "name": "Multi Trust Test",
        "is_admin": False,
        "created_at": now,
    })
    client_db.subscriptions.insert_one({
        "user_id": "user_mt",
        "plan_type": "estate",
        "status": "active",
        "current_period_end": "2027-12-01T00:00:00+00:00",
        "is_legacy_price": False,
    })
    # Insert most recent last so created_at sort returns the last one.
    client_db.trusts.insert_one({
        "trust_id": "trust_active",
        "user_id": "user_mt",
        "name": "Alpha Trust",
        "trust_type": "revocable",
        "status": "active",
        "created_at": now,
    })
    client_db.trusts.insert_one({
        "trust_id": "trust_b",
        "user_id": "user_mt",
        "name": "Bravo Trust",
        "trust_type": "irrevocable",
        "status": "active",
        "created_at": now,
    })
    client_db.trusts.insert_one({
        "trust_id": "trust_c",
        "user_id": "user_mt",
        "name": "Charlie Family Trust",
        "trust_type": "testamentary",
        "status": "active",
        "created_at": now,
    })
    client_db.trusts.insert_one({
        "trust_id": "trust_demo",
        "user_id": "user_mt",
        "name": "Demo Trust",
        "trust_type": "revocable",
        "status": "active",
        "is_demo": True,
        "created_at": now,
    })
    return patched_db


@pytest_asyncio.fixture
async def user_principal():
    return {
        "user_id": "user_mt",
        "email": "mt@example.com",
        "name": "Multi Trust Test",
        "is_admin": False,
    }


# --------------------------------------------------------------------------- #
# 1. System prompt ACTIVE-TRUST ORIENTATION
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_build_trust_context_includes_active_and_roster(seeded):
    import chat_service as cs

    ctx = await cs.build_trust_context("user_mt", "trust_active", intent="general_chat")
    assert ctx.get("active_trust") == {
        "trust_id": "trust_active",
        "name": "Alpha Trust",
        "type": "revocable",
    }
    roster = ctx.get("trust_roster", [])
    names = {r["name"] for r in roster}
    assert "Bravo Trust" in names
    assert "Charlie Family Trust" in names
    assert "Alpha Trust" not in names
    assert "Demo Trust" not in names
    assert len(roster) <= 11


@pytest.mark.asyncio
async def test_system_prompt_has_active_trust_orientation(seeded, monkeypatch):
    import chat_service as cs

    ctx = await cs.build_trust_context("user_mt", "trust_active", intent="general_chat")
    prompt = cs._build_system_prompt("general_chat", "hello", ctx, [], stream_mode=False)
    assert "ACTIVE TRUST: 'Alpha Trust' (id: trust_active)" in prompt
    assert "SAME-ACCOUNT TRUST ROSTER:" in prompt
    assert "Bravo Trust (id: trust_b)" in prompt
    assert "Charlie Family Trust (id: trust_c)" in prompt
    assert "Never mix data across trusts in one answer." in prompt


# --------------------------------------------------------------------------- #
# 2. switch_trust intent: SAFE + client-side approve envelope
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_switch_trust_action_is_registered_safe(seeded):
    from action_registry import get_action
    from actions_seed import get_chat_intent_action

    action_def = get_action("switch_trust")
    assert action_def is not None
    assert action_def.get("requires_write") is False
    assert action_def.get("confirmation_required") is False
    assert get_chat_intent_action("switch_trust") == "switch-trust"


@pytest.mark.asyncio
async def test_switch_trust_layer_envelope(seeded):
    from action_layer import call_action

    result = await call_action(
        "switch-trust",
        {"target_trust_id": "trust_b", "target_trust_name": "Bravo Trust"},
        user_id="user_mt",
        trust_id="trust_b",
        surface="chat",
    )
    assert result.get("ok") is True
    inner = result.get("result", {})
    assert inner.get("applied") is False
    assert inner.get("client_side") is True
    assert inner.get("target_trust_id") == "trust_b"


@pytest.mark.asyncio
async def test_switch_trust_chat_approve_envelope(seeded):
    import routers.chat as chat_router

    result = await chat_router._execute_approved_action(
        action_card={
            "type": "switch_trust",
            "data": {"target_trust_id": "trust_b", "target_trust_name": "Bravo Trust"},
        },
        user_id="user_mt",
        trust_id="trust_active",
    )
    assert result.get("success") is True
    assert result.get("applied") is False
    assert result.get("client_side") is True
    assert result.get("target_trust_id") == "trust_b"


# --------------------------------------------------------------------------- #
# 3. _get_active_trust 403 on explicit foreign trust_id, fallback otherwise
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_explicit_foreign_trust_id_raises_403(seeded):
    import routers.chat as chat_router
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        await chat_router._get_active_trust("user_mt", "trust_foreign", raise_on_explicit_missing=True)
    assert exc.value.status_code == 403
    assert exc.value.detail == "Trust not found in your account."


@pytest.mark.asyncio
async def test_missing_trust_id_refuses_on_write_path_when_multiple_trusts(seeded, mongo_client):
    """A chat turn can end in a real write, so an ambiguous pick must refuse.

    user_mt owns four trusts. Before this gate, a request that omitted trust_id
    resolved to the newest-created row and everything downstream — including
    ``_execute_approved_action`` on approval — used it. That is a misfile, not a
    convenience.
    """
    import routers.chat as chat_router
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        await chat_router._get_active_trust(
            "user_mt", None, raise_on_explicit_missing=True, write_path=True
        )
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


@pytest.mark.asyncio
async def test_chat_endpoint_refuses_when_trust_ambiguous(seeded, user_principal):
    """The /chat route (not just the helper) rejects an unselected multi-trust account."""
    import routers.chat as chat_router

    with pytest.raises(Exception) as exc:
        await chat_router.chat(
            chat_router.ChatRequest(message="pay the trustee"),
            user=user_principal,
        )
    assert "400" in str(exc.value) or "trust_id is required" in str(exc.value)


@pytest.mark.asyncio
async def test_missing_trust_id_still_falls_back_for_single_trust_account(seeded, mongo_client):
    """The only case where auto-pick is safe: there is nothing to pick.

    A brand-new member owns exactly one trust and the client may not send
    trust_id at all. Refusing there would break first-run chat for every user,
    so the single-trust fallback is preserved deliberately.
    """
    import routers.chat as chat_router

    client_db = mongo_client["test_multitrust_be"]
    client_db.users.insert_one({
        "user_id": "user_one_trust",
        "email": "one@example.com",
        "name": "Single Trust Test",
        "is_admin": False,
        "created_at": "2026-12-01T00:00:00+00:00",
    })
    client_db.trusts.insert_one({
        "trust_id": "trust_only",
        "user_id": "user_one_trust",
        "name": "Only Trust",
        "trust_type": "revocable",
        "status": "active",
        "created_at": "2026-12-01T00:00:00+00:00",
    })

    trust_id, trust_name = await chat_router._get_active_trust(
        "user_one_trust", None, raise_on_explicit_missing=True, write_path=True
    )
    assert trust_id == "trust_only"
    assert trust_name == "Only Trust"


@pytest.mark.asyncio
async def test_chat_endpoint_foreign_trust_id_403(seeded, user_principal, monkeypatch):
    import routers.chat as chat_router

    # The route's dependency injects the user dict; calling the function directly
    # bypasses FastAPI Depends, so we just pass a user-shaped dict.
    with pytest.raises(Exception) as exc:
        await chat_router.chat(
            chat_router.ChatRequest(message="hello", trust_id="trust_foreign"),
            user=user_principal,
        )
    # HTTPException is raised from _get_active_trust; pytest wraps it.
    assert "403" in str(exc.value) or "Trust not found in your account." in str(exc.value)
