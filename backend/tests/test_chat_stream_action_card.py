"""
QA FIX 1 regression test: streaming chat must emit the action_card payload
on the 'done' event so the frontend renders action cards.

Full-suite-safe (2026-12-01): the prior TestClient+in-process app version
failed mid-suite with 401 'Invalid credentials' on its seeded-login call.
Root cause is the Python 3.14 / TestClient / Motor event-loop exhaustion
class already proven in c8a31e5: multiple TestClient contexts in one pytest
process can leave the shared loop in a state where later in-process app
instances see stale/no database handles. This module therefore spins
uvicorn as a SUBPROCESS with a fresh database, logs in over real HTTP, and
keeps the original assertion unchanged.

The live subprocess is started via a wrapper script that monkeypatches the
chat/AI dependencies to deterministic fakes (same fakes the original test
used), so the test needs no API keys and remains hermetic.

Pattern proven by:
- tests/test_qa_trust_profile_save_readback.py
- tests/test_wave1_execution_integrity.py (commit c8a31e5)
"""
import os
import sys
import uuid
import json
import time
import socket
import subprocess
import tempfile
import pathlib

import pytest
import requests
from pymongo import MongoClient

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("JWT_SECRET", "stream-action-card-test-secret")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

MONGO_URL = os.environ["MONGO_URL"]
TEST_DB = "trustoffice_stream_action_card_live"


def _mongo_available() -> bool:
    try:
        MongoClient(MONGO_URL, serverSelectionTimeoutMS=1500).server_info()
        return True
    except Exception:
        return False


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_healthy(base: str, timeout: float = 60.0) -> None:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        try:
            r = requests.get(f"{base}/api/health", timeout=3)
            if r.status_code == 200:
                return
            last = f"{r.status_code} {r.text[:120]}"
        except Exception as e:  # noqa: BLE001 — probe until ready
            last = str(e)[:120]
        time.sleep(0.5)
    raise RuntimeError(f"server never became healthy: {last}")


BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def _write_server_wrapper(tmpdir: str, port: int) -> str:
    """Create a uvicorn entry point that monkeypatches chat dependencies."""
    wrapper_dir = pathlib.Path(tmpdir)

    fake_ai_client = """\
import asyncio
async def ai_draft(*args, **kwargs):
    return None
async def ai_draft_stream(*args, **kwargs):
    for chunk in ["I'd", " be", " happy", " to", " add", " Maya", " Addison."]:
        yield chunk
async def ai_sonnet(*args, **kwargs):
    return ""
"""
    (wrapper_dir / "ai_client.py").write_text(fake_ai_client)

    fake_trust_retrieval = """\
async def retrieve_for_message(*args, **kwargs):
    return ""
def inject_into_user_content(msg, _block=None, **_):
    return msg
"""
    (wrapper_dir / "trust_retrieval.py").write_text(fake_trust_retrieval)

    fake_ai_budget = """\
async def guard_chat_ai_call(*args, **kwargs):
    return None
async def record_ai_usage(*args, **kwargs):
    return None
"""
    (wrapper_dir / "ai_budget.py").write_text(fake_ai_budget)

    wrapper_main = """\
import sys
import os

wrapper_dir = {wrapper_dir}
sys.path.insert(0, wrapper_dir)

# Force the subprocess to use the local test DB and disable rate limits.
os.environ["MONGO_URL"] = {mongo_url}
os.environ["DB_NAME"] = {test_db}
os.environ["JWT_SECRET"] = os.environ.get("JWT_SECRET", "stream-action-card-test-secret")
os.environ["RATE_LIMIT_DISABLED"] = "1"
os.environ["MAILERCLOUD_API_KEY"] = ""
os.environ["POSTMARK_SERVER_TOKEN"] = ""
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
os.environ["OPENROUTER_API_KEY"] = ""
# No Ollama emergency fallback in the subprocess either: the wrapper fakes
# ai_client entirely, and a reachable/unreachable Ollama must not matter.
os.environ["OLLAMA_HOST"] = "http://localhost:1"

backend_dir = {backend_dir}
sys.path.insert(0, backend_dir)

# Import real app (which imports chat_router, chat_service, etc.)
import server  # noqa
import chat_service
import routers.chat as chat_router
import trust_retrieval
import ai_budget

async def fake_classify_intent(_msg, _client):
    return {{"intent": "create_beneficiary", "entities": {{"name": "Maya Addison"}}}}

async def fake_build_trust_context(_user_id, _trust_id, intent=None):
    return {{
        "trust": {{"name": "Stream Card Trust"}},
        "health_score": {{"total": 80, "color": "green"}},
        "upcoming_deadlines": [],
        "pending_items": [],
        "beneficiaries": [],
    }}

async def fake_generate_action_card(intent, entities, user_message, trust_context,
                                     assistant_text, user_id=None, trust_id=None):
    return {{
        "type": "beneficiary_preview",
        "data": {{
            "name": "Maya Addison",
            "email": "maya@example.com",
            "allocation_pct": 25,
        }},
        "requires_confirmation": True,
    }}

async def fake_generate_response_stream(*args, **kwargs):
    for chunk in ["I'd", " be", " happy", " to", " add", " Maya", " Addison."]:
        yield chunk

def fake_build_citation_notes(_ctx, _intent, **kw):
    return (None, None)

def fake_apply_capability_guard(*args, **kwargs):
    # The real route passes keyword args (execution_result, conversation_id,
    # action_type, action_data). This stub only needs to return (text, False),
    # so accept anything to stay signature-compatible with the real function.
    return (args[0] if args else "", False)

# Patch both chat_router (which imported these names at module load) and the
# underlying chat_service module.
chat_router.classify_intent = fake_classify_intent
chat_router.build_trust_context = fake_build_trust_context
chat_router.generate_response_stream = fake_generate_response_stream
chat_router.generate_action_card = fake_generate_action_card
chat_router.build_citation_notes = fake_build_citation_notes
chat_router.apply_capability_guard = fake_apply_capability_guard

chat_service.classify_intent = fake_classify_intent
chat_service.build_trust_context = fake_build_trust_context
chat_service.generate_response_stream = fake_generate_response_stream
chat_service.generate_action_card = fake_generate_action_card
chat_service.build_citation_notes = fake_build_citation_notes

async def fake_retrieve_for_message(*args, **kwargs):
    return ""
trust_retrieval.retrieve_for_message = fake_retrieve_for_message
trust_retrieval.inject_into_user_content = lambda msg, _block=None, **_: msg
async def fake_budget_guard(*args, **kwargs):
    return None
async def fake_budget_record(*args, **kwargs):
    return None
ai_budget.guard_chat_ai_call = fake_budget_guard
ai_budget.record_ai_usage = fake_budget_record

import uvicorn
uvicorn.run("server:app", host="127.0.0.1", port={port}, log_level="warning")
    """.format(
        wrapper_dir=repr(str(wrapper_dir)),
        mongo_url=repr(MONGO_URL),
        test_db=repr(TEST_DB),
        backend_dir=repr(BACKEND_DIR),
        port=port,
    )
    (wrapper_dir / "server_wrapper.py").write_text(wrapper_main)
    return str(wrapper_dir / "server_wrapper.py")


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
    db.trust_units_settings.insert_one({
        "trust_id": trust_id,
        "total_authorized_units": 100,
        "allow_fractional": False,
        "allocation_mode": "percentage",
        "unit_label": "Unit",
        "created_at": "2026-11-30T00:00:00+00:00",
    })
    return uid, email, password, trust_id, db


