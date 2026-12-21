"""Synthetic OAuth credential storage and offline migration tests.

No live database, provider, OAuth, upload, .env, or customer data is used.
"""
import asyncio
import copy
import importlib.util
import json
import os
import sys
import types
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

os.environ["JWT_SECRET"] = "synthetic-oauth-credential-tests-only"
os.environ["CREDENTIAL_ENCRYPTION_KEY"] = ""

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from dependencies import get_current_user
from migrations import encrypt_oauth_credentials as migration

migrate_oauth_credentials = migration.migrate_oauth_credentials
# Load only this router: routers/__init__.py eagerly imports unrelated email,
# billing, and 2FA integrations that are not dependencies of these tests.
#
# CLEANUP CONTRACT (2026-12-21): this stub MUST NOT outlive the module. pytest
# imports every test file into ONE process, and a bare types.ModuleType("routers")
# left in sys.modules stops submodule attribute-binding -- every later-alphabet
# suite then died at setup with `module 'routers' has no attribute 'trusts'`
# (382 of the 560 full-suite setup errors in CI run 50866005569). Snapshot first.
_saved_routers_modules = {
    _k: sys.modules.get(_k) for _k in ("routers", "routers.cloud_backup")
}
package = types.ModuleType("routers")
package.__path__ = [os.path.join(os.path.dirname(__file__), "..", "routers")]
sys.modules["routers"] = package
spec = importlib.util.spec_from_file_location(
    "routers.cloud_backup",
    os.path.join(os.path.dirname(__file__), "..", "routers", "cloud_backup.py"),
)
cloud_backup = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = cloud_backup
spec.loader.exec_module(cloud_backup)

# Restore the real routers package so every later test module imports cleanly.
for _k, _v in _saved_routers_modules.items():
    if _v is None:
        sys.modules.pop(_k, None)
    else:
        sys.modules[_k] = _v
del _saved_routers_modules
from services.backup_providers import DropboxProvider
from services.oauth_credentials import (
    ENCRYPTED_FIELDS,
    decrypt_oauth_credential,
    oauth_credential_update,
)

UID = "synthetic-oauth-user"
USER = {"user_id": UID, "email": "synthetic@example.invalid"}


