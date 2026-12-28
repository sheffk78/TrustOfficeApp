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
    VALID_TRANSITIONS, build_asset_progress, record_guided_minutes_event,
    ensure_guided_minutes_events_indexes,
)
from guided_minutes_chat_integration import (
    dispatch_guided_minutes,
    _is_resume_acceptance,
    _is_same_as_last_quarter,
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
    monkeypatch.setitem(sys.modules, "routers.quarterly_scanner", DummyQuarterly())
    monkeypatch.setitem(sys.modules, "routers.annual_scanner", DummyAnnual())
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
    # Should present resume offer because a resumable session exists.
    #
    # This assertion used to require action_card is not None. It passed for the
    # wrong reason: the freshly created session was empty (no meeting date, no
    # participants, no decisions), and dispatch fell through to _handle_draft_ready,
    # which then saved a draft containing no participants, no decisions and no
    # date. Any non-None card satisfied it -- including the blank-draft path.
    #
    # Phase 0 validation (2026-12-28) now blocks that blank draft, which is the
    # correct behaviour, so the assertion must say what it actually means: the
    # user is offered a resume, or told what is missing. Both are honest; writing
    # an empty minutes record is not.
    card = result.get("action_card")
    message = (result.get("message") or "").lower()
    assert card is not None or "resume" in message or "need" in message, (
        f"expected a resume offer or a request for missing details, got {result}"
    )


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



# ── Phase 2 tests ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_build_asset_progress_shape():
    p = build_asset_progress(state=STATE_ASSET_WALK, index=3, total=12, label="Asset 3 of 12")
    assert p["state"] == STATE_ASSET_WALK
    assert p["index"] == 3
    assert p["total"] == 12
    assert p["label"] == "Asset 3 of 12"

    # Null index/total for LOGISTICS / DRAFT_READY
    p2 = build_asset_progress(state=STATE_LOGISTICS, label="Meeting logistics")
    assert p2["index"] is None
    assert p2["total"] is None


@pytest.mark.asyncio
async def test_is_same_as_last_quarter_variants():
    assert _is_same_as_last_quarter("Same as last quarter") is True
    assert _is_same_as_last_quarter("same as last quarter") is True
    assert _is_same_as_last_quarter("skip the rest") is True
    assert _is_same_as_last_quarter("SKIP THE REST") is True
    assert _is_same_as_last_quarter("skip the walk") is True
    assert _is_same_as_last_quarter("nope") is False


@pytest.mark.asyncio
async def test_carried_forward_value_source_in_template(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(
        session["session_id"], STATE_LOGISTICS,
        collected_patch={
            "meeting_date": "2026-10-05",
            "participants": ["Alice"],
            "asset_updates": {
                "a1": {
                    "description": "Vanguard",
                    "value": 312000,
                    "value_source": "scanner",
                    "value_date": "2026-03-15",
                    "confirmed": True,
                },
                "a2": {
                    "description": "Bronco",
                    "value": 58000,
                    "value_source": "carried_forward",
                    "value_date": "2026-01-01",
                    "confirmed": True,
                },
            },
        },
    )
    updated = await db.guided_minutes_sessions.find_one({"session_id": session["session_id"]})
    updated.pop("_id", None)
    td = assemble_template_data(updated)
    by_id = {a["asset_id"]: a for a in td["asset_walk"]}
    assert by_id["a1"]["value_source"] == "app_verified"
    assert by_id["a2"]["value_source"] == "carried_forward"


@pytest.mark.asyncio
async def test_analytics_event_doc_shape(trust_user):
    await ensure_guided_minutes_events_indexes()
    await record_guided_minutes_event(
        session_id="gms_test001",
        trust_id=trust_user["trust_id"],
        user_id=trust_user["user_id"],
        event_type="shortcut_used",
        step=STATE_ASSET_WALK,
        asset_index=5,
        asset_total=10,
        value_source="carried_forward",
    )
    docs = await db.guided_minutes_events.find(
        {"session_id": "gms_test001"}
    ).to_list(10)
    assert len(docs) == 1
    doc = docs[0]
    assert doc["event_type"] == "shortcut_used"
    assert doc["trust_id"] == trust_user["trust_id"]
    assert doc["user_id"] == trust_user["user_id"]
    assert doc["asset_index"] == 5
    assert doc["asset_total"] == 10
    assert doc["value_source"] == "carried_forward"
    assert "event_id" in doc
    assert "ts" in doc


@pytest.mark.asyncio
async def test_analytics_best_effort_failure_does_not_raise(trust_user):
    # Intentionally pass bad types to verify swallow
    try:
        await record_guided_minutes_event(
            session_id=None,  # type: ignore
            trust_id=trust_user["trust_id"],
            user_id=trust_user["user_id"],
            event_type="batch_confirmed",
        )
    except Exception:
        pytest.fail("record_guided_minutes_event must swallow errors")


@pytest.mark.asyncio
async def test_dispatch_guided_minutes_asset_progress_on_logistics(trust_user, monkeypatch):
    import guided_minutes_service as gms
    async def mock_prefill(*a, **k):
        return {"period_type": "quarterly", "year": 2026, "quarter": 4, "scan": {}, "manual_mode": False, "total_items": 5}
    monkeypatch.setattr(gms, "fetch_scanner_prefill", mock_prefill)
    result = await dispatch_guided_minutes(
        user_message="Start quarterly review",
        intent="guided_minutes",
        entities={"period_type": "quarterly"},
        user_id=trust_user["user_id"],
        trust_id=trust_user["trust_id"],
        trust_context={"trust": {"trustees": "Alice, Bob", "name": "Test Trust"}},
        conversation_history=[],
    )
    # After resume offer (none exists), fresh start goes to logistics handler
    # The first call to _handle_logistics returns because not confirmed
    # It should include asset_progress
    assert "asset_progress" in result
    assert result["asset_progress"]["state"] == STATE_LOGISTICS
    assert result["asset_progress"]["label"] == "Meeting logistics"
    assert result["asset_progress"]["index"] is None
    assert result["asset_progress"]["total"] is None


@pytest.mark.asyncio
async def test_dispatch_guided_minutes_suggested_replies_during_walk(trust_user, monkeypatch):
    import guided_minutes_service as gms
    async def mock_prefill(*a, **k):
        return {"period_type": "quarterly", "year": 2026, "quarter": 4, "scan": {}, "manual_mode": False, "total_items": 5}
    monkeypatch.setattr(gms, "fetch_scanner_prefill", mock_prefill)
    # Seed schedule_a with one material + one routine
    await db.schedule_a_items.insert_many([
        {
            "item_id": "asset_mat", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Material Asset", "approximate_value": 500000,
            "date_conveyed": "2024-01-15", "last_valued_date": "2024-01-15",
        },
        {
            "item_id": "asset_routine", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Routine Asset", "approximate_value": 1000,
            "date_conveyed": "2025-06-01", "last_valued_date": "2026-11-01",
        },
    ])
    # First call creates session → logistics. Confirm logistics to enter asset_walk.
    result1 = await dispatch_guided_minutes(
        user_message="confirm",
        intent="guided_minutes",
        entities={"confirmed_logistics": True},
        user_id=trust_user["user_id"],
        trust_id=trust_user["trust_id"],
        trust_context={"trust": {"trustees": "Alice", "name": "Test Trust"}},
        conversation_history=[],
    )
    # Now in ASSET_WALK, should suggest same_as_last_quarter because routine remains
    assert result1.get("suggested_replies") is not None
    sr = result1["suggested_replies"]
    assert any(chip.get("id") == "same_as_last_quarter" for chip in sr)


@pytest.mark.asyncio
async def test_dispatch_same_as_last_quarter_shortcut(trust_user, monkeypatch):
    import guided_minutes_service as gms
    async def mock_prefill(*a, **k):
        return {"period_type": "quarterly", "year": 2026, "quarter": 4, "scan": {}, "manual_mode": False, "total_items": 5}
    monkeypatch.setattr(gms, "fetch_scanner_prefill", mock_prefill)
    await db.schedule_a_items.insert_many([
        {
            "item_id": "asset_mat", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Material Asset", "approximate_value": 500000,
            "date_conveyed": "2024-01-15", "last_valued_date": "2024-01-15",
        },
        {
            "item_id": "asset_routine", "trust_id": trust_user["trust_id"],
            "user_id": trust_user["user_id"], "status": "active",
            "description": "Routine Asset", "approximate_value": 1000,
            "date_conveyed": "2025-06-01", "last_valued_date": "2026-11-01",
        },
    ])
    # Step 1: confirm logistics
    r1 = await dispatch_guided_minutes(
        user_message="confirm",
        intent="guided_minutes",
        entities={"confirmed_logistics": True},
        user_id=trust_user["user_id"],
        trust_id=trust_user["trust_id"],
        trust_context={"trust": {"trustees": "Alice", "name": "Test Trust"}},
        conversation_history=[],
    )
    # Step 2: say shortcut variant
    r2 = await dispatch_guided_minutes(
        user_message="skip the rest",
        intent="guided_minutes",
        entities={},
        user_id=trust_user["user_id"],
        trust_id=trust_user["trust_id"],
        trust_context={"trust": {"trustees": "Alice", "name": "Test Trust"}},
        conversation_history=[],
    )
    assert r2["asset_progress"]["index"] == r2["asset_progress"]["total"]
    # Verify session asset_updates now mark carried_forward
    active = await get_active_session(trust_user["trust_id"], trust_user["user_id"])
    updates = active.get("collected", {}).get("asset_updates", {})
    assert updates["asset_routine"]["value_source"] == "carried_forward"


@pytest.mark.asyncio
async def test_analytics_endpoint_owner_scope_data_layer(trust_user):
    # Simulate the data-layer scoping that the endpoint uses.
    # The endpoint checks db.trusts.find_one({trust_id, user_id}).
    # We verify foreign-trust returns nothing (mirrors 403 in endpoint).
    foreign_trust_id = "trust_foreign_123"
    trust = await db.trusts.find_one(
        {"trust_id": foreign_trust_id, "user_id": trust_user["user_id"]},
        {"_id": 0}
    )
    assert trust is None


@pytest.mark.asyncio
async def test_analytics_summary_math_on_seeded_events(trust_user):
    await ensure_guided_minutes_events_indexes()
    sid = f"gms_{os.urandom(4).hex()}"
    # Seed 4 distinct event types
    for et in ("session_started", "logistics_confirmed", "asset_confirmed", "shortcut_used"):
        await record_guided_minutes_event(
            session_id=sid,
            trust_id=trust_user["trust_id"],
            user_id=trust_user["user_id"],
            event_type=et,
            step=STATE_ASSET_WALK,
        )
    # Verify counts via query
    docs = await db.guided_minutes_events.find(
        {"session_id": sid}
    ).to_list(10)
    assert len(docs) == 4
    types = {d["event_type"] for d in docs}
    assert types == {"session_started", "logistics_confirmed", "asset_confirmed", "shortcut_used"}


@pytest.mark.asyncio
async def test_abandoned_session_tracks_from_state(trust_user):
    session = await create_session(
        trust_user["trust_id"], trust_user["user_id"], "quarterly", {}
    )
    await update_session_state(session["session_id"], STATE_LOGISTICS)
    await update_session_state(session["session_id"], STATE_ASSET_WALK)
    abandoned = await abandon_session(session["session_id"])
    assert abandoned["state"] == STATE_ABANDONED
    assert abandoned.get("abandoned_from") == STATE_ASSET_WALK
    # Event should be written
    events = await db.guided_minutes_events.find(
        {"session_id": session["session_id"], "event_type": "abandoned"}
    ).to_list(5)
    assert len(events) == 1


@pytest.mark.asyncio
async def test_analytics_endpoint_summary_math(trust_user):
    """Seed sessions + events and compute summary like the endpoint does."""
    from datetime import datetime, timezone
    # Insert a trust record so owner-scoping works
    await db.trusts.insert_one({
        "trust_id": trust_user["trust_id"],
        "user_id": trust_user["user_id"],
        "name": "Test Trust",
    })
    # Seed 2 sessions (1 abandoned in ASSET_WALK, 1 DONE)
    now = datetime.now(timezone.utc).isoformat()
    await db.guided_minutes_sessions.insert_one({
        "session_id": "s1", "trust_id": trust_user["trust_id"], "user_id": trust_user["user_id"],
        "state": STATE_ABANDONED, "abandoned_from": STATE_ASSET_WALK,
        "created_at": now, "updated_at": now,
        "collected": {"asset_updates": {"a1": {"value_source": "scanner"}}},
    })
    await db.guided_minutes_sessions.insert_one({
        "session_id": "s2", "trust_id": trust_user["trust_id"], "user_id": trust_user["user_id"],
        "state": STATE_DONE,
        "created_at": now, "updated_at": now,
        "collected": {"asset_updates": {
            "a2": {"value_source": "carried_forward"},
            "a3": {"value_source": "user"},
        }},
    })
    # Seed events
    for sid, et in [("s1", "session_started"), ("s1", "abandoned"), ("s2", "session_started"), ("s2", "draft_saved")]:
        await db.guided_minutes_events.insert_one({
            "session_id": sid, "event_type": et,
            "trust_id": trust_user["trust_id"], "user_id": trust_user["user_id"],
            "ts": now,
        })

    # Mirror endpoint logic (data-layer only, no FastAPI)
    sessions = await db.guided_minutes_sessions.find(
        {"trust_id": trust_user["trust_id"], "user_id": trust_user["user_id"]}
    ).to_list(100)
    session_ids = [s["session_id"] for s in sessions]
    total_sessions = len(sessions)
    assert total_sessions == 2

    abandoned = [s for s in sessions if s.get("state") == STATE_ABANDONED]
    assert len(abandoned) == 1
    assert abandoned[0].get("abandoned_from") == STATE_ASSET_WALK

    # Value source mix
    vsm = {"app_verified": 0, "user_stated": 0, "carried_forward": 0}
    for s in sessions:
        for upd in s.get("collected", {}).get("asset_updates", {}).values():
            src = upd.get("value_source", "user")
            if src == "scanner":
                vsm["app_verified"] += 1
            elif src == "carried_forward":
                vsm["carried_forward"] += 1
            else:
                vsm["user_stated"] += 1
    assert vsm == {"app_verified": 1, "user_stated": 1, "carried_forward": 1}

    # Event counts
    pipeline = [
        {"$match": {"session_id": {"$in": session_ids}}},
        {"$group": {"_id": "$event_type", "count": {"$sum": 1}}},
    ]
    agg = await db.guided_minutes_events.aggregate(pipeline).to_list(100)
    event_counts = {row["_id"]: row["count"] for row in agg}
    assert event_counts.get("abandoned") == 1
    assert event_counts.get("draft_saved") == 1
    assert event_counts.get("session_started") == 2