@pytest.fixture(scope="module")
def live():
    if not _mongo_available():
        pytest.skip("local MongoDB unavailable — stream action card test needs a live db", allow_module_level=False)
        return

    port = _free_port()
    base = f"http://127.0.0.1:{port}"

    uid, email, password, trust_id, db = _drop_and_seed()

    tmpdir = tempfile.mkdtemp(prefix="stream_action_card_")
    wrapper = _write_server_wrapper(tmpdir, port)
    env = {**os.environ, "MONGO_URL": MONGO_URL, "DB_NAME": TEST_DB,
           "JWT_SECRET": os.environ.get("JWT_SECRET", "stream-action-card-test-secret")}

    proc = subprocess.Popen(
        [sys.executable, wrapper],
        cwd=BACKEND_DIR,
        env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    try:
        _wait_healthy(base)
        yield base, uid, email, password, trust_id, db
        MongoClient(MONGO_URL).drop_database(TEST_DB)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


@pytest.fixture(scope="module")
def auth(live):
    base, _uid, email, password, _trust_id, _db = live
    r = requests.post(f"{base}/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:300]}"
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def seeded(live):
    base, _uid, _email, _password, trust_id, db = live
    return trust_id, db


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


def test_stream_chat_done_carries_add_beneficiary_action_card(live, auth, seeded):
    """
    The streaming /api/ai/chat/stream endpoint must include the add-beneficiary
    action card in the 'done' event so the frontend renders it.
    """
    base = live[0]
    headers = auth
    trust_id, db = seeded

    with requests.Session() as s:
        s.headers.update(headers)
        s.headers.update({"Content-Type": "application/json"})
        r = s.post(
            f"{base}/api/ai/chat/stream",
            json={"message": "Add Maya Addison as a beneficiary", "trust_id": trust_id},
            stream=True,
            timeout=30,
        )
        r.raise_for_status()
        sse_text = r.content.decode("utf-8")

    events = _parse_sse(sse_text)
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

    conv = db.chat_conversations.find_one({"trust_id": trust_id}, sort=[("updated_at", -1)])
    assert conv is not None
    assistant_msgs = [m for m in conv.get("messages", []) if m.get("role") == "assistant"]
    assert assistant_msgs, "assistant message should be persisted"
    persisted_card = assistant_msgs[-1].get("action_card")
    assert persisted_card is not None, "action card should be persisted in DB"
    assert persisted_card["type"] == "beneficiary_preview"
    assert persisted_card["data"]["name"] == "Maya Addison"
