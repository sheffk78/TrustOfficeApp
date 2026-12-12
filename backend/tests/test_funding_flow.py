"""
Tests for Trust Funding Preparation v1 backend.

Run: cd /Users/socializerender/Projects/TrustOfficeApp/backend && .venv/bin/python -m pytest tests/test_funding_flow.py -v
"""

import hashlib
import json
import os
import sys
from datetime import datetime, timezone

import pytest

BACKEND_DIR = os.path.join(os.path.dirname(__file__), "..")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, os.path.abspath(BACKEND_DIR))

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-for-unit-tests")


# ── Fixtures ────────────────────────────────────────────────────────────────

class FakeCollection:
    def __init__(self, find_one_result=None, find_results=None):
        self._find_one_result = find_one_result
        self._find_results = find_results or []
        self.last_record = None
        self.updated = []
        self.inserted = []

    async def find_one(self, *a, **k):
        return self._find_one_result

    def find(self, *a, **k):
        class _Cursor:
            def __init__(inner_self, items):
                inner_self._items = items
            def sort(self, *a, **k):
                return self
            def skip(self, n):
                return self
            def limit(self, n):
                return self
            async def to_list(self, n):
                return self._items
        return _Cursor(self._find_results)

    async def insert_one(self, record):
        self.inserted.append(record)
        self.last_record = record
        self._find_one_result = record

    async def update_one(self, filter_, update):
        self.updated.append({"filter": filter_, "update": update})
        # Simulate update by mutating _find_one_result if it exists and matches
        if self._find_one_result:
            setvals = update.get("$set", {})
            for k, v in setvals.items():
                self._find_one_result[k] = v

    async def create_index(self, *a, **k):
        pass


class FakeDB:
    def __init__(self):
        self.trusts = FakeCollection()
        self.schedule_a_items = FakeCollection()
        self.resolution_executions = FakeCollection()
        self.vault_documents = FakeCollection()
        self.funding_flow_sessions = FakeCollection()
        self.chat_conversations = FakeCollection()
        self.audit_logs = FakeCollection()
        self.guided_minutes_sessions = FakeCollection()

    def __getattr__(self, name):
        col = FakeCollection()
        setattr(self, name, col)
        return col


@pytest.fixture
def fake_db(monkeypatch):
    import funding_flow_engine as engine
    import utils.audit as audit
    import database as db_mod

    db = FakeDB()
    monkeypatch.setattr(engine, "db", db)
    monkeypatch.setattr(db_mod, "db", db)
    monkeypatch.setattr(audit, "db", db)
    return db


@pytest.fixture
def fake_user_id():
    return "user_test_1"


@pytest.fixture
def fake_trust_id():
    return "trust_test_1"


# ── Helpers ─────────────────────────────────────────────────────────────────

async def _dispatch(fake_user_id, fake_trust_id, entities, db, stage=None):
    from funding_flow_engine import dispatch_funding_flow

    # Pre-seed session if stage given
    if stage:
        from funding_flow_engine import create_session, update_session
        sess = await create_session(fake_user_id, fake_trust_id)
        if stage != "intro":
            sess = await update_session(sess["session_id"], stage, {"asset_class": "real_property", "item_id": "item_1"})

    return await dispatch_funding_flow(
        user_message="test",
        intent="prepare_funding",
        entities=entities,
        user_id=fake_user_id,
        trust_id=fake_trust_id,
        trust_context={},
        conversation_history=[],
    )


# ── Tests ─────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_copy_version_constant():
    from funding_flow_copy import FUNDING_COPY_VERSION
    assert FUNDING_COPY_VERSION.startswith("funding_copy_v")


@pytest.mark.asyncio
async def test_copy_hash_deterministic():
    from funding_flow_copy import get_copy_hash
    h1 = get_copy_hash()
    h2 = get_copy_hash()
    assert len(h1) == 64
    assert h1 == h2


@pytest.mark.asyncio
async def test_no_transfer_complete_state_in_copy():
    from funding_flow_copy import _copy_pack
    pack = _copy_pack()
    assert "No transfer has occurred; the asset remains titled as before." in pack["terminal_body"]
    # There is no state named transfer-complete or funded
    assert "transfer-complete" not in pack["terminal_body"].lower()
    assert "has been transferred" not in pack["terminal_body"].lower()


@pytest.mark.asyncio
async def test_state_machine_has_no_transfer_complete_state():
    from funding_flow_engine import STAGES_IN_ORDER
    for s in STAGES_IN_ORDER:
        assert "transfer-complete" not in s
        assert "funded" not in s


@pytest.mark.asyncio
async def test_happy_path_intro_to_asset_class(fake_db, fake_user_id, fake_trust_id):
    result = await _dispatch(fake_user_id, fake_trust_id, {"stage_action": "begin"}, fake_db)
    assert result["action_card"]["type"] == "funding_flow"
    assert result["action_card"]["stage"] == "asset_class"
    assert result["action_card"]["copy_version"].startswith("funding_copy_v")


