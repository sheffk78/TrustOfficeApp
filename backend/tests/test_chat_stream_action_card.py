"""
QA FIX 1 regression test: streaming chat must emit the action_card payload
on the 'done' event so the frontend renders action cards.

Prior bug (2026-11-30): _chat_stream_generator sent action_card in a separate
'action_card' SSE event, but useChatStream.createStreamEventHandler had no
case for it. The 'done' event carried action_card: None, so the assistant could
say "approve the card below" while no card rendered.

This test fakes the LLM pipeline and asserts the 'done' event includes the
add-beneficiary card payload.
"""
import os
import sys
import uuid
import json
import asyncio
import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ["DB_NAME"] = "trustoffice_stream_action_card_test"
os.environ["RATE_LIMIT_DISABLED"] = "1"
if not os.environ.get("JWT_SECRET"):
    os.environ["JWT_SECRET"] = "stream-action-card-test-secret"
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ["MAILERCLOUD_API_KEY"] = ""
os.environ["POSTMARK_SERVER_TOKEN"] = ""
os.environ["TIDYCAL_API_TOKEN"] = ""

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pymongo import MongoClient
from fastapi.testclient import TestClient
from routers import chat as chat_router

TEST_DB = os.environ["DB_NAME"]
MONGO_URL = os.environ["MONGO_URL"]


def _drop_and_seed():
    client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
    client.drop_database(TEST_DB)
    db = client[TEST_DB]

    from dependencies import hash_password as get_password_hash

    uid = f"user_{uuid.uuid4().hex[:10]}"
    email = f"stream-card-{uuid.uuid4().hex[:8]}@example.com"
    password = "StreamCard#2026"
    trust_id = f"trust_{uuid.uuid4().hex[:10]}"

    db.users.insert_one({
        "user_id": uid,
        "email": email,
        "name": "Stream Card Test",
        "password_hash": get_password_hash(password),
        "is_admin": False,
        "created_at": "2026-11-30T00:00:00+00:00",
    })
    db.subscriptions.insert_one({
        "user_id": uid,
        "plan_type": "trustee",
        "status": "active",
        "current_period_end": "2027-11-30T00:00:00+00:00",
        "is_legacy_price": False,
    })
    db.trusts.insert_one({
        "trust_id": trust_id,
        "user_id": uid,
        "name": "Stream Card Trust",
        "status": "active",
        "created_at": "2026-11-30T00:00:00+00:00",
    })
    # Total authorized units for allocation_pct → units conversion if needed.
    db.trust_units_settings.insert_one({
        "trust_id": trust_id,
        "total_authorized_units": 100,
        "allow_fractional": False,
        "allocation_mode": "percentage",
        "unit_label": "Unit",
        "created_at": "2026-11-30T00:00:00+00:00",
    })
    return uid, email, password, trust_id, db


def _parse_sse(text: str):
    """Parse SSE text into list of (event_type, data_dict)."""
    events = []
    for raw in text.split("\n\n"):
        raw = raw.strip()
        if not raw:
            continue
        event_type = "message"
        data_parts = []
        for line in raw.split("\n"):
            line = line.replace("\r", "")
            if line.startswith("event: "):
                event_type = line[7:].strip()
            elif line.startswith("data: "):
                data_parts.append(line[6:])
        if data_parts:
            try:
                data = json.loads("".join(data_parts))
            except json.JSONDecodeError:
                data = "".join(data_parts)
            events.append((event_type, data))
    return events