@pytest.fixture(autouse=True)
def clean_fake_db():
    asyncio.run(database.db.cloud_backup_connections.delete_many({}))
    yield
    asyncio.run(database.db.cloud_backup_connections.delete_many({}))


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(cloud_backup.router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: USER
    return TestClient(app)


def encrypted_connection(provider, access, refresh, **extra):
    conn = {"provider": provider, **extra}
    update = oauth_credential_update(access, refresh)
    conn.update(update["$set"])
    return conn


def assert_no_plaintext_storage(conn):
    assert "access_token" not in conn
    assert "refresh_token" not in conn
    assert conn["oauth_credentials_version"] == 1
    assert set(ENCRYPTED_FIELDS.values()).issubset(conn)


def test_synthetic_roundtrip_and_no_plaintext_storage():
    conn = encrypted_connection("google_drive", "synthetic-access", "synthetic-refresh")
    assert_no_plaintext_storage(conn)
    for field, expected in (
        ("access_token", "synthetic-access"),
        ("refresh_token", "synthetic-refresh"),
    ):
        ciphertext = conn[ENCRYPTED_FIELDS[field]]
        assert expected not in ciphertext
        assert decrypt_oauth_credential(conn, field) == expected


def test_reconnect_preserves_ciphertext_over_stale_legacy_refresh():
    existing = encrypted_connection("dropbox", "current-access", "current-refresh")
    existing["refresh_token"] = "stale-refresh"
    update = oauth_credential_update("new-access", existing=existing)
    assert ENCRYPTED_FIELDS["refresh_token"] not in update["$set"]
    assert update["$unset"]["refresh_token"] == ""
    assert update["$unset"]["refresh_token"] == ""
    assert decrypt_oauth_credential(existing, "refresh_token") == "current-refresh"


@pytest.mark.asyncio
async def test_refresh_database_failure_does_not_remove_legacy_tokens(monkeypatch):
    monkeypatch.setenv("DROPBOX_CLIENT_ID", "synthetic-client")
    monkeypatch.setenv("DROPBOX_CLIENT_SECRET", "synthetic-secret")
    class HTTP:
        def __call__(self, *args, **kwargs):
            import httpx
            response = httpx.Response(
                200, json={"access_token": "new-access", "expires_in": 3600},
                request=httpx.Request("POST", "https://provider.invalid/token"),
            )
            class Client:
                async def __aenter__(self): return self
                async def __aexit__(self, *args): return False
                async def request(self, *args, **kwargs): return response
            return Client()
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", HTTP())
    async def fail_write(*args): raise RuntimeError("synthetic database failure")
    class Connections:
        update_one = fail_write
    monkeypatch.setattr(database.db, "cloud_backup_connections", Connections())
    conn = {
        "_id": "failed-write", "refresh_token": "keep-refresh",
        "token_expires_at": "2000-01-01T00:00:00+00:00",
    }
    with pytest.raises(RuntimeError, match="synthetic database failure"):
        await DropboxProvider().refresh_token_if_needed(conn)
    assert conn["refresh_token"] == "keep-refresh"
    assert ENCRYPTED_FIELDS["refresh_token"] not in conn


def test_legacy_fallback_and_tamper_fail_closed(monkeypatch):
    legacy = {"access_token": "legacy-access", "refresh_token": "legacy-refresh"}
    assert decrypt_oauth_credential(legacy, "access_token") == "legacy-access"
    conn = encrypted_connection("dropbox", "access", "refresh")
    conn[ENCRYPTED_FIELDS["access_token"]] = "tampered"
    with pytest.raises(ValueError):
        decrypt_oauth_credential(conn, "access_token")
    conn = encrypted_connection("dropbox", "access", "refresh")
    monkeypatch.setenv("JWT_SECRET", "wrong-synthetic-key")
    with pytest.raises(ValueError):
        decrypt_oauth_credential(conn, "access_token")


def test_status_excludes_plaintext_ciphertext_and_internal_fields(client):
    conn = encrypted_connection(
        "google_drive", "status-access", "status-refresh",
        user_id=UID, is_active=True, status="connected",
        proton_credentials_encrypted="synthetic-proton-ciphertext",
        bridge_url="https://bridge.invalid", connect_id="internal-connect",
        future_secret_field="must-not-leak",
    )
    conn["access_token"] = "leftover-plaintext"
    asyncio.run(database.db.cloud_backup_connections.insert_one(conn))
    response = client.get("/api/backup/status")
    assert response.status_code == 200
    returned = response.json()["connections"][0]
    assert returned["provider"] == "google_drive"
    assert returned["oauth_credentials_version"] == 1
    forbidden = {
        "access_token", "refresh_token", *ENCRYPTED_FIELDS.values(),
        "proton_credentials_encrypted", "bridge_url", "connect_id",
        "future_secret_field",
    }
    assert forbidden.isdisjoint(returned)
    for value in (
        "status-access", "status-refresh", "leftover-plaintext",
        "synthetic-proton-ciphertext", "must-not-leak",
    ):
        assert value not in response.text


@pytest.mark.parametrize("provider", ["google_drive", "dropbox", "onedrive"])
def test_refresh_roundtrip_rotation_and_provider_isolation(monkeypatch, provider):
    env_prefix = {
        "google_drive": "GOOGLE", "dropbox": "DROPBOX", "onedrive": "MICROSOFT",
    }[provider]
    monkeypatch.setenv(f"{env_prefix}_CLIENT_ID", "synthetic-client")
    monkeypatch.setenv(f"{env_prefix}_CLIENT_SECRET", "synthetic-secret")
    stored = encrypted_connection(provider, f"old-{provider}", f"refresh-{provider}")
    stored.update({
        "_id": f"{provider}-id", "user_id": UID,
        "token_expires_at": "2000-01-01T00:00:00+00:00",
    })
    asyncio.run(database.db.cloud_backup_connections.insert_one(stored))

    class RefreshHTTP:
        def __init__(self):
            self.requests = []

        def __call__(self, *args, **kwargs):
            outer = self
            class Client:
                async def __aenter__(self): return self
                async def __aexit__(self, *args): return False
                async def request(self, method, url, data=None, **kwargs):
                    assert method == "POST"
                    outer.requests.append(data)
                    payload = {"access_token": f"new-{provider}", "expires_in": 3600}
                    if provider == "google_drive":
                        payload["refresh_token"] = "rotated-google-refresh"
                    text = json.dumps(payload)
                    import httpx
                    return httpx.Response(200, text=text, request=httpx.Request("POST", url))
            return Client()

    http = RefreshHTTP()
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    adapter = cloud_backup.get_provider(provider)
    token = asyncio.run(adapter.refresh_token_if_needed(dict(stored)))
    assert token == f"new-{provider}"
    assert http.requests[0]["refresh_token"] == f"refresh-{provider}"
    raw = asyncio.run(database.db.cloud_backup_connections.find_one({"_id": stored["_id"]}))
    assert_no_plaintext_storage(raw)
    assert decrypt_oauth_credential(raw, "access_token") == f"new-{provider}"
    expected_refresh = "rotated-google-refresh" if provider == "google_drive" else f"refresh-{provider}"
    assert decrypt_oauth_credential(raw, "refresh_token") == expected_refresh


@pytest.mark.parametrize("legacy_refresh", [False, True])
def test_reconnect_without_refresh_preserves_encrypted_refresh(monkeypatch, legacy_refresh):
    state = {"user_id": UID, "provider": "dropbox", "status": "connected", "is_active": True}
    if legacy_refresh:
        state["access_token"] = "legacy-access"
        state["refresh_token"] = "preserve-legacy-refresh"
    else:
        state.update(encrypted_connection("dropbox", "old-access", "preserve-encrypted-refresh"))
    asyncio.run(database.db.cloud_backup_connections.insert_one(state))

    class TokenResponse:
        status_code = 200
        def raise_for_status(self): pass
        def json(self):
            return {"access_token": "reconnected-access", "expires_in": 3600}

    class OAuthHTTP:
        def __init__(self, *args, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False
        async def post(self, url, **kwargs): return TokenResponse()

    monkeypatch.setattr(cloud_backup.httpx, "AsyncClient", OAuthHTTP)
    monkeypatch.setenv("DROPBOX_CLIENT_ID", "synthetic-client")
    monkeypatch.setenv("DROPBOX_CLIENT_SECRET", "synthetic-secret")
    monkeypatch.setattr(
        cloud_backup,
        "_verify_oauth_state",
        lambda _: {"user_id": UID, "provider": "dropbox"},
    )
    decrypt = AsyncMock(wraps=cloud_backup.decrypt_oauth_credential)
    monkeypatch.setattr(cloud_backup, "decrypt_oauth_credential", decrypt)
    import httpx
    request = httpx.Request("GET", "https://api.invalid/callback")
    result = asyncio.run(cloud_backup.oauth_callback("dropbox", request, "synthetic-code", "synthetic-state"))
    assert "backup_connected=true" in result.headers["location"]
    decrypt.assert_not_awaited()
    raw = asyncio.run(database.db.cloud_backup_connections.find_one({"user_id": UID}))
    assert_no_plaintext_storage(raw)
    assert decrypt_oauth_credential(raw, "access_token") == "reconnected-access"
    expected = "preserve-legacy-refresh" if legacy_refresh else "preserve-encrypted-refresh"
    assert decrypt_oauth_credential(raw, "refresh_token") == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["google_drive", "dropbox", "onedrive"])
async def test_disconnect_decrypts_revocation_only_and_deletes_connection(monkeypatch, provider):
    conn = encrypted_connection(provider, f"access-{provider}", f"refresh-{provider}")
    conn.update({"_id": f"disconnect-{provider}", "user_id": UID, "is_active": True})
    await database.db.cloud_backup_connections.insert_one(conn)
    revoked = []

    class Provider:
        async def revoke_token(self, token): revoked.append(token)
        async def revoke_access_token(self, token): revoked.append(token)

    monkeypatch.setattr(cloud_backup, "get_provider", lambda _: Provider())
    result = await cloud_backup.disconnect_backup(provider, USER)
    assert "disconnected" in result["message"]
    expected = f"access-{provider}" if provider == "dropbox" else f"refresh-{provider}"
    assert revoked == [expected]
    assert await database.db.cloud_backup_connections.count_documents({}) == 0


@pytest.mark.asyncio
async def test_dropbox_disconnect_uses_access_token_and_preserves_other_providers(monkeypatch):
    for provider in ("dropbox", "google_drive"):
        conn = encrypted_connection(provider, f"access-{provider}", f"refresh-{provider}")
        conn.update({"_id": f"multi-{provider}", "user_id": UID, "is_active": True})
        await database.db.cloud_backup_connections.insert_one(conn)
    revoked = []
    class Provider:
        async def revoke_access_token(self, token): revoked.append(token)
    monkeypatch.setattr(cloud_backup, "get_provider", lambda _: Provider())
    await cloud_backup.disconnect_backup("dropbox", USER)
    assert revoked == ["access-dropbox"]
    remaining = await database.db.cloud_backup_connections.find_one({"provider": "google_drive"})
    assert decrypt_oauth_credential(remaining, "refresh_token") == "refresh-google_drive"


@pytest.fixture
def migration_collection():
    return mongomock_motor.AsyncMongoMockClient()["synthetic_migration"].cloud_backup_connections


@pytest.mark.asyncio
async def test_migration_dry_run_apply_and_idempotency(migration_collection):
    docs = [
        {"_id": "google", "provider": "google_drive", "access_token": "ga", "refresh_token": "gr"},
        {"_id": "dropbox", "provider": "dropbox", "access_token": "da", "refresh_token": "dr"},
        {"_id": "onedrive", "provider": "onedrive", "access_token": "oa", "refresh_token": "or"},
        {"_id": "proton", "provider": "proton_drive", "proton_credentials_encrypted": "unchanged"},
    ]
    await migration_collection.insert_many(copy.deepcopy(docs))
    before = await migration_collection.find({}).to_list(None)
    dry = await migrate_oauth_credentials(migration_collection)
    assert dry["mode"] == "dry-run" and dry["would_migrate"] == 3
    assert dry["migrated"] == 0 and dry["failed"] == 0
    assert await migration_collection.find({}).to_list(None) == before

    applied = await migrate_oauth_credentials(migration_collection, apply=True)
    assert applied["migrated"] == 3 and applied["failed"] == 0
    for provider, access, refresh in (
        ("google_drive", "ga", "gr"), ("dropbox", "da", "dr"), ("onedrive", "oa", "or"),
    ):
        raw = await migration_collection.find_one({"provider": provider})
        assert_no_plaintext_storage(raw)
        assert decrypt_oauth_credential(raw, "access_token") == access
        assert decrypt_oauth_credential(raw, "refresh_token") == refresh
    assert await migration_collection.find_one({"_id": "proton"}) == docs[-1]
    repeated = await migrate_oauth_credentials(migration_collection, apply=True)
    assert repeated["migrated"] == 0 and repeated["unchanged"] == 3


@pytest.mark.asyncio
async def test_migration_conflict_preserves_ciphertext_and_plaintext(migration_collection):
    conn = encrypted_connection("dropbox", "new-access", "new-refresh")
    conn.update({
        "_id": "conflict", "provider": "dropbox",
        "access_token": "stale-plaintext-access",
        "refresh_token": "stale-plaintext-refresh",
    })
    await migration_collection.insert_one(conn)
    original = await migration_collection.find_one({"_id": "conflict"})
    result = await migrate_oauth_credentials(migration_collection, apply=True)
    assert result["failed"] == 1 and result["migrated"] == 0
    after = await migration_collection.find_one({"_id": "conflict"})
    assert after == original
    assert after["access_token"] == "stale-plaintext-access"
    assert decrypt_oauth_credential(after, "access_token") == "new-access"


@pytest.mark.asyncio
async def test_migration_verified_residual_cleanup_and_concurrent_guard(migration_collection):
    conn = encrypted_connection("onedrive", "current-access", "current-refresh")
    conn.update({
        "_id": "residual", "provider": "onedrive",
        "access_token": "current-access", "refresh_token": "current-refresh",
    })
    await migration_collection.insert_one(conn)
    result = await migrate_oauth_credentials(migration_collection, apply=True)
    assert result["migrated"] == 1
    cleaned = await migration_collection.find_one({"_id": "residual"})
    assert_no_plaintext_storage(cleaned)

    # Simulate a refresh between read and update. The value guard must not
    # delete or overwrite the concurrently rotated credentials.
    await migration_collection.insert_one({
        "_id": "race", "provider": "dropbox", "access_token": "old-access", "refresh_token": "old-refresh",
    })
    original_update = migration_collection.update_one
    async def rotate_before_write(query, update):
        await original_update({"_id": "race"}, {"$set": {"refresh_token": "newer-refresh"}})
        return await original_update(query, update)
    migration_collection.update_one = rotate_before_write
    race = await migrate_oauth_credentials(migration_collection, apply=True)
    assert race["skipped_concurrent_change"] == 1
    raw = await migration_collection.find_one({"_id": "race"})
    assert raw["access_token"] == "old-access" and raw["refresh_token"] == "newer-refresh"


@pytest.mark.asyncio
async def test_migration_verification_failure_keeps_plaintext(migration_collection, monkeypatch):
    await migration_collection.insert_one({
        "_id": "verify-failure", "provider": "google_drive",
        "access_token": "keep-access", "refresh_token": "keep-refresh",
    })
    monkeypatch.setattr(migration, "fernet_decrypt", lambda _: "not-the-source")
    result = await migrate_oauth_credentials(migration_collection, apply=True)
    assert result["failed"] == 1 and result["migrated"] == 0
    raw = await migration_collection.find_one({"_id": "verify-failure"})
    assert raw["access_token"] == "keep-access" and raw["refresh_token"] == "keep-refresh"