@pytest.mark.asyncio
async def test_happy_path_asset_class_to_select(fake_db, fake_user_id, fake_trust_id):
    # Seed session at asset_class stage
    from funding_flow_engine import create_session, update_session
    sess = await create_session(fake_user_id, fake_trust_id)
    sess = await update_session(sess["session_id"], "asset_class", {"asset_class": None})

    # Pre-seed one schedule_a item
    fake_db.schedule_a_items._find_results = [
        {"item_id": "item_1", "description": "Main St House", "identifier": "123-45-678", "approximate_value": 350000}
    ]
    fake_db.trusts._find_one_result = {"name": "Test Trust"}

    result = await _dispatch(fake_user_id, fake_trust_id, {"asset_class": "real_property"}, fake_db, stage="asset_class")
    # Because get_active_session returns the most recent non-terminal session,
    # the existing session will be used and transitioned from asset_class -> asset_select
    card = result["action_card"]
    assert card["stage"] == "asset_select"
    assert card["asset_class"] == "real_property"


@pytest.mark.asyncio
async def test_flag_off_resolution_offer_skipped(fake_db, fake_user_id, fake_trust_id, monkeypatch):
    monkeypatch.setenv("FUNDING_RESOLUTION_ENABLED", "false")
    # Need to reimport so the module-level constant picks up the env var
    import importlib
    import funding_flow_engine
    importlib.reload(funding_flow_engine)

    from funding_flow_engine import STAGE_RESOLUTION_OFFER, update_session, create_session

    sess = await create_session(fake_user_id, fake_trust_id)
    sess = await update_session(sess["session_id"], STAGE_RESOLUTION_OFFER, {"asset_class": "real_property"})

    result = await funding_flow_engine.dispatch_funding_flow(
        user_message="test",
        intent="prepare_funding",
        entities={"stage_action": "finish"},
        user_id=fake_user_id,
        trust_id=fake_trust_id,
        trust_context={},
        conversation_history=[],
    )
    card = result["action_card"]
    assert card["type"] == "funding_terminal"
    assert "No transfer has occurred" in result["message"]


@pytest.mark.asyncio
async def test_invariant_cross_tenant_rejected(fake_db, fake_user_id, fake_trust_id):
    from funding_flow_engine import _enforce_trust_binding

    # Session trust_id != asset trust_id
    session = {"user_id": fake_user_id, "trust_id": fake_trust_id}
    fake_db.schedule_a_items._find_one_result = {"item_id": "item_x", "trust_id": "other_trust"}

    with pytest.raises(ValueError, match="Cross-tenant mismatch"):
        await _enforce_trust_binding(session, "item_x")


@pytest.mark.asyncio
async def test_invariant_wrong_asset_not_found(fake_db, fake_user_id, fake_trust_id):
    from funding_flow_engine import _enforce_trust_binding

    session = {"user_id": fake_user_id, "trust_id": fake_trust_id}
    fake_db.schedule_a_items._find_one_result = None

    with pytest.raises(ValueError, match="Asset not found"):
        await _enforce_trust_binding(session, "item_missing")


@pytest.mark.asyncio
async def test_idempotency_returns_existing_draft(fake_db, fake_user_id, fake_trust_id):
    from funding_flow_engine import _existing_draft

    fake_db.resolution_executions._find_one_result = {
        "resolution_id": "res_existing",
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "state": "draft",
    }

    result = await _existing_draft("item_1", fake_trust_id)
    assert result["resolution_id"] == "res_existing"


@pytest.mark.asyncio
async def test_required_fields_validation_blocks_incomplete(fake_db, fake_user_id, fake_trust_id, monkeypatch):
    monkeypatch.setenv("FUNDING_RESOLUTION_ENABLED", "true")
    import importlib
    import funding_flow_engine
    importlib.reload(funding_flow_engine)

    from funding_flow_engine import _handoff_resolution_render

    # Asset missing required 'identifier' for real_property
    fake_db.schedule_a_items._find_one_result = {
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "category": "real_property",
        "description": "Main St House",
        "identifier": "",
        "date_conveyed": "2024-01-15",
    }
    fake_db.trusts._find_one_result = {"name": "Test Trust"}

    session = {
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "user_id": fake_user_id,
        "asset_class": "real_property",
        "session_id": "ffs_test",
    }

    result = await _handoff_resolution_render(session)
    assert result["success"] is False
    assert "Missing required fields" in result["error"]


@pytest.mark.asyncio
async def test_audit_event_logged_per_stage(fake_db, fake_user_id, fake_trust_id):
    from funding_flow_engine import dispatch_funding_flow

    fake_db.trusts._find_one_result = {"name": "Test Trust"}
    fake_db.schedule_a_items._find_results = [
        {"item_id": "item_1", "description": "House", "identifier": "", "approximate_value": None}
    ]

    result = await dispatch_funding_flow(
        user_message="test",
        intent="prepare_funding",
        entities={"stage_action": "begin"},
        user_id=fake_user_id,
        trust_id=fake_trust_id,
        trust_context={},
        conversation_history=[],
    )
    # Should have created a session and logged a funding_flow_started event
    audit_actions = [r["action"] for r in fake_db.audit_logs.inserted]
    assert "funding_flow_started" in audit_actions