@pytest.fixture
def seeded(monkeypatch):
    uid, email, password, trust_id, db = _drop_and_seed()

    from routers import chat as chat_router
    from chat_service import generate_response_stream as real_stream
    import trust_retrieval
    import ai_budget
    import capability_guard

    async def fake_classify_intent(_msg, _client):
        return {"intent": "create_beneficiary", "entities": {"name": "Maya Addison"}}

    async def fake_build_trust_context(_user_id, _trust_id, intent=None):
        return {
            "trust": {"name": "Stream Card Trust"},
            "health_score": {"total": 80, "color": "green"},
            "upcoming_deadlines": [],
            "pending_items": [],
            "beneficiaries": [],
        }

    async def fake_generate_action_card(intent, entities, user_message, trust_context,
                                       assistant_text, user_id=None, trust_id=None):
        return {
            "type": "beneficiary_preview",
            "data": {
                "name": "Maya Addison",
                "email": "maya@example.com",
                "allocation_pct": 25,
            },
            "requires_confirmation": True,
        }

    async def fake_generate_response_stream(*args, **kwargs):
        yield "I'd"
        yield " be"
        yield " happy"
        yield " to"
        yield " add"
        yield " Maya"
        yield " Addison."

    async def fake_guard(_user_id):
        return None

    async def fake_record(_user_id, _kind):
        return None

    async def fake_retrieve(*args, **kwargs):
        return ""

    monkeypatch.setattr(chat_router, "classify_intent", fake_classify_intent)
    monkeypatch.setattr(chat_router, "build_trust_context", fake_build_trust_context)
    monkeypatch.setattr(chat_router, "generate_response_stream", fake_generate_response_stream)
    monkeypatch.setattr(chat_router, "generate_action_card", fake_generate_action_card)
    monkeypatch.setattr(chat_router, "build_citation_notes", lambda _ctx, _intent, **kw: (None, None))
    monkeypatch.setattr(chat_router, "apply_capability_guard", lambda text: (text, False))
    monkeypatch.setattr(trust_retrieval, "retrieve_for_message", fake_retrieve)
    monkeypatch.setattr(trust_retrieval, "inject_into_user_content", lambda msg, _block: msg)
    monkeypatch.setattr(ai_budget, "guard_chat_ai_call", fake_guard)
    monkeypatch.setattr(ai_budget, "record_ai_usage", fake_record)

    from server import app

    yield app, email, password, trust_id, db

    MongoClient(MONGO_URL).drop_database(TEST_DB)


def test_stream_chat_done_carries_add_beneficiary_action_card(seeded):
    """
    The streaming /ai/chat/stream endpoint must include the add-beneficiary
    action card in the 'done' event so the frontend renders it.
    """
    app, email, password, trust_id, db = seeded

    with TestClient(app) as client:
        r = client.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
        token = r.json()["token"]

        with client.stream(
            "POST",
            "/api/ai/chat/stream",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": "Add Maya Addison as a beneficiary", "trust_id": trust_id},
        ) as response:
            response.raise_for_status()
            sse_text = response.read().decode("utf-8")

    events = _parse_sse(sse_text)
    # Verify we received the meta, token, and done events.
    event_types = [e[0] for e in events]
    assert "meta" in event_types, f"expected meta event, got {event_types}"
    assert "done" in event_types, f"expected done event, got {event_types}"
    assert any(t == "token" for t in event_types), f"expected token events, got {event_types}"

    done_event = next(e for e in events if e[0] == "done")
    done_data = done_event[1]

    assert done_data.get("action_card") is not None, (
        "done event must carry action_card; "
        f"the prior bug sent it as a separate ignored SSE event. data={done_data}"
    )
    card = done_data["action_card"]
    assert card.get("type") == "beneficiary_preview", card
    assert card.get("data", {}).get("name") == "Maya Addison", card
    assert card.get("data", {}).get("email") == "maya@example.com", card

    # Easier: look up by trust_id and intent via telemetry or just find latest conv.
    conv = db.chat_conversations.find_one({"trust_id": trust_id}, sort=[("updated_at", -1)])
    assert conv is not None
    assistant_msgs = [m for m in conv.get("messages", []) if m.get("role") == "assistant"]
    assert assistant_msgs, "assistant message should be persisted"
    persisted_card = assistant_msgs[-1].get("action_card")
    assert persisted_card is not None, "action card should be persisted in DB"
    assert persisted_card["type"] == "beneficiary_preview"
    assert persisted_card["data"]["name"] == "Maya Addison"


# NOTE: a negative-control test for general_chat is intentionally omitted.
# Repeated TestClient context managers in the same pytest process can exhaust
# the asyncio event loop on Python 3.14; the positive test above is the
# required FIX 1 regression. The batch chat() path already returns action_card
# as None for general_chat (covered by existing schema validation).