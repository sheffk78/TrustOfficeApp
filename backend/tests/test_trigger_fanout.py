"""
Manual backup trigger fan-out tests (2026-12-08).

Before: trigger_backup used find_one -> backed up to ONE arbitrary active
connection while the Sunday scheduler pushed to every connection. After:
manual trigger fans out to ALL active connections with per-provider isolation
(one provider's failure never blocks the others).
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_trigger_fanout")
os.environ.setdefault("JWT_SECRET", "test-secret-trigger-fanout-32b-padding")
os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from dependencies import get_current_user
import routers.cloud_backup as cb

UID = "test_user_fanout"

app = FastAPI()
app.include_router(cb.router, prefix="/api")
app.dependency_overrides[get_current_user] = lambda: {"user_id": UID, "email": "f@t.io"}
client = TestClient(app)

db = database.db

CALLS = []


@pytest.fixture(autouse=True)
def _setup_conns():
    CALLS.clear()
    asyncio.run(db.cloud_backup_connections.delete_many({}))
    for p in ("dropbox", "google_drive", "onedrive"):
        asyncio.run(db.cloud_backup_connections.insert_one(
            {"user_id": UID, "provider": p, "is_active": True,
             "access_token": "tok-" + p, "refresh_token": "rtok-" + p}
        ))
    async def fake_backup(user_id, conn):
        CALLS.append(conn["provider"])
        if conn["provider"] == "onedrive":
            raise RuntimeError("graph exploded")
        return {"backed_up": 2, "failed": 0, "status": "success", "provider": conn["provider"]}
    cb.backup_user_vault = fake_backup
    yield
    asyncio.run(db.cloud_backup_connections.delete_many({}))
    CALLS.clear()


def test_trigger_fans_out_to_all_active_connections():
    r = client.post("/api/backup/trigger")
    assert r.status_code == 200
    body = r.json()
    assert sorted(CALLS) == ["dropbox", "google_drive", "onedrive"]
    assert body["message"] == "Backup complete for 2/3 provider(s); other providers need attention"
    assert body["success"] is False
    assert body["result"]["onedrive"]["status"] == "failed"
    assert "graph exploded" not in body["result"]["onedrive"]["error"]
    assert "error" in body["result"]["onedrive"]
    assert body["result"]["dropbox"]["backed_up"] == 2


def test_trigger_isolated_failure_does_not_block_others():
    r = client.post("/api/backup/trigger")
    # onedrive raised AFTER dropbox + google_drive already ran successfully
    assert r.status_code == 200
    assert set(CALLS[:-1]) == {"dropbox", "google_drive"}


def test_trigger_with_no_connections_returns_400():
    asyncio.run(db.cloud_backup_connections.delete_many({}))
    r = client.post("/api/backup/trigger")
    assert r.status_code == 400
    assert "No active" in r.json()["detail"]


def test_single_provider_still_works():
    asyncio.run(db.cloud_backup_connections.delete_many({}))
    asyncio.run(db.cloud_backup_connections.insert_one(
        {"user_id": UID, "provider": "dropbox", "is_active": True,
         "access_token": "tok", "refresh_token": "rtok"}
    ))
    r = client.post("/api/backup/trigger")
    assert r.status_code == 200
    assert r.json()["message"] == "Backup complete to all 1 provider(s)"
    assert r.json()["result"]["dropbox"]["backed_up"] == 2
