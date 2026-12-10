"""
Test Guided Minutes Phase 1 backend.

Covers: session store, state machine, asset categorization, batch rule,
resume/abandon, draft_link emission, banned-phrase gate, scanner wiring.
Uses mongomock_motor for in-memory MongoDB.
"""
import pytest
import os
import uuid
from datetime import datetime, timezone, timedelta

# Ensure mongomock_motor is imported before motor (conftest pattern)
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27999")
os.environ.setdefault("DB_NAME", "test_guided_minutes")
os.environ.setdefault("JWT_SECRET", "test-secret")

import mongomock_motor
import motor.motor_asyncio as _motor_aio
_motor_aio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

from database import db
from guided_minutes_service import (
    STATE_ASSEMBLING, STATE_LOGISTICS, STATE_ASSET_WALK, STATE_DRAFT_READY,
    STATE_DONE, STATE_ABANDONED,
    create_session, get_active_session, update_session_state, abandon_session,
    categorize_assets, assemble_template_data, save_draft_via_minutes_router,
    build_draft_link_card, enforce_banned_phrase_gate, classify_banned_phrases,
    fetch_scanner_prefill, ensure_guided_minutes_indexes, resume_or_offer,
    VALID_TRANSITIONS,
)
from guided_minutes_chat_integration import (
    dispatch_guided_minutes,
    _is_resume_acceptance,
)


@pytest.fixture(autouse=True)
async def clean_db():
    """Drop all test collections before each test."""
    for coll_name in await db.list_collection_names():
        await db[coll_name].delete_many({})
    yield
    for coll_name in await db.list_collection_names():
        await db[coll_name].delete_many({})


@pytest.fixture
def trust_user():
    return {
        "trust_id": f"trust_{uuid.uuid4().hex[:8]}",
        "user_id": f"user_{uuid.uuid4().hex[:8]}",
    }


# ── State machine transition tests ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_create_session_defaults_to_assembling(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    assert session["state"] == STATE_ASSEMBLING
    assert session["period_type"] == "quarterly"
    assert session["trust_id"] == trust_user["trust_id"]
    assert "session_id" in session
    assert "expires_at" in session


