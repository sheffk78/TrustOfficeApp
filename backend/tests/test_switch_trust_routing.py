"""
switch_trust routing regression (2026-12-27).

Bug being pinned: "Switch me over to my other trust" was classified
`change_settings` and rendered a `settings_update_preview` card whose fields are
{field, value}. That card carries no trust target, so it could never perform the
switch — while the reply said "I'll switch you over". Two separate defects made
that possible:

  1. `switch_trust` was in chat_service.SAFE_INTENTS but absent from the
     classifier vocabulary (prompts/intent_classifier.md), so the classifier
     could not emit it and collapsed the request into `change_settings`.
  2. Even with the intent emitted, `generate_action_card` returns None for
     requires_write=False (switch_trust is read-only), so no card reached the
     member. The route now builds the switch card deterministically from the
     real trust roster.

This module pins (2) at the route level — the half a unit test can hold — using
the proven subprocess + fake-AI pattern from test_chat_stream_action_card.py so
no API keys are needed. The classifier vocabulary half (1) is asserted directly.

Three rosters are exercised because the correct behaviour differs:
  one other trust  -> a switch_trust card naming it, with a real target id
  two other trusts -> NO card, a clarifying question instead (never guess)
  no other trust   -> NO card, and it must not claim it switched anything
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest
import requests
from pymongo import MongoClient

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("JWT_SECRET", "switch-trust-test-secret")

BACKEND_DIR = str(Path(__file__).resolve().parent.parent)
sys.path.insert(0, BACKEND_DIR)

MONGO_URL = os.environ["MONGO_URL"]
TEST_DB = "trustoffice_switch_trust_live"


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


WRAPPER_TMPL = '''\
import os, sys
wrapper_dir = {wrapper_dir!r}
sys.path.insert(0, wrapper_dir)
os.environ["MONGO_URL"] = {mongo_url!r}
os.environ["DB_NAME"] = {test_db!r}
os.environ["JWT_SECRET"] = os.environ.get("JWT_SECRET", "switch-trust-test-secret")
os.environ["RATE_LIMIT_DISABLED"] = "1"
os.environ["MAILERCLOUD_API_KEY"] = ""
os.environ["POSTMARK_SERVER_TOKEN"] = ""
os.environ["CORS_ORIGINS"] = "http://localhost:3000"
os.environ["OPENROUTER_API_KEY"] = ""
os.environ["OLLAMA_HOST"] = "http://localhost:1"

backend_dir = {backend_dir!r}
sys.path.insert(0, backend_dir)

import server  # noqa
import chat_service
import routers.chat as chat_router
import trust_retrieval
import ai_budget

# The classifier is forced to emit switch_trust: this test pins the ROUTE
# behaviour once the intent arrives, not the model's judgement. The vocabulary
# half is asserted separately without needing a model.
async def fake_classify_intent(_msg, _client):
    return {{"intent": "switch_trust", "entities": {{}}}}

async def fake_build_trust_context(_user_id, _trust_id, intent=None):
    return {{"trust": {{"name": "Active Trust"}}, "health_score": {{"total": 80}},
             "upcoming_deadlines": [], "pending_items": [], "beneficiaries": []}}

async def fake_generate_response_stream(*args, **kwargs):
    # Must never be reached: switch_trust is answered deterministically.
    yield "LLM PATH WAS TAKEN — switch_trust did not short-circuit"
    raise AssertionError("switch_trust must not fall through to the LLM")

async def fake_generate_action_card(*args, **kwargs):
    return None

def fake_build_citation_notes(_ctx, _intent, **kw):
    return (None, None)

def fake_apply_capability_guard(*args, **kwargs):
    return (args[0] if args else "", False)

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

async def fake_retrieve_for_message(*a, **k):
    return ""
trust_retrieval.retrieve_for_message = fake_retrieve_for_message
trust_retrieval.inject_into_user_content = lambda msg, _b=None, **_: msg

async def fake_budget_guard(*a, **k):
    return None
async def fake_budget_record(*a, **k):
    return None
ai_budget.guard_chat_ai_call = fake_budget_guard
ai_budget.record_ai_usage = fake_budget_record

import uvicorn
uvicorn.run("server:app", host="127.0.0.1", port={port}, log_level="warning")
'''


def _write_wrapper(tmpdir: str, port: int) -> str:
    p = Path(tmpdir) / "server_wrapper.py"
    p.write_text(WRAPPER_TMPL.format(wrapper_dir=tmpdir, mongo_url=MONGO_URL,
                                     test_db=TEST_DB, backend_dir=BACKEND_DIR,
                                     port=port))
    return str(p)


def _wait_healthy(base: str, timeout: float = 45.0) -> None:
    import time
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(f"{base}/health", timeout=1).status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"server did not become healthy at {base}")


def _seed(*other_names):
    """Seed one user with an active trust plus N additional trusts."""
    client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
    client.drop_database(TEST_DB)
    db = client[TEST_DB]

    from dependencies import hash_password as get_password_hash

    uid = f"user_{uuid.uuid4().hex[:10]}"
    email = f"switch-{uuid.uuid4().hex[:8]}@example.com"
    password = "SwitchTrust#2026"
    trust_id = f"trust_{uuid.uuid4().hex[:10]}"

    db.users.insert_one({
        "user_id": uid, "email": email, "name": "Switch Test",
        "password_hash": get_password_hash(password), "is_admin": False,
        "created_at": "2026-12-27T00:00:00+00:00",
    })
    db.subscriptions.insert_one({
        "user_id": uid, "plan_type": "trustee", "status": "active",
        "current_period_end": "2027-11-30T00:00:00+00:00",
        "is_legacy_price": False,
    })
    db.trusts.insert_one({
        "trust_id": trust_id, "user_id": uid, "name": "Active Trust",
        "status": "active", "created_at": "2026-12-27T00:00:00+00:00",
    })
    others = []
    for name in other_names:
        tid = f"trust_{uuid.uuid4().hex[:10]}"
        db.trusts.insert_one({
            "trust_id": tid, "user_id": uid, "name": name,
            "status": "active", "created_at": "2026-12-27T00:00:00+00:00",
        })
        others.append((tid, name))
    return uid, email, password, trust_id, others, db


def _parse_sse(text: str):
    for raw in text.split("\n\n"):
        raw = raw.strip()
        if not raw:
            continue
        etype, parts = "message", []
        for line in raw.split("\n"):
            line = line.replace("\r", "")
            if line.startswith("event: "):
                etype = line[7:].strip()
            elif line.startswith("data: "):
                parts.append(line[6:])
        if parts:
            try:
                yield etype, json.loads("".join(parts))
            except json.JSONDecodeError:
                yield etype, "".join(parts)


def _run(base, headers, trust_id, message):
    with requests.Session() as s:
        s.headers.update(headers)
        s.headers.update({"Content-Type": "application/json"})
        r = s.post(f"{base}/api/ai/chat/stream",
                   json={"message": message, "trust_id": trust_id},
                   stream=True, timeout=60)
        r.raise_for_status()
        text = r.content.decode("utf-8")
    events = list(_parse_sse(text))
    done = next((d for t, d in events if t == "done"), {})
    tokens = "".join(d.get("text", "") for t, d in events
                     if t == "token" and isinstance(d, dict))
    return done, tokens


@pytest.fixture(scope="module")
def server():
    if not _mongo_available():
        pytest.skip("local MongoDB unavailable — switch_trust route test needs a live db")
    # Two extra trusts: exercises the ambiguous-roster path, and the single
    # alternative is still reachable by name in the named-match case.
    uid, email, password, trust_id, others, db = _seed(
        "Consolidation Probe ZZZ", "Beach House Trust")
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    tmpdir = tempfile.mkdtemp(prefix="switch_trust_")
    wrapper = _write_wrapper(tmpdir, port)
    env = {**os.environ, "MONGO_URL": MONGO_URL, "DB_NAME": TEST_DB,
           "JWT_SECRET": os.environ.get("JWT_SECRET", "switch-trust-test-secret")}
    proc = subprocess.Popen([sys.executable, wrapper], cwd=BACKEND_DIR, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        _wait_healthy(base)
        r = requests.post(f"{base}/api/auth/login",
                          json={"email": email, "password": password})
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:300]}"
        headers = {"Authorization": f"Bearer {r.json()['token']}"}
        yield base, headers, trust_id, others, db
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        MongoClient(MONGO_URL).drop_database(TEST_DB)


def test_switch_trust_named_target_emits_real_card(server):
    """Naming an existing trust must produce an actionable switch_trust card."""
    base, headers, trust_id, others, _db = server
    target_id, target_name = others[0]

    done, tokens = _run(base, headers, trust_id, f"Switch me to {target_name}.")
    card = done.get("action_card")

    assert "LLM PATH WAS TAKEN" not in tokens, (
        "switch_trust fell through to the LLM instead of answering deterministically")
    assert done.get("intent") == "switch_trust", done
    assert card is not None, (
        "naming a trust must produce a switch_trust card, not a settings card")
    assert card.get("type") == "switch_trust", card
    assert card["data"].get("target_trust_id") == target_id, card
    assert card["data"].get("target_trust_name") == target_name, card


def test_switch_trust_ambiguous_asks_and_does_not_guess(server):
    """Two candidate trusts and no name: ask, never pick one silently."""
    base, headers, trust_id, others, _db = server

    done, tokens = _run(base, headers, trust_id, "Switch me over to my other trust.")
    card = done.get("action_card")

    assert "LLM PATH WAS TAKEN" not in tokens
    assert card is None, (
        f"must not offer a switch card when the target is ambiguous: {card}")
    low = tokens.lower()
    # It must surface the actual choices, and must not claim a switch happened.
    for _tid, name in others:
        assert name.lower() in low, f"reply should name the option {name!r}: {tokens}"
    assert "which one" in low or "which trust" in low, (
        f"ambiguous roster should prompt a choice: {tokens}")
    for bad in ("i switched", "i've switched", "now working in"):
        assert bad not in low, f"claimed a switch that did not happen: {bad}"


def test_switch_trust_with_no_alternative_explains_no_card(server):
    """A single-trust account must get a clear explanation, not a dead card."""
    base, headers, _trust_id, _others, _db = server
    # Point at a trust the user does not have siblings for by using a fresh
    # single-trust user against the same server.
    client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
    db = client[TEST_DB]
    from dependencies import hash_password as get_password_hash
    uid = f"user_{uuid.uuid4().hex[:10]}"
    email = f"single-{uuid.uuid4().hex[:8]}@example.com"
    password = "SingleTrust#2026"
    tid = f"trust_{uuid.uuid4().hex[:10]}"
    db.users.insert_one({"user_id": uid, "email": email, "name": "Single",
                         "password_hash": get_password_hash(password),
                         "is_admin": False,
                         "created_at": "2026-12-27T00:00:00+00:00"})
    db.subscriptions.insert_one({"user_id": uid, "plan_type": "trustee",
                                 "status": "active",
                                 "current_period_end": "2027-11-30T00:00:00+00:00",
                                 "is_legacy_price": False})
    db.trusts.insert_one({"trust_id": tid, "user_id": uid, "name": "Only Trust",
                          "status": "active",
                          "created_at": "2026-12-27T00:00:00+00:00"})

    r = requests.post(f"{base}/api/auth/login",
                      json={"email": email, "password": password})
    assert r.status_code == 200, r.text[:300]
    h = {"Authorization": f"Bearer {r.json()['token']}"}

    done, tokens = _run(base, h, tid, "Switch me to my other trust.")
    assert done.get("action_card") in (None, {}), done.get("action_card")
    low = tokens.lower()
    assert "only have one trust" in low or "only one trust" in low, tokens


def test_classifier_vocabulary_includes_switch_trust():
    """The classifier prompt must offer switch_trust, or it can never emit it.

    This is the root-cause half of the bug: the intent existed in SAFE_INTENTS
    and had a real handler, but was missing from the vocabulary the model reads,
    so "switch me to my other trust" became change_settings.
    """
    prompt = Path(BACKEND_DIR, "prompts", "intent_classifier.md").read_text()
    assert "`switch_trust`" in prompt, (
        "switch_trust missing from classifier vocabulary — the model cannot "
        "emit an intent it is never told exists")
    # And it must be distinguishable from the intent it used to collapse into.
    assert "change_settings" in prompt
    low = prompt.lower()
    assert "which trust" in low or "which one" in low, (
        "vocabulary should tell the model a switch changes WHICH trust, not a field")
