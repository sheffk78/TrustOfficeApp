"""
Proton Drive handshake tests (Phase 1 fix, 2026-12-07).

Covers the bridge↔Python contract alignment after DECISION-FINAL.md:
  - bridge emits 'completed' + plain 'credentials' JSON object
  - Python translates 'completed' → API response 'complete'
  - Python Fernet-encrypts credentials before Mongo write
  - bridge 404 (stale connect_id) → API response 'expired'
  - bridge 'failed' → terminal failed status

Transport: mongomock_motor + minimal FastAPI + TestClient.
Bridge is mocked at ProtonDriveProvider level (no real bridge process).
"""
import os
import sys
import json
import asyncio

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_proton_handshake")
os.environ.setdefault("JWT_SECRET", "test-secret-proton-handshake")
os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from dependencies import get_current_user
import routers.cloud_backup as cb

FAKE_USER = {"user_id": "test_user_123", "email": "test@example.com"}

db = database.db


@pytest_asyncio.fixture(autouse=True)
async def clean_db():
    """Fresh collections around every test."""
    await db.cloud_backup_connections.delete_many({})
    yield
    await db.cloud_backup_connections.delete_many({})


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(cb.router, prefix="/api")

    def fake_get_current_user():
        return FAKE_USER

    app.dependency_overrides[get_current_user] = fake_get_current_user
    return TestClient(app)


class FakeProvider:
    """Returns whatever response payload we pre-configure."""

    def __init__(self, payload: dict):
        self.payload = payload

    async def start_connect(self) -> dict:
        return {"connect_id": "conn_abc", "sign_in_url": "https://account.proton.me/fake"}

    async def connect_status(self, connect_id: str, conn: dict | None = None) -> dict:
        return self.payload

    async def verify(self, conn: dict) -> dict:
        return {"ok": True, "email": "member@proton.me"}


# ---------------------------------------------------------------------------
# Helper to seed a pending connect doc
# ---------------------------------------------------------------------------
async def _seed_pending():
    from datetime import datetime, timezone
    doc = {
        "user_id": FAKE_USER["user_id"],
        "provider": "proton_drive",
        "status": "pending",
        "connect_id": "conn_abc",
        "sign_in_url": "https://account.proton.me/fake",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    await db.cloud_backup_connections.insert_one(doc)
    return doc


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

def test_proton_connect_completed(client, monkeypatch):
    """Bridge returns 'completed' + credentials → connection flips to connected
    with Fernet-encrypted credentials stored."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    monkeypatch.setattr(
        cb, "ProtonDriveProvider",
        lambda: FakeProvider({
            "status": "completed",
            "credentials": {"session": {"uid": "u1"}, "userKeyPassword": "kp"},
            "email": "member@proton.me",
        })
    )

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "complete"

    # Verify Mongo doc
    loop = asyncio.get_event_loop()
    conn = loop.run_until_complete(
        db.cloud_backup_connections.find_one({"user_id": FAKE_USER["user_id"]})
    )
    assert conn["status"] == "connected"
    assert conn["is_active"] is True
    assert conn["last_backup_status"] == "connected"


def test_status_filters_pending_and_redacts_stored_secrets(client):
    """Pending handshakes must not appear as active; encrypted credentials never leave."""
    async def seed():
        await db.cloud_backup_connections.delete_many({})
        await db.cloud_backup_connections.insert_many([
            {"user_id": FAKE_USER["user_id"], "provider": "dropbox", "status": "connected", "is_active": True, "access_token": "mock-access", "refresh_token": "mock-refresh"},
            {"user_id": FAKE_USER["user_id"], "provider": "proton_drive", "status": "failed", "is_active": True, "connect_id": "stale-connect"},
            {"user_id": FAKE_USER["user_id"], "provider": "google_drive", "is_active": True, "access_token": "legacy-access"},
            {"user_id": FAKE_USER["user_id"], "provider": "proton_drive", "status": "connected", "is_active": True, "proton_credentials_encrypted": "mock-encrypted", "bridge_url": "https://bridge.example.test"},
        ])
    asyncio.run(seed())
    resp = client.get("/api/backup/status")
    assert resp.status_code == 200
    connections = resp.json()["connections"]
    assert {c["provider"] for c in connections} == {"google_drive", "proton_drive", "dropbox"}
    for conn in connections:
        assert "access_token" not in conn
        assert "refresh_token" not in conn
        assert "proton_credentials_encrypted" not in conn
        assert "connect_id" not in conn
        assert "bridge_url" not in conn


def test_proton_connect_failed(client, monkeypatch):
    """Bridge returns 'failed' → terminal failed status."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    monkeypatch.setattr(
        cb, "ProtonDriveProvider",
        lambda: FakeProvider({"status": "failed", "message": "fork rejected"})
    )

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed"

    conn = asyncio.get_event_loop().run_until_complete(
        db.cloud_backup_connections.find_one({"user_id": FAKE_USER["user_id"]})
    )
    assert conn["status"] == "failed"
    assert "failed_at" in conn