@pytest.mark.asyncio
async def test_valid_transition_assembling_to_logistics(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    updated = await update_session_state(
        session["session_id"], STATE_LOGISTICS,
        collected_patch={"meeting_date": "2026-10-05", "participants": ["Alice"]}
    )
    assert updated["state"] == STATE_LOGISTICS
    assert updated["collected"]["meeting_date"] == "2026-10-05"


@pytest.mark.asyncio
async def test_valid_transition_logistics_to_asset_walk(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    updated = await update_session_state(session["session_id"], STATE_ASSET_WALK)
    assert updated["state"] == STATE_ASSET_WALK


@pytest.mark.asyncio
async def test_valid_transition_asset_walk_to_draft_ready(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    updated = await update_session_state(session["session_id"], STATE_DRAFT_READY)
    assert updated["state"] == STATE_DRAFT_READY


@pytest.mark.asyncio
async def test_valid_transition_draft_ready_to_done(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    await update_session_state(session["session_id"], STATE_DRAFT_READY)
    updated = await update_session_state(session["session_id"], STATE_DONE)
    assert updated["state"] == STATE_DONE


@pytest.mark.asyncio
async def test_invalid_transition_blocked(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    # ASSEMBLING -> DONE is invalid
    with pytest.raises(ValueError):
        await update_session_state(session["session_id"], STATE_DONE)


@pytest.mark.asyncio
async def test_abandon_from_any_state(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    abandoned = await abandon_session(session["session_id"])
    assert abandoned["state"] == STATE_ABANDONED


@pytest.mark.asyncio
async def test_terminal_states_no_transition(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    await update_session_state(session["session_id"], STATE_DRAFT_READY)
    await update_session_state(session["session_id"], STATE_DONE)
    # DONE -> anything should fail
    with pytest.raises(ValueError):
        await update_session_state(session["session_id"], STATE_ASSET_WALK)


# ── TTL / active session tests ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_get_active_session_returns_latest(trust_user):
    s1 = await create_session(trust_user["trust_id"], trust_user["user_id"], "quarterly", {})
    await update_session_state(s1["session_id"], STATE_LOGISTICS)
    s2 = await create_session(trust_user["trust_id"], trust_user["user_id"], "annual", {})
    await update_session_state(s2["session_id"], STATE_LOGISTICS)
    await update_session_state(s2["session_id"], STATE_ASSET_WALK)
    active = await get_active_session(trust_user["trust_id"], trust_user["user_id"])
    # Should return the most recent non-terminal session (s2)
    assert active is not None
    assert active["session_id"] == s2["session_id"]


@pytest.mark.asyncio
async def test_get_active_session_ignores_terminal(trust_user):
    s1 = await create_session(trust_user["trust_id"], trust_user["user_id"], "quarterly", {})
    await update_session_state(s1["session_id"], STATE_LOGISTICS)
    await update_session_state(s1["session_id"], STATE_ASSET_WALK)
    await update_session_state(s1["session_id"], STATE_DRAFT_READY)
    await update_session_state(s1["session_id"], STATE_DONE)
    active = await get_active_session(trust_user["trust_id"], trust_user["user_id"])
    assert active is None


# ── Resume / abandon tests ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_resume_offer_when_active_asset_walk(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    offer = await resume_or_offer(trust_user["trust_id"], trust_user["user_id"], "quarterly")
    assert offer is not None
    assert offer["offer_resume"] is True
    assert offer["state"] == STATE_ASSET_WALK


@pytest.mark.asyncio
async def test_resume_offer_none_when_no_active_session(trust_user):
    offer = await resume_or_offer(trust_user["trust_id"], trust_user["user_id"], "quarterly")
    assert offer is None


@pytest.mark.asyncio
async def test_resume_offer_none_for_terminal_session(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    await update_session_state(session["session_id"], STATE_DRAFT_READY)
    await update_session_state(session["session_id"], STATE_DONE)
    offer = await resume_or_offer(trust_user["trust_id"], trust_user["user_id"], "quarterly")
    assert offer is None


@pytest.mark.asyncio
async def test_is_resume_acceptance(trust_user):
    assert _is_resume_acceptance("yes, resume") is True
    assert _is_resume_acceptance("continue") is True
    assert _is_resume_acceptance("no thanks") is False


# ── Asset categorization / batch rule tests ──────────────────────────────────

@pytest.mark.asyncio
async def test_categorize_assets_empty(trust_user):
    material, stale, routine = await categorize_assets(
        trust_user["trust_id"], trust_user["user_id"], {}
    )
    assert material == []
    assert stale == []
    assert routine == []


@pytest.mark.asyncio
async def test_categorize_assets_material_threshold(trust_user):
    # Insert 3 active assets: one big, two small
    await db.schedule_a_items.insert_many([
        {
            "item_id": "asset_1", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Big House", "approximate_value": 500000,
            "date_conveyed": "2024-01-15", "last_valued_date": "2024-01-15",
        },
        {
            "item_id": "asset_2", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Small Car", "approximate_value": 10000,
            "date_conveyed": "2024-01-15", "last_valued_date": "2024-01-15",
        },
        {
            "item_id": "asset_3", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Tiny Boat", "approximate_value": 5000,
            "date_conveyed": "2024-01-15", "last_valued_date": "2024-01-15",
        },
    ])
    material, stale, routine = await categorize_assets(
        trust_user["trust_id"], trust_user["user_id"], {}
    )
    assert len(material) == 1
    assert material[0]["item_id"] == "asset_1"
    assert len(stale) == 2
    assert len(routine) == 0


@pytest.mark.asyncio
async def test_categorize_assets_stale_detection(trust_user):
    old_date = (datetime.now(timezone.utc) - timedelta(days=400)).strftime("%Y-%m-%d")
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    await db.schedule_a_items.insert_many([
        {
            "item_id": "asset_old", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Old Painting", "approximate_value": 100,
            "date_conveyed": old_date, "last_valued_date": old_date,
        },
        {
            "item_id": "asset_new", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "New Crypto", "approximate_value": 5000,
            "date_conveyed": today_str, "last_valued_date": today_str,
        },
    ])
    material, stale, routine = await categorize_assets(
        trust_user["trust_id"], trust_user["user_id"], {}
    )
    assert len(stale) == 1
    assert stale[0]["item_id"] == "asset_old"
    # asset_new is material (big) and not stale, so routine=0
    assert len(routine) == 0


@pytest.mark.asyncio
async def test_categorize_assets_changed_this_period(trust_user):
    await db.schedule_a_items.insert_one({
        "item_id": "asset_changed", "trust_id": trust_user["trust_id"],
        "user_id": trust_user["user_id"], "status": "active",
        "description": "Changed Asset", "approximate_value": 1000,
        "date_conveyed": "2026-01-01", "last_valued_date": "2026-01-01",
    })
    scanner_prefill = {
        "groups": [
            {
                "items": [
                    {
                        "type": "asset_addition",
                        "source_ref": "asset_changed",
                        "label": "Asset added: Changed Asset",
                    }
                ]
            }
        ]
    }
    material, stale, routine = await categorize_assets(
        trust_user["trust_id"], trust_user["user_id"], scanner_prefill
    )
    assert len(material) == 1
    assert material[0]["item_id"] == "asset_changed"


# ── template_data assembly + value_source provenance tests ───────────────────

@pytest.mark.asyncio
async def test_assemble_template_data_value_source(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    # Patch collected with mixed value sources
    await update_session_state(
        session["session_id"], STATE_LOGISTICS,
        collected_patch={
            "meeting_date": "2026-10-05",
            "participants": ["Alice", "Bob"],
            "decisions": ["Approved Q3 review"],
            "asset_updates": {
                "asset_1": {
                    "description": "Vanguard",
                    "value": 312000,
                    "value_source": "scanner",
                    "value_date": "2026-03-15",
                    "confirmed": True,
                },
                "asset_2": {
                    "description": "Bronco",
                    "value": 58000,
                    "value_source": "user",
                    "value_date": "2026-10-05",
                    "confirmed": True,
                },
            },
        },
    )
    updated = await db.guided_minutes_sessions.find_one({"session_id": session["session_id"]})
    updated.pop("_id", None)
    td = assemble_template_data(updated)
    assert td["meeting_date"] == "2026-10-05"
    assert len(td["asset_walk"]) == 2
    sources = {a["value_source"] for a in td["asset_walk"]}
    assert "app_verified" in sources
    assert "user_stated" in sources


# ── Draft save + draft_link emission tests ─────────────────────────────────

@pytest.mark.asyncio
async def test_save_draft_via_minutes_router(trust_user):
    template_data = {
        "minutes_type": "quarterly",
        "meeting_date": "2026-10-05",
        "participants": ["Alice"],
        "decisions": ["Approved Q3"],
        "asset_walk": [
            {"description": "Vanguard", "value": 312000, "value_source": "app_verified",
             "value_date": "2026-03-15", "user_confirmed": True, "asset_id": "a1"},
        ],
    }
    result = await save_draft_via_minutes_router(
        trust_user["trust_id"], trust_user["user_id"], template_data
    )
    assert "minutes_id" in result
    assert result["status"] == "draft"
    assert result["url"].startswith("/minutes/")
    # Verify persisted
    doc = await db.minutes_records.find_one({"minutes_id": result["minutes_id"]})
    assert doc is not None
    assert doc["template_type"] == "guided_minutes"


@pytest.mark.asyncio
async def test_build_draft_link_card_shape(trust_user):
    card = build_draft_link_card("minutes_abc123", "quarterly")
    assert card["kind"] == "draft_link"
    assert card["minutes_id"] == "minutes_abc123"
    assert card["url"] == "/minutes/minutes_abc123"
    assert "headline" in card
    assert "summary" in card
    # Ensure no draft_body in card
    assert "draft_body" not in card


# ── Banned-phrase gate tests ────────────────────────────────────────────────

def test_classify_banned_phrases_detects_forbidden():
    text = "The trust is in full compliance with IRC section 4947."
    found = classify_banned_phrases(text)
    assert len(found) > 0


def test_classify_banned_phrases_allows_safe():
    text = "The trustees reviewed the trust assets on October 5."
    found = classify_banned_phrases(text)
    assert len(found) == 0


def test_enforce_banned_phrase_gate_returns_clean():
    clean, found = enforce_banned_phrase_gate("Trustees met and reviewed assets.")
    assert clean is True
    assert found == []


def test_enforce_banned_phrase_gate_returns_dirty():
    clean, found = enforce_banned_phrase_gate("IRS approved this distribution.")
    assert clean is False
    assert len(found) > 0


# ── Scanner prefill / manual mode tests ──────────────────────────────────────

@pytest.mark.asyncio
async def test_fetch_scanner_prefill_downgrades_manual_mode(trust_user, monkeypatch):
    # Patch the scanner functions inside guided_minutes_service to avoid FastAPI deps
    import guided_minutes_service as gms
    async def mock_quarterly(*args, **kwargs):
        return {"groups": [], "summary": {}, "quiet_quarter": True}
    async def mock_annual(*args, **kwargs):
        return {"groups": [], "summary": {}, "quiet_year": True}
    monkeypatch.setattr(gms, "fetch_scanner_prefill", gms.fetch_scanner_prefill)
    # Instead, monkeypatch the router-level functions that are imported inside fetch_scanner_prefill
    import importlib, sys
    # Create dummy modules
    class DummyQuarterly:
        pass
    class DummyAnnual:
        pass
    sys.modules["routers"] = type(sys)("routers")
    sys.modules["routers.quarterly_scanner"] = DummyQuarterly()
    sys.modules["routers.annual_scanner"] = DummyAnnual()
    DummyQuarterly.get_quarterly_scan = mock_quarterly
    DummyAnnual.get_annual_scan = mock_annual
    prefill = await fetch_scanner_prefill(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", 2026, 3
    )
    assert prefill["manual_mode"] is True
    assert prefill["total_items"] == 0


# ── Dispatch integration tests ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_dispatch_guided_minutes_creates_session(trust_user, monkeypatch):
    # Mock scanner to avoid importing real router modules under test env
    import guided_minutes_service
    async def mock_prefill(*a, **k):
        return {"period_type": "quarterly", "year": 2026, "quarter": 4, "scan": {}, "manual_mode": False, "total_items": 5}
    monkeypatch.setattr(guided_minutes_service, "fetch_scanner_prefill", mock_prefill)
    result = await dispatch_guided_minutes(
        user_message="Start quarterly review",
        intent="guided_minutes",
        entities={"period_type": "quarterly"},
        user_id=trust_user["user_id"],
        trust_id=trust_user["trust_id"],
        trust_context={"trust": {"trustees": "Alice, Bob", "name": "Test Trust"}},
        conversation_history=[],
    )
    assert "message" in result
    # Should offer resume OR present logistics (fresh start)
    assert result.get("action_card") is not None or "minutes" in result["message"].lower()


@pytest.mark.asyncio
async def test_dispatch_guided_minutes_resume_offer(trust_user):
    # Pre-create active session
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    # Now dispatch with a non-resume message
    result = await dispatch_guided_minutes(
        user_message="I want to do my quarterly review",
        intent="guided_minutes",
        entities={"period_type": "quarterly"},
        user_id=trust_user["user_id"],
        trust_id=trust_user["trust_id"],
        trust_context={"trust": {"trustees": "Alice", "name": "Test Trust"}},
        conversation_history=[],
    )
    assert "message" in result
    # Should present resume offer because active session exists
    assert result.get("action_card") is not None


@pytest.mark.asyncio
async def test_dispatch_abandon_response(trust_user, monkeypatch):
    import guided_minutes_service
    async def mock_prefill(*a, **k):
        return {"period_type": "quarterly", "year": 2026, "quarter": 4, "scan": {}, "manual_mode": False, "total_items": 5}
    monkeypatch.setattr(guided_minutes_service, "fetch_scanner_prefill", mock_prefill)
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    await update_session_state(session["session_id"], STATE_DRAFT_READY)
    result = await dispatch_guided_minutes(
        user_message="discard it",
        intent="guided_minutes",
        entities={},
        user_id=trust_user["user_id"],
        trust_id=trust_user["trust_id"],
        trust_context={"trust": {"trustees": "Alice", "name": "Test Trust"}},
        conversation_history=[],
    )
    assert "No problem" in result["message"]
    # Verify session abandoned
    doc = await db.guided_minutes_sessions.find_one({"session_id": session["session_id"]})
    assert doc["state"] == STATE_ABANDONED