@pytest.mark.asyncio
async def test_no_llm_client_called_during_stage_transitions(monkeypatch):
    """
    Council rail: assert that no LLM client call participates in flow-step generation.
    We stub ai_draft and ai_draft_stream and assert they were never called.
    """
    import funding_flow_engine
    import funding_flow_copy
    from funding_flow_engine import dispatch_funding_flow

    calls = []

    async def _fake_ai_draft(*a, **k):
        calls.append("ai_draft")
        return "fake"

    async def _fake_ai_draft_stream(*a, **k):
        calls.append("ai_draft_stream")
        yield "fake"

    monkeypatch.setattr("ai_client.ai_draft", _fake_ai_draft)
    monkeypatch.setattr("ai_client.ai_draft_stream", _fake_ai_draft_stream)

    # Reset DB
    fake_local = FakeDB()
    fake_local.trusts._find_one_result = {"name": "Test Trust"}
    fake_local.schedule_a_items._find_results = [
        {"item_id": "item_1", "description": "House", "identifier": "", "approximate_value": None}
    ]
    monkeypatch.setattr(funding_flow_engine, "db", fake_local)

    result = await dispatch_funding_flow(
        user_message="test",
        intent="prepare_funding",
        entities={"stage_action": "begin"},
        user_id="u1",
        trust_id="t1",
        trust_context={},
        conversation_history=[],
    )
    assert result["action_card"]["type"] == "funding_flow"
    assert "ai_draft" not in calls
    assert "ai_draft_stream" not in calls


@pytest.mark.asyncio
async def test_copy_pack_includes_all_council_rails():
    from funding_flow_copy import _copy_pack, CHECKLISTS, REQUIRED_FIELDS
    pack = _copy_pack()
    # Checklists for all 4 asset classes
    for cls in ("real_property", "securities", "vehicle", "tangible"):
        assert cls in CHECKLISTS
        assert len(CHECKLISTS[cls]) > 0
        assert cls in REQUIRED_FIELDS
    # No legal advice in checklist text
    for cls, items in CHECKLISTS.items():
        text = " ".join(items).lower()
        assert "quitclaim" not in text
        assert "warranty" not in text
        assert "due-on-sale" not in text
        # Disallow tax advice phrases, not generic factual terms like taxpayer ID
        assert "tax consequences" not in text
        assert "tax advice" not in text


@pytest.mark.asyncio
async def test_terminal_card_payload_shape(fake_db, fake_user_id, fake_trust_id):
    from funding_flow_engine import STAGE_TERMINAL, update_session, create_session

    sess = await create_session(fake_user_id, fake_trust_id)
    sess = await update_session(sess["session_id"], STAGE_TERMINAL)

    from funding_flow_engine import _build_terminal_response
    result = await _build_terminal_response(sess)
    card = result["action_card"]
    assert card["type"] == "funding_terminal"
    assert card["copy_version"].startswith("funding_copy_v")
    assert "No transfer has occurred" in result["message"]


@pytest.mark.asyncio
async def test_resolution_render_flag_on_triggers_render(fake_db, fake_user_id, fake_trust_id, monkeypatch):
    monkeypatch.setenv("FUNDING_RESOLUTION_ENABLED", "true")
    import importlib
    import funding_flow_engine
    importlib.reload(funding_flow_engine)

    from funding_flow_engine import _handoff_resolution_render

    fake_db.schedule_a_items._find_one_result = {
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "category": "real_property",
        "description": "Main St House",
        "identifier": "123-45-678",
        "date_conveyed": "2024-01-15",
        "approximate_value": 350000,
    }
    fake_db.trusts._find_one_result = {"name": "Test Trust", "start_date": "2020-01-01", "trustees": ["Alice"]}

    session = {
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "user_id": fake_user_id,
        "asset_class": "real_property",
        "session_id": "ffs_test",
    }

    result = await _handoff_resolution_render(session)
    assert result["success"] is True
    assert "pdf_hash" in result
    assert "template_version" in result


@pytest.mark.asyncio
async def test_resolution_render_idempotent_returns_existing(fake_db, fake_user_id, fake_trust_id, monkeypatch):
    monkeypatch.setenv("FUNDING_RESOLUTION_ENABLED", "true")
    import importlib
    import funding_flow_engine
    importlib.reload(funding_flow_engine)

    from funding_flow_engine import _handoff_resolution_render

    fake_db.schedule_a_items._find_one_result = {
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "category": "real_property",
        "description": "Main St House",
        "identifier": "123-45-678",
        "date_conveyed": "2024-01-15",
        "approximate_value": 350000,
    }
    fake_db.trusts._find_one_result = {"name": "Test Trust", "start_date": "2020-01-01", "trustees": ["Alice"]}
    fake_db.resolution_executions._find_one_result = {
        "resolution_id": "res_old",
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "state": "draft",
    }

    session = {
        "item_id": "item_1",
        "trust_id": fake_trust_id,
        "user_id": fake_user_id,
        "asset_class": "real_property",
        "session_id": "ffs_test",
    }

    result = await _handoff_resolution_render(session)
    assert result["success"] is True
    assert result["idempotent"] is True
    assert result["resolution_id"] == "res_old"
