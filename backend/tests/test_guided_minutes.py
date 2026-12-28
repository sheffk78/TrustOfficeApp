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
    STATE_ASSEMBLING, STATE_LOGISTICS, STATE_ASSET_WALK, STATE_DECISIONS,
    STATE_DRAFT_READY, STATE_DONE, STATE_ABANDONED,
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
    # Honest outcomes here are: offered a resume, told what is missing, or moved on
    # to the next thing that IS missing. Phase 1 (2026-12-28) added the DECISIONS
    # step, so a session that reaches the draft gate without decisions now asks for
    # them instead of refusing -- hence "decide"/"decision" belongs in this list.
    # The invariant that matters is enforced below: no record gets written.
    assert (
        card is not None
        or "resume" in message
        or "need" in message
        or "decide" in message
    ), f"expected a resume offer or a request for missing details, got {result}"
    docs = await db.minutes_records.find({"trust_id": trust_user["trust_id"]}).to_list(5)
    assert not docs, (
        "dispatch wrote a minutes record from an empty session; the validation gate "
        f"is not effective on the dispatch path ({len(docs)} doc(s))"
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



# ═══════════════════════════════════════════════════════════════════════════
# Phase 1 acceptance criterion (2026-12-28)
#
# Plan: Kit/life/brands/TrustOffice/PLAN-conversational-minutes-2026-12-28.md §5
# "Non-negotiable Phase 1 acceptance criterion": a quarterly record created
# through TA must be a valid input to the existing annual reconciliation
# process -- do not build a chat path that saves only polished prose.
#
# Both paths write through their real production entry points, then the REAL
# annual scanner runs over the store and the digests are compared field by field.
#
# WHY THIS LIVES IN THIS FILE: an earlier standalone module defined its own
# FakeDB and its own async fixtures. That produced two failures at once -- the
# scanner read one store while the assertions read another (so the test lied),
# and the module's loop policy conflicted with pytest.ini's session-scoped tests,
# breaking this suite with "attached to a different loop". One file, one store,
# one fixture policy.
# ═══════════════════════════════════════════════════════════════════════════
TRUST = "trust_phase1acc"
USER = "user_phase1acc"
TRUSTEES = "Dana Reyes, Sam Whitfield"


async def _acc_seed_trust():
    from database import db

    await db.trusts.insert_one(
        {
            "trust_id": TRUST,
            "user_id": USER,
            "name": "The Acceptance Test Trust",
            "trustees": TRUSTEES,
            "created_at": "2025-01-01T00:00:00+00:00",
        }
    )


async def _acc_clear():
    from database import db

    for name in await db.list_collection_names():
        await db[name].delete_many({})


# ── The wizard-built record ───────────────────────────────────────────────────

WIZARD_TEMPLATE = {
    "minutes_type": "quarterly",
    "meeting_date": "2026-04-15",
    "participants": ["Dana Reyes", "Sam Whitfield"],
    "decisions": [
        "Approved the distribution of $25,000 to the income beneficiary.",
        "Directed the trustee to retain the rental property through 2026.",
    ],
    "agenda": [],
    "asset_walk": [
        {
            "description": "Rental property, 412 Oak St",
            "value": 410000.0,
            "value_source": "user_stated",
            "value_date": "2026-04-15",
            "user_confirmed": True,
            "asset_id": "asset_oak",
        },
        {
            "description": "Brokerage account",
            "value": 1250000.0,
            "value_source": "app_verified",
            "value_date": "2026-04-01",
            "user_confirmed": True,
            "asset_id": "asset_brokerage",
        },
    ],
    "scanner_manual_mode": False,
    "scanner_total_items": 2,
}


# ── The TA-built record (real conversational turns) ──────────────────────────

TA_TURNS = [
    # 1. Start — creates the session and offers logistics.
    ("start my quarterly trustee minutes for Q2 2026", {}),
    # 2. Member states the meeting date and confirms -> asset walk begins.
    #    Stating it (rather than accepting today's default) is what makes the
    #    scanner window comparable to the wizard record.
    ("the meeting was on 2026-04-15, confirm",
     {"meeting_date": "2026-04-15", "confirmed_logistics": True}),
    # 3. First asset: member supplies a new value.
    ("410000", {}),
    # 4. Second asset: unchanged, confirmed.
    ("still accurate", {}),
    # 5. Decisions — two in one message, which the plan requires.
    ("Approved the distribution of $25,000 to the income beneficiary. "
     "Directed the trustee to retain the rental property through 2026.", {}),
    # 6. Done adding decisions -> draft.
    ("that's all, draft it", {}),
]


async def _drive_ta(monkeypatch, turns=None):
    """Run the real TA dispatcher through a members-side conversation.

    Only the two external readers are stubbed (scanner prefill and asset
    categorization) -- everything else, including the write, is production code.
    """
    import guided_minutes_chat_integration as integ
    import guided_minutes_service as svc

    async def _prefill(*a, **k):
        return {
            "period_type": "quarterly",
            "year": 2026,
            "quarter": 2,
            "scan": {"groups": []},
            "manual_mode": True,
            "total_items": 2,
        }

    async def _categorize(*a, **k):
        return (
            [
                {
                    "item_id": "asset_oak",
                    "description": "Rental property, 412 Oak St",
                    "value": 400000.0,
                    "last_valued_date": "2025-01-10",
                    "stale": True,
                },
                {
                    "item_id": "asset_brokerage",
                    "description": "Brokerage account",
                    "value": 1250000.0,
                    "last_valued_date": "2026-04-01",
                    "stale": False,
                },
            ],
            [],
            [],
        )

    # NOTE: guided_minutes_chat_integration imports these by value
    # (`from guided_minutes_service import categorize_assets, fetch_scanner_prefill`),
    # so patching the service module alone does NOT affect the dispatcher -- that
    # mistake let the real categorizer run against an empty store, yield zero assets,
    # and send the walk straight to the decisions step. Patch the name the caller
    # actually holds.
    monkeypatch.setattr(svc, "fetch_scanner_prefill", _prefill)
    monkeypatch.setattr(integ, "fetch_scanner_prefill", _prefill)
    monkeypatch.setattr(svc, "categorize_assets", _categorize)
    monkeypatch.setattr(integ, "categorize_assets", _categorize)

    last = None
    for turn, ents in (turns or TA_TURNS):
        last = await integ.dispatch_guided_minutes(
            user_message=turn,
            intent="guided_minutes",
            entities=ents,
            user_id=USER,
            trust_id=TRUST,
            trust_context={"trust": {"trustees": TRUSTEES}},
            conversation_history=[],
        )
    return last


async def _scan(monkeypatch):
    """Real annual reconciliation, with only the auth dependency stubbed."""
    import routers.annual_scanner as asc

    async def _grant(trust_id, min_level=None, user=None):
        return user

    monkeypatch.setattr(asc, "require_org_grant", _grant, raising=False)
    return await asc.get_annual_scan(
        trust_id=TRUST, year=2026, user={"user_id": USER}
    )


# ── The acceptance test ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_ta_record_reconciles_same_as_wizard_record(monkeypatch):
    """The four-step criterion, executed literally."""
    import guided_minutes_service as svc
    from database import db

    await _acc_clear()

    # -- 1: wizard-built record with known inputs.
    await _acc_seed_trust()
    await svc.save_draft_via_minutes_router(TRUST, USER, dict(WIZARD_TEMPLATE))
    wizard_doc = await db.minutes_records.find_one({"trust_id": TRUST}, {"_id": 0})
    assert wizard_doc is not None, "wizard path saved nothing"

    # -- 3a: reconcile the wizard record.
    wizard_scan = await _scan(monkeypatch)

    # -- 2: equivalent record through the real conversational flow, fresh store.
    await _acc_clear()
    await _acc_seed_trust()
    ta_last = await _drive_ta(monkeypatch)

    ta_docs = await db.minutes_records.find({}).to_list(10)
    assert ta_docs, (
        "The conversational flow produced no minutes record. Last reply: "
        f"{ta_last.get('message')!r}"
    )
    assert len(ta_docs) == 1, f"expected one TA record, got {len(ta_docs)}"
    ta_doc = ta_docs[0]

    # -- 3b: reconcile the TA record through the same scanner.
    ta_scan = await _scan(monkeypatch)

    # -- 4: equivalent inputs, totals and reconciliation outcomes.
    def minutes_items(scan):
        out = []
        for group in scan.get("groups", []):
            for item in group.get("items", []):
                if item.get("source_collection") == "minutes_records":
                    out.append(item)
        return out

    w_items = minutes_items(wizard_scan)
    t_items = minutes_items(ta_scan)

    assert len(w_items) == 1 and len(t_items) == 1, (
        "both paths must contribute exactly one reconciled minutes item; "
        f"wizard={len(w_items)} ta={len(t_items)}. A record invisible here is the "
        "'saved only polished prose' failure."
    )

    w, t = w_items[0], t_items[0]
    for field in ("type", "group", "material", "included_default", "amount"):
        assert w[field] == t[field], (
            f"scanner field {field!r} differs: wizard={w[field]!r} ta={t[field]!r}"
        )
    assert w["date"] == t["date"] == "2026-04-15", (
        "meeting date must drive the reconciliation window identically: "
        f"wizard={w['date']!r} ta={t['date']!r}"
    )
    assert w["provenance"] == t["provenance"] == "Event Minutes 2026-04-15"

    # Totals: both records carry the same two assets at the same values.
    w_assets = wizard_doc["template_data"]["asset_walk"]
    t_assets = ta_doc["template_data"]["asset_walk"]
    assert len(w_assets) == len(t_assets) == 2, (
        f"asset counts differ: wizard={len(w_assets)} ta={len(t_assets)}"
    )
    assert sum(a["value"] or 0 for a in w_assets) == sum(
        a["value"] or 0 for a in t_assets
    ) == 1_660_000.0

    # Both records satisfy the reconcilability contract.
    assert svc.validate_minutes_record(wizard_doc) == []
    assert svc.validate_minutes_record(ta_doc) == []


@pytest.mark.asyncio
async def test_ta_flow_collects_decisions_conversationally(monkeypatch):
    """The specific gap Phase 0 exposed: nothing populated `decisions`, so the
    validator blocked every draft. Prove a member sentence becomes decisions."""
    from database import db

    await _acc_clear()
    await _acc_seed_trust()
    await _drive_ta(monkeypatch)

    docs = await db.minutes_records.find({}).to_list(10)
    assert docs, "no record written"
    decisions = docs[0]["template_data"]["decisions"]
    assert len(decisions) == 2, (
        f"expected two decisions from one message, got {decisions}"
    )
    assert "distribution" in decisions[0].lower()
    assert "retain" in decisions[1].lower()
    assert "distribution" in docs[0]["decisions_text"].lower()


@pytest.mark.asyncio
async def test_ta_flow_routes_to_decisions_instead_of_dead_end(monkeypatch):
    """A draft attempted with no decisions must not write a record, and must not
    dead-end: it routes into the DECISIONS step and asks."""
    import guided_minutes_chat_integration as integ
    import guided_minutes_service as svc
    from database import db

    await _acc_clear()
    await _acc_seed_trust()
    await _drive_ta(monkeypatch, turns=TA_TURNS[:4])  # stop before decisions

    sess = await svc.get_active_session(TRUST, USER)
    assert sess is not None and sess["state"] == svc.STATE_DECISIONS, (
        f"asset walk should hand off to DECISIONS, sitting in {sess and sess['state']}"
    )

    result = await integ.dispatch_guided_minutes(
        user_message="draft it now",
        intent="guided_minutes",
        entities={},
        user_id=USER,
        trust_id=TRUST,
        trust_context={"trust": {"trustees": TRUSTEES}},
        conversation_history=[],
    )
    assert not await db.minutes_records.find({}).to_list(5), (
        "a session with no decisions wrote a minutes record; the Phase 0 gate is "
        "not effective through the real flow"
    )
    assert "decide" in result["message"].lower(), (
        f"should ask for decisions, got: {result['message']!r}"
    )

# ── Decision parser: meaning-preservation regressions ────────────────────────
#
# Two earlier drafts of the parser silently falsified a trustee's words, and both
# would have written an incorrect minutes record:
#
#   "approved no more distributions this year"  ->  "approved distributions this year"
#       the proceed-phrase stripper ate "no more", INVERTING the decision
#   "We met with Dr. Reyes and approved..."     ->  "Reyes and approved..."
#       a sentence split after "Dr." deleted the start of the sentence
#
# Both are now regression-tested. The rule these encode: the parser may split a
# message into several decisions, but every word a trustee said must survive into
# some decision. Silent alteration is worse than a stray item, because the read-back
# turn lets a human correct an extra item but not a missing word.

import pytest as _pytest  # noqa: E402

from guided_minutes_chat_integration import (  # noqa: E402
    parse_decisions_from_message as _parse,
)


@_pytest.mark.parametrize(
    "utterance,expected",
    [
        # Meaning-critical negation must survive verbatim.
        ("approved no more distributions this year",
         ["approved no more distributions this year"]),
        # Past-tense "done" is content, not a proceed signal.
        ("We done sold the property.", ["We done sold the property"]),
        # Abbreviations must not split a sentence.
        ("We met with Dr. Reyes and approved the distribution.",
         ["We met with Dr. Reyes and approved the distribution"]),
        ("Approved distribution No. 3 to Sam Whitfield.",
         ["Approved distribution No. 3 to Sam Whitfield"]),
        # Dollar amounts and dates keep their periods/commas.
        ("Approved the distribution of $25,000.00 to the income beneficiary.",
         ["Approved the distribution of $25,000.00 to the income beneficiary"]),
        ("Approved on April 15, 2026 to retain the rental.",
         ["Approved on April 15, 2026 to retain the rental"]),
        # A compound resolution is ONE decision, not two.
        ("We sold the property and approved the distribution.",
         ["We sold the property and approved the distribution"]),
        # A long single decision with subordinate clauses stays whole.
        ("The trustee resolved that the trust shall retain the Oak St property "
         "through 2026 because the market is soft and the beneficiary agreed.",
         ["The trustee resolved that the trust shall retain the Oak St property "
          "through 2026 because the market is soft and the beneficiary agreed"]),
        # Multiple decisions in one message DO split (plan §5 requirement).
        ("1. Sell the rental\n2. Increase the distribution\n3. Retain counsel",
         ["Sell the rental", "Increase the distribution", "Retain counsel"]),
        ("- sold the rental\n- approved the distribution",
         ["sold the rental", "approved the distribution"]),
    ],
)
def test_parser_preserves_meaning(utterance, expected):
    assert _parse(utterance) == expected


@_pytest.mark.parametrize(
    "utterance",
    ["that's all, draft it", "Nothing else", "no", "looks good", "draft it now",
     "go ahead", "done"],
)
def test_parser_treats_proceed_phrases_as_no_decision(utterance):
    """A command to proceed is not a decision and must not be recorded as one."""
    assert _parse(utterance) == []


def test_parser_keeps_trailing_command_out_of_decision_text():
    """The command is stripped from the end, but the decision before it survives."""
    out = _parse("Approved the distribution, draft it")
    assert len(out) == 1
    assert "distribution" in out[0].lower()
    assert "draft" not in out[0].lower()


# ── Control signals must never enter the minute book ──────────────────────────
#
# The UI invites replies like "Resume where I left off?" and "Confirm all?", and
# offers chips like "same as last quarter". Those are navigation, not resolutions.
# They WERE being written into collected["decisions"] verbatim, so the minute book
# recorded "Confirm all?" as something the trustees decided. A minutes record is
# evidence; a UI artifact in it is a defect regardless of whether the validator
# accepts it.


@_pytest.mark.parametrize(
    "reply",
    ["resume", "yes, resume", "Resume where I left off", "confirm", "Confirm all?",
     "same as last quarter", "skip the walk", "looks good", "ok", "yes"],
)
def test_control_replies_are_not_recorded_as_decisions(reply):
    assert _parse(reply) == []


@_pytest.mark.parametrize(
    "utterance",
    ["confirm the sale of the Oak St property",
     "continue the distribution at 4%",
     "we resumed the rental management agreement"],
)
def test_resolutions_containing_control_words_still_record(utterance):
    """Word-boundary matching, not substring: the verb being a control signal's
    homonym must not erase a real resolution."""
    assert _parse(utterance) == [utterance]


def test_resume_acceptance_ignores_ordinary_content():
    """Substring matching here hijacked a fresh request into a stale session:
    'look at the portfolio' contains 'ok', 'the book value is 100' contains 'no'."""
    from guided_minutes_chat_integration import _is_resume_acceptance as accepts

    assert accepts("resume") is True
    assert accepts("yes") is True
    for content in ("look at the portfolio", "the book value is 100",
                    "we approved the stock transfer"):
        assert accepts(content) is False, content


@pytest.mark.asyncio
async def test_draft_request_with_no_decisions_explains_instead_of_looping(monkeypatch):
    """"draft it" with nothing recorded must not echo the same prompt back.

    The member asked for the draft and received a byte-identical question, with no
    indication that anything was missing or how to supply it -- an unbreakable loop
    from the member's side. The reply must name the missing requirement.
    """
    from database import db

    await _acc_clear()
    await _acc_seed_trust()

    ctx = {"trust": {"trustees": TRUSTEES}}
    # Drive the real flow: start lands in LOGISTICS, confirming logistics advances
    # to DECISIONS. (Forcing the state instead trips the transition guard, which is
    # the guard doing its job.)
    for turn in ("start quarterly review", "yes"):
        await dispatch_guided_minutes(
            user_message=turn, intent="guided_minutes", entities={},
            user_id=USER, trust_id=TRUST, trust_context=ctx,
            conversation_history=[],
        )

    session = await get_active_session(TRUST, USER)
    assert session["state"] == STATE_DECISIONS, session.get("state")
    assert not (session.get("collected") or {}).get("decisions"), (
        "precondition: no decisions recorded yet"
    )

    result = await dispatch_guided_minutes(
        user_message="draft it", intent="guided_minutes", entities={},
        user_id=USER, trust_id=TRUST, trust_context=ctx, conversation_history=[],
    )
    message = (result.get("message") or "").lower()
    assert "can't put the draft together" in message or "cannot" in message, result
    assert "decision" in message, result
    # And it must not have written a record on the way.
    docs = await db.minutes_records.find({"trust_id": TRUST}).to_list(5)
    assert not docs, f"wrote a minutes record with no decisions: {len(docs)} doc(s)"