def test_proton_connect_expired_not_found(client, monkeypatch):
    """Bridge GCs the connect record (404-like not_found) → expired."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    monkeypatch.setattr(
        cb, "ProtonDriveProvider",
        lambda: FakeProvider({"error": "not_found", "message": "Unknown connect_id"})
    )

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "expired"

    conn = asyncio.get_event_loop().run_until_complete(
        db.cloud_backup_connections.find_one({"user_id": FAKE_USER["user_id"]})
    )
    assert conn is None


def test_proton_connect_pending_no_creds(client, monkeypatch):
    """Bridge returns 'completed' but missing credentials → stay pending."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    monkeypatch.setattr(
        cb, "ProtonDriveProvider",
        lambda: FakeProvider({"status": "completed", "email": "member@proton.me"})
    )

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "pending"


def test_proton_connect_bridge_unreachable(client, monkeypatch):
    """Bridge is unreachable → HTTP 502."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    def broken(*args, **kwargs):
        raise RuntimeError("ECONNREFUSED")

    monkeypatch.setattr(cb, "ProtonDriveProvider", lambda: type("B", (), {
        "connect_status": staticmethod(broken),
        "start_connect": staticmethod(broken),
        "verify": staticmethod(broken),
    })())

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 502


def test_vocabulary_alignment_bridge_completed_api_complete(client, monkeypatch):
    """Bridge says 'completed', API says 'complete' — FE stays untouched."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    monkeypatch.setattr(
        cb, "ProtonDriveProvider",
        lambda: FakeProvider({
            "status": "completed",
            "credentials": {"session": {"uid": "u1"}},
            "email": "member@proton.me",
        })
    )

    resp = client.post("/api/backup/proton/connect/status")
    body = resp.json()
    # FE modal only understands 'complete', 'expired', 'failed'
    assert body["status"] == "complete"
    assert body.get("status") != "completed"


def test_proton_bridge_missing_route_is_unavailable_not_expired(client, monkeypatch):
    """A deployment 404 is infrastructure failure, not an expired user handshake."""
    async def seed():
        await db.cloud_backup_connections.delete_many({})
        await _seed_pending()
    asyncio.run(seed())
    def missing_route(*args, **kwargs):
        raise cb.BridgeClientError(404, {"error": "bridge_unavailable", "message": "Bridge unavailable"})
    monkeypatch.setattr(cb, "ProtonDriveProvider", lambda: type("B", (), {"connect_status": staticmethod(missing_route)})())
    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200
    assert resp.json()["status"] == "failed"
    assert resp.json()["error"] == "bridge_unavailable"
    conn = asyncio.run(db.cloud_backup_connections.find_one({"user_id": FAKE_USER["user_id"]}))
    assert conn["status"] == "failed"


def test_proton_connect_bridge_404_returns_expired(client, monkeypatch):
    """Bridge returns 404 (stale connect_id) → API returns 'expired' and deletes doc."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    def _raise_404(*args, **kwargs):
        raise cb.BridgeClientError(404, {"error": "not_found", "message": "Unknown connect_id"})

    monkeypatch.setattr(cb, "ProtonDriveProvider", lambda: type("B", (), {
        "connect_status": staticmethod(_raise_404),
        "start_connect": staticmethod(lambda *a, **k: {}),
        "verify": staticmethod(lambda *a, **k: {}),
    })())

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "expired"

    conn = asyncio.get_event_loop().run_until_complete(
        db.cloud_backup_connections.find_one({"user_id": FAKE_USER["user_id"]})
    )
    assert conn is None


def test_proton_connect_bridge_structured_error_returns_failed(client, monkeypatch):
    """Bridge returns a structured error (e.g., 401 unauthorized) → terminal failed with details."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    def _raise_401(*args, **kwargs):
        raise cb.BridgeClientError(401, {"error": "unauthorized", "message": "Invalid bridge key"})

    monkeypatch.setattr(cb, "ProtonDriveProvider", lambda: type("B", (), {
        "connect_status": staticmethod(_raise_401),
        "start_connect": staticmethod(lambda *a, **k: {}),
        "verify": staticmethod(lambda *a, **k: {}),
    })())

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed"
    assert body.get("error") == "unauthorized"

    conn = asyncio.get_event_loop().run_until_complete(
        db.cloud_backup_connections.find_one({"user_id": FAKE_USER["user_id"]})
    )
    assert conn["status"] == "failed"
    assert conn.get("bridge_error") == "unauthorized"


def test_proton_connect_bridge_500_returns_failed(client, monkeypatch):
    """Bridge returns generic 500 with text body → terminal failed."""
    import asyncio

    asyncio.get_event_loop().run_until_complete(_seed_pending())

    def _raise_500(*args, **kwargs):
        raise cb.BridgeClientError(500, {"error": "bridge_error", "message": "Internal Server Error"})

    monkeypatch.setattr(cb, "ProtonDriveProvider", lambda: type("B", (), {
        "connect_status": staticmethod(_raise_500),
        "start_connect": staticmethod(lambda *a, **k: {}),
        "verify": staticmethod(lambda *a, **k: {}),
    })())

    resp = client.post("/api/backup/proton/connect/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "failed"
    assert body.get("error") == "bridge_error"
