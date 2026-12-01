#!/usr/bin/env python3
"""
Wave 1 execution-integrity: ledger/idempotency exercised through a live server.

Full-suite-safe (lesson 2026-12-01): TestClient context managers in the same
pytest process exhaust the asyncio event loop on Python 3.14 (see note at the
bottom of test_chat_stream_action_card.py) — the FIRST TestClient user wins and
every later one fails. This module therefore runs uvicorn as a SUBPROCESS and
speaks HTTP (pattern proven by test_qa_trust_profile_save_readback.py):
one server per module, real login, pymongo assertions, no in-process app.

Pure contracts (dry-run shape, tool-schema, capability guard) live in
test_wave1_action_contracts.py with no app/DB/loop involvement.
"""
import os
import sys
import time
import uuid
import socket
import subprocess

import pytest
import requests
from pymongo import MongoClient

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("JWT_SECRET", "wave1-ledger-test-secret")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

MONGO_URL = os.environ["MONGO_URL"]
TEST_DB = "trustoffice_wave1_ledger_live"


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


@pytest.fixture(scope="module")
def live():
    if not _mongo_available():
        pytest.skip("local MongoDB unavailable — ledger tests need a live db", allow_module_level=False)
        return

    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "MONGO_URL": MONGO_URL,
        "DB_NAME": TEST_DB,
        "JWT_SECRET": os.environ.get("JWT_SECRET", "wave1-ledger-test-secret"),
        "RATE_LIMIT_DISABLED": "1",
        "MAILERCLOUD_API_KEY": "",
        "POSTMARK_SERVER_TOKEN": "",
        "TIDYCAL_API_TOKEN": "",
        "CORS_ORIGINS": "http://localhost:3000",
    }
    proc = subprocess.Popen(
        [os.path.join(os.path.dirname(__file__), "..", ".venv-test", "bin", "uvicorn"),
         "server:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."),
        env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    try:
        _wait_healthy(base)
        client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
        client.drop_database(TEST_DB)
        yield base
        client.drop_database(TEST_DB)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)


@pytest.fixture(scope="module")
def seeded(live):
    """Seed user/subscription/trust; idempotent for the module."""
    db = MongoClient(MONGO_URL)[TEST_DB]
    from dependencies import hash_password as get_password_hash

    now = "2026-11-30T00:00:00+00:00"
    db.users.replace_one({"user_id": UID}, {
        "user_id": UID, "email": EMAIL, "name": "Wave 1 Test",
        "password_hash": get_password_hash(PASSWORD), "is_admin": False,
        "created_at": now,
    }, upsert=True)
    db.subscriptions.replace_one({"user_id": UID}, {
        "user_id": UID, "plan_type": "trustee", "status": "active",
        "current_period_end": "2027-11-30T00:00:00+00:00", "is_legacy_price": False,
    }, upsert=True)
    db.trusts.replace_one({"trust_id": TRUST}, {
        "trust_id": TRUST, "user_id": UID, "name": "Wave 1 Trust",
        "status": "active", "created_at": now,
    }, upsert=True)
    return db


UID = f"user_{uuid.uuid4().hex[:10]}"
EMAIL = f"wave1-{uuid.uuid4().hex[:8]}@example.com"
PASSWORD = "Wave1Test#2026"
TRUST = f"trust_{uuid.uuid4().hex[:10]}"


@pytest.fixture(scope="module")
def auth(live):
    r = requests.post(f"{live}/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 200, f"login failed: {r.status_code} {r.text[:300]}"
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_ledger_approve_readback_replay_no_duplicate(live, seeded, auth):
    """Wave 1 gate: approve -> record exists -> read-back -> replay -> no duplicate."""
    db = seeded
    headers = auth
    conv_id = f"conv_{uuid.uuid4().hex[:10]}"
    card = {
        "type": "beneficiary_preview",
        "data": {
            "name": "Ledger Beneficiary", "email": "lb@example.com",
            "allocation_pct": 10, "phone": "5550002222",
        },
        "confirmation_status": "pending",
        "conversation_id": conv_id,
        "assistant_message_id": None,
    }
    db.chat_conversations.insert_one({
        "conversation_id": conv_id, "user_id": UID, "trust_id": TRUST,
        "created_at": "2026-11-30T00:00:00+00:00",
        "messages": [
            {"role": "user", "content": "add beneficiary"},
            {"role": "assistant", "content": "Here is the card.", "action_card": card},
        ],
    })

    r = requests.post(f"{live}/api/ai/chat/actions/{conv_id}/1/confirm",
                      json={"action": "approve"}, headers=headers, timeout=30)
    assert r.status_code == 200, f"first approve failed: {r.status_code} {r.text[:300]}"
    ex = r.json()["execution_result"]
    assert ex.get("success") is True, f"first approve not successful: {str(ex)[:300]}"
    first_id = ex.get("record_id")

    # Record actually persisted (wave-1 read-back): create-beneficiary writes a
    # unit-certificate record (action_layer.py:554), not a beneficiaries doc.
    assert db.trust_unit_certificates.find_one(
        {"certificate_id": first_id}
    ), (
        f"approved record not found in trust_unit_certificates: {first_id}"
        f" / collections={str(db.list_collection_names())[:200]}"
    )

    r2 = requests.post(f"{live}/api/ai/chat/actions/{conv_id}/1/confirm",
                       json={"action": "approve"}, headers=headers, timeout=30)
    assert r2.status_code == 200, f"replay approve failed: {r2.status_code} {r2.text[:300]}"
    ex2 = r2.json()["execution_result"]

    # Replay must return the stored result — no second execution.
    assert ex2.get("replay") is True, f"replay flag missing: {str(ex2)[:300]}"
    assert ex2.get("record_id") == first_id, (
        f"replay produced a different record: {ex2.get('record_id')} != {first_id}"
    )

    # Exactly one ledger row for the executed action.
    ledger = db.action_executions.find_one({"conversation_id": conv_id, "status": "completed"})
    assert ledger is not None, "no completed ledger row after successful approve"
    key = ledger.get("idempotency_key")
    assert key, f"ledger row missing idempotency_key: {str(ledger)[:200]}"
    assert db.action_executions.count_documents({"idempotency_key": key}) == 1, (
        "duplicate ledger rows for one idempotency key"
    )
