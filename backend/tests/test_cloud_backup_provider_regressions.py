"""Mocked regression tests for backup provider transport and result handling.

No live provider, database, OAuth, upload, or connected-account calls are made.
The real module is loaded directly below to avoid unrelated eager imports in
routers/__init__.py during focused local test runs.
"""
import asyncio
import base64
import importlib.util
import json
import os
import sys
import types
from unittest.mock import AsyncMock
from datetime import datetime, timedelta, timezone

import httpx
import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_backup_regressions")
os.environ.setdefault("JWT_SECRET", "backup-tests-only-not-a-production-secret")
os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import database
from services.backup_providers import DropboxProvider, OneDriveProvider, GoogleDriveProvider, ProviderError
from services.proton_provider import BridgeClientError, ProtonDriveProvider
import services.backup_service as backup_service
# Avoid importing unrelated integrations via routers/__init__.py.
#
# CLEANUP CONTRACT (2026-12-21): snapshot + restore. A bare module left in
# sys.modules["routers"] breaks submodule attribute-binding for every
# later-alphabet suite (`module 'routers' has no attribute 'trusts'`).
_saved_routers_modules = {
    _k: sys.modules.get(_k) for _k in ("routers", "routers.cloud_backup")
}
_router_spec = importlib.util.spec_from_file_location(
    "routers.cloud_backup",
    os.path.join(os.path.dirname(__file__), "..", "routers", "cloud_backup.py"),
)
if _router_spec is None or _router_spec.loader is None:
    raise ImportError("Cannot load cloud_backup router for focused tests")
_router_package = types.ModuleType("routers")
_router_package.__path__ = [os.path.join(os.path.dirname(__file__), "..", "routers")]
sys.modules["routers"] = _router_package
cloud_backup = importlib.util.module_from_spec(_router_spec)
sys.modules[_router_spec.name] = cloud_backup
_router_spec.loader.exec_module(cloud_backup)

# Restore the real routers package so every later test module imports cleanly.
for _k, _v in _saved_routers_modules.items():
    if _v is None:
        sys.modules.pop(_k, None)
    else:
        sys.modules[_k] = _v
del _saved_routers_modules


class FakeRequest:
    def __init__(self, method, url, headers=None, content=None, json=None, data=None, **kwargs):
        self.method = method
        self.url = str(url)
        self.headers = headers or {}
        self.content = content
        self.json_body = json
        self.data = data
        self.params = kwargs.get("params")


class MockHTTP:
    """Scripted httpx transport; also records request bodies and paths."""
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, *args, **kwargs):
        http = self

        class Client:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def request(self, method, url, **kwargs):
                return await self._request(method, url, **kwargs)

            async def post(self, url, **kwargs):
                return await self._request("POST", url, **kwargs)

            async def get(self, url, **kwargs):
                return await self._request("GET", url, **kwargs)

            async def patch(self, url, **kwargs):
                return await self._request("PATCH", url, **kwargs)

            async def put(self, url, **kwargs):
                return await self._request("PUT", url, **kwargs)

            async def _request(self, method, url, **kwargs):
                http.requests.append(FakeRequest(method, url, **kwargs))
                result = http.responses.pop(0)
                if isinstance(result, Exception):
                    raise result
                if isinstance(result, dict):
                    result = dict(result)
                    result.setdefault("headers", {})
                    result.setdefault("text", result.get("body", ""))
                return httpx.Response(
                    result.get("status_code", 200),
                    headers=result.get("headers", {}),
                    text=result.get("text", ""),
                    request=httpx.Request(method, url),
                )

        return Client()


def test_dropbox_offline_authorization_and_upload_contract(monkeypatch):
    """Offline connect + refresh + overwrite path remain aligned to Dropbox."""
    monkeypatch.setenv("DROPBOX_CLIENT_ID", "mock-client")
    monkeypatch.setenv("DROPBOX_CLIENT_SECRET", "mock-secret")
    monkeypatch.setenv("DROPBOX_REDIRECT_URI", "https://api.example.test/api/backup/oauth/callback")
    auth_url = asyncio.run(cloud_backup.initiate_oauth("dropbox", {"user_id": "u1"}))["auth_url"]
    assert "token_access_type=offline" in auth_url
    assert "response_type=code" in auth_url

    http = MockHTTP([
        {"status_code": 200, "text": json.dumps({"access_token": "new-at", "refresh_token": "new-rt", "expires_in": 14400})},
        {"status_code": 200, "text": "{}"},
    ])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    monkeypatch.setattr(database.db.cloud_backup_connections, "update_one", _async_none)
    expired = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    conn = {"_id": "c1", "refresh_token": "old-rt", "token_expires_at": expired}
    access_token = asyncio.run(DropboxProvider().refresh_token_if_needed(conn))
    assert access_token == "new-at"
    assert http.requests[0].data["grant_type"] == "refresh_token"
    assert http.requests[0].data["refresh_token"] == "old-rt"
    asyncio.run(DropboxProvider().upload_file(access_token, "", "TrustOffice-Backup/Minutes/a b.pdf", b"mock pdf", "application/pdf"))
    upload = http.requests[1]
    assert upload.url == DropboxProvider.UPLOAD_URL
    assert json.loads(upload.headers["Dropbox-API-Arg"]) == {
        "path": "/TrustOffice-Backup/Minutes/a b.pdf", "mode": "overwrite", "autorename": False, "mute": True,
    }
    assert upload.content == b"mock pdf"
    assert upload.headers["Content-Type"] == "application/octet-stream"


def test_dropbox_provider_errors_keep_status_and_safe_summary(monkeypatch):
    http = MockHTTP([{"status_code": 401, "text": json.dumps({"error_summary": "expired_access_token/..."})}])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    with pytest.raises(RuntimeError) as exc:
        asyncio.run(DropboxProvider().upload_file("bad-token", "", "TrustOffice-Backup/Other/a.pdf", b"x", "application/pdf"))
    assert exc.value.status_code == 401
    assert exc.value.provider == "dropbox"
    assert "authorization failed" in str(exc.value).lower()
    assert "bad-token" not in str(exc.value)


def test_dropbox_disconnect_scopes_cleanup_to_connection():
    """Exercise the endpoint cleanup with provider revocation mocked."""
    provider = DropboxProvider()
    provider.revoke_access_token = AsyncMock()
    updates = []
    class Docs:
        async def update_many(self, query, update):
            updates.append((query, update))
    original_docs = cloud_backup.db.vault_documents
    original_provider = cloud_backup.get_provider
    cloud_backup.db.vault_documents = Docs()
    cloud_backup.get_provider = lambda _: provider
    async def cleanup():
        await database.db.cloud_backup_connections.delete_many({})
        await database.db.cloud_backup_connections.insert_one({
            "user_id": "mock-user", "provider": "dropbox", "is_active": True,
            "access_token": "current-token", "refresh_token": "refresh-token",
        })
        conn = await database.db.cloud_backup_connections.find_one({"user_id": "mock-user"})
        await cloud_backup.disconnect_backup("dropbox", {"user_id": "mock-user"})
        assert updates[0][0][f"backup_connections.{conn['_id']}"] == {"$exists": True}
        assert updates[0][0]["user_id"] == "mock-user"
        assert updates[0][1]["$unset"] == {f"backup_connections.{conn['_id']}": ""}
        provider.revoke_access_token.assert_awaited_once_with("current-token")
    try:
        asyncio.run(cleanup())
    finally:
        cloud_backup.db.vault_documents = original_docs
        cloud_backup.get_provider = original_provider


def test_proton_upload_payload_and_bridge_error_mapping(monkeypatch):
    credentials = {"session": {"uid": "mock-user"}, "sessionKeyPassword": "mock-key"}
    encrypted = __import__("services.crypto_utils", fromlist=["fernet_encrypt"]).fernet_encrypt(json.dumps(credentials))
    conn = {"bridge_url": "https://bridge.example.test", "proton_credentials_encrypted": encrypted}
    monkeypatch.setenv("PROTON_BRIDGE_KEY", "mock-bridge-key")
    http = MockHTTP([{"status_code": 200, "text": json.dumps({"ok": True})}])
    monkeypatch.setattr("services.proton_provider.httpx.AsyncClient", http)
    result = asyncio.run(ProtonDriveProvider().upload_file_with_conn(
        conn, "TrustOffice-Backup/Trust-Instruments/My Trust.pdf", b"mock bytes", "application/pdf"
    ))
    assert result == {"ok": True}
    request = http.requests[0]
    assert request.url.endswith("/backup/upload")
    assert request.json_body["trust_name"] == "Trust-Instruments"
    assert request.json_body["file_name"] == "My Trust.pdf"
    assert base64.b64decode(request.json_body["content_base64"]) == b"mock bytes"
    assert request.json_body["connection"]["credentials"] == credentials

    monkeypatch.setenv("PROTON_BRIDGE_KEY", "mock-bridge-key")
    http = MockHTTP([{"status_code": 404, "text": "<html>not found</html>"}])
    monkeypatch.setattr("services.proton_provider.httpx.AsyncClient", http)
    with pytest.raises(BridgeClientError) as exc:
        asyncio.run(ProtonDriveProvider().start_connect())
    assert exc.value.status == 404
    assert exc.value.body["error"] == "bridge_unavailable"
    assert "<html>" not in exc.value.body["message"]
    assert "mock-key" not in str(exc.value)


@pytest.mark.asyncio
async def test_backup_failed_files_retain_provider_error_and_notification_is_nonfatal(monkeypatch):
    await database.db.cloud_backup_connections.delete_many({})
    await database.db.notifications.delete_many({})
    await database.db.vault_documents.delete_many({})
    conn = {"_id": "conn-1", "provider": "dropbox", "user_id": "user-1", "is_active": True}
    await database.db.cloud_backup_connections.insert_one(conn)
    await database.db.vault_documents.insert_one({
        "_id": "doc-1", "doc_id": "doc-1", "user_id": "user-1", "file_name": "Trust.pdf",
        "file_content": b"mock",
        "file_content_type": "application/pdf", "updated_at": datetime.now(timezone.utc).isoformat(),
        "category": "trust_instrument",
    })
    class FailedProvider:
        async def refresh_token_if_needed(self, conn): return "mock-token"
        async def ensure_backup_folder(self, token, conn): return "root"
        async def upload_file(self, *args):
            from services.backup_providers import ProviderError
            raise ProviderError("dropbox", "file upload", "dropbox rejected file upload because of a path conflict", 409, "path/conflict")
        async def update_manifest(self, *args): return None

    monkeypatch.setattr(backup_service, "get_provider", lambda _: FailedProvider())
    monkeypatch.setattr(backup_service, "MAX_RETRIES", 1)
    async def notification_error(document):
        raise RuntimeError("duplicate key")
    monkeypatch.setattr(database.db.notifications, "insert_one", notification_error)
    result = await backup_service.backup_user_vault("user-1", conn)
    saved = await database.db.cloud_backup_connections.find_one({"_id": "conn-1"})
    assert result["status"] == "failed"
    assert "path conflict" in saved["last_backup_error"]
    assert "0 files failed" not in saved["last_backup_error"]
    assert saved["last_backup_doc_count"] == 0


@pytest.mark.asyncio
async def test_manifest_failure_cannot_be_success_and_notification_does_not_change_result(monkeypatch):
    await database.db.cloud_backup_connections.delete_many({})
    await database.db.notifications.delete_many({})
    await database.db.vault_documents.delete_many({})
    conn = {"_id": "conn-2", "provider": "google_drive", "user_id": "user-2", "is_active": True}
    await database.db.cloud_backup_connections.insert_one(conn)

    class ManifestFailureProvider:
        async def refresh_token_if_needed(self, conn): return "mock-token"
        async def ensure_backup_folder(self, token, conn): return "root"
        async def update_manifest(self, *args): raise RuntimeError("manifest rejected")

    monkeypatch.setattr(backup_service, "get_provider", lambda _: ManifestFailureProvider())
    async def notification_error(document): raise RuntimeError("duplicate key")
    monkeypatch.setattr(database.db.notifications, "insert_one", notification_error)
    result = await backup_service.backup_user_vault("user-2", conn)
    assert result["status"] == "failed"
    saved = await database.db.cloud_backup_connections.find_one({"_id": "conn-2"})
    assert "Manifest upload failed" in saved["last_backup_error"]
    assert "manifest rejected" not in saved["last_backup_error"]
    assert "The provider could not complete" in saved["last_backup_error"]


@pytest.mark.asyncio
async def test_success_notification_has_unique_id_and_duplicate_write_is_nonfatal(monkeypatch):
    """The production notifications index requires notification_id; it must not reverse a result."""
    await database.db.cloud_backup_connections.delete_many({})
    await database.db.vault_documents.delete_many({})
    await database.db.notifications.delete_many({})
    conn = {"_id": "conn-3", "provider": "google_drive", "user_id": "user-3", "is_active": True}
    await database.db.cloud_backup_connections.insert_one(conn)
    class SuccessfulProvider:
        async def refresh_token_if_needed(self, conn): return "mock-token"
        async def ensure_backup_folder(self, token, conn): return "root"
        async def update_manifest(self, *args): return None
    monkeypatch.setattr(backup_service, "get_provider", lambda _: SuccessfulProvider())
    result = await backup_service.backup_user_vault("user-3", conn)
    assert result["status"] == "success"
    note = await database.db.notifications.find_one({"user_id": "user-3"})
    assert note["notification_id"].startswith("backup_")
    async def duplicate(document): raise RuntimeError("E11000 duplicate key")
    monkeypatch.setattr(database.db.notifications, "insert_one", duplicate)
    result = await backup_service.backup_user_vault("user-3", conn)
    assert result["status"] == "success"


def test_google_create_and_update_payload_and_refresh_contract(monkeypatch):
    """Positive comparison: multipart bytes, escaped lookup, overwrite, refresh."""
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "mock-google")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "mock-google-secret")
    http = MockHTTP([
        {"status_code": 200, "text": json.dumps({"files": [{"id": "minutes-1"}]})},
        {"status_code": 200, "text": json.dumps({"files": []})},
        {"status_code": 200, "text": json.dumps({"id": "file-1"})},
    ])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    provider = GoogleDriveProvider()
    asyncio.run(provider.upload_file("token", "root-1", "TrustOffice-Backup/Minutes/Trustee's.pdf", b"mock-drive", "application/pdf"))
    expected_query = "name='Trustee\\'s.pdf'"
    assert expected_query in http.requests[1].params["q"]
    upload = http.requests[-1]
    assert upload.params == {"uploadType": "multipart"}
    assert b'"name": "Trustee\'s.pdf"' in upload.content
    assert b"mock-drive" in upload.content

    http = MockHTTP([
        {"status_code": 200, "text": json.dumps({"files": [{"id": "minutes-1"}]})},
        {"status_code": 200, "text": json.dumps({"files": [{"id": "existing"}]})},
        {"status_code": 200, "text": "{}"},
    ])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    asyncio.run(provider.upload_file("token", "root-1", "TrustOffice-Backup/Minutes/a.pdf", b"updated", "application/pdf"))
    assert http.requests[-1].method == "PATCH"
    assert http.requests[-1].url.endswith("/upload/drive/v3/files/existing")
    assert http.requests[-1].content == b"updated"

    monkeypatch.setattr(database.db.cloud_backup_connections, "update_one", _async_none)
    http = MockHTTP([{"status_code": 200, "text": json.dumps({"access_token": "new", "expires_in": 3600})}])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    conn = {"_id": "g1", "refresh_token": "keep-this", "token_expires_at": "2000-01-01T00:00:00+00:00"}
    assert asyncio.run(provider.refresh_token_if_needed(conn)) == "new"
    from services.oauth_credentials import decrypt_oauth_credential
    assert decrypt_oauth_credential(conn, "refresh_token") == "keep-this"
    assert "refresh_token" not in conn


def test_google_query_escaping_is_literal_and_not_derived_from_itself():
    # Independent expected value: do not compute the assertion with the method
    # under test. A literal apostrophe/backslash must not break Drive lookup.
    assert GoogleDriveProvider._escape_query("Trustee's.pdf") == "Trustee\\'s.pdf"
    assert GoogleDriveProvider._escape_query("A\\B") == "A\\\\B"


def test_dropbox_revocation_uses_access_token_not_refresh_token(monkeypatch):
    http = MockHTTP([{"status_code": 200, "text": "{}"}])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    asyncio.run(DropboxProvider().revoke_access_token("current-access"))
    assert http.requests[0].headers["Authorization"] == "Bearer current-access"
    with pytest.raises(ProviderError):
        asyncio.run(DropboxProvider().revoke_token("refresh-token"))


def test_onedrive_creates_root_folder_with_graph_children_api(monkeypatch):
    http = MockHTTP([
        {"status_code": 404, "text": "{}"},
        {"status_code": 201, "text": json.dumps({"id": "folder-1"})},
        {"status_code": 201, "text": "{}"},
    ])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    folder_id = asyncio.run(OneDriveProvider().ensure_backup_folder("token", {}))
    assert folder_id == "folder-1"
    assert http.requests[0].url == "https://graph.microsoft.com/v1.0/me/drive/root:/TrustOffice-Backup:"
    create = http.requests[1]
    assert create.method == "POST"
    assert create.url == "https://graph.microsoft.com/v1.0/me/drive/root/children"
    assert create.json_body == {"name": "TrustOffice-Backup", "folder": {}, "@microsoft.graph.conflictBehavior": "replace"}
    asyncio.run(OneDriveProvider().upload_file("token", folder_id, "TrustOffice-Backup/Minutes/file.pdf", b"mock", "application/pdf"))
    assert http.requests[2].url.endswith("/me/drive/root:/TrustOffice-Backup/Minutes/file.pdf:/content")


@pytest.mark.asyncio
async def test_backup_selection_is_per_connection_and_legacy_markers_do_not_skip(monkeypatch):
    """One provider's timestamp must never suppress another provider's upload."""
    await database.db.cloud_backup_connections.delete_many({})
    await database.db.vault_documents.delete_many({})
    first = {"_id": "provider-a", "provider": "dropbox", "user_id": "scope-user", "is_active": True}
    second = {"_id": "provider-b", "provider": "google_drive", "user_id": "scope-user", "is_active": True}
    await database.db.cloud_backup_connections.insert_many([first, second])
    updated = datetime.now(timezone.utc).isoformat()
    await database.db.vault_documents.insert_one({
        "_id": "scope-doc", "doc_id": "scope-doc", "user_id": "scope-user",
        "file_name": "Trust.pdf", "category": "trust_instrument", "file_content": b"mock",
        "file_content_type": "application/pdf", "updated_at": updated,
        "backup_connections": {"provider-a": {"last_backup_at": updated, "backup_path": "a"}},
        # Original releases used a global marker; it must not suppress provider B.
        "last_backup_at": updated,
    })
    uploads = []

    class ScopedProvider:
        async def refresh_token_if_needed(self, conn): return "mock-token"
        async def ensure_backup_folder(self, token, conn): return "root"
        async def upload_file(self, token, root, path, content, content_type): uploads.append(path)
        async def update_manifest(self, *args): return None

    monkeypatch.setattr(backup_service, "get_provider", lambda _: ScopedProvider())
    unchanged = await backup_service.backup_user_vault("scope-user", first)
    newly_connected = await backup_service.backup_user_vault("scope-user", second)
    assert unchanged["backed_up"] == 0
    assert newly_connected["backed_up"] == 1
    assert len(uploads) == 1
    saved = await database.db.vault_documents.find_one({"_id": "scope-doc"})
    assert set(saved["backup_connections"]) == {"provider-a", "provider-b"}


@pytest.mark.asyncio
async def test_disconnect_removes_only_that_connection_history(monkeypatch):
    await database.db.cloud_backup_connections.delete_many({})
    await database.db.vault_documents.delete_many({})
    first = {"user_id": "disconnect-user", "provider": "dropbox", "is_active": True, "access_token": "access"}
    second = {"user_id": "disconnect-user", "provider": "google_drive", "is_active": True, "refresh_token": "refresh"}
    await database.db.cloud_backup_connections.insert_many([first, second])
    saved_first = await database.db.cloud_backup_connections.find_one({"provider": "dropbox"})
    saved_second = await database.db.cloud_backup_connections.find_one({"provider": "google_drive"})
    await database.db.vault_documents.insert_one({
        "user_id": "disconnect-user",
        "backup_connections": {
            str(saved_first["_id"]): {"last_backup_at": "2026-12-15", "backup_path": "a"},
            str(saved_second["_id"]): {"last_backup_at": "2026-12-15", "backup_path": "b"},
        },
    })
    provider = DropboxProvider()
    provider.revoke_access_token = AsyncMock()
    monkeypatch.setattr(cloud_backup, "get_provider", lambda _: provider)
    await cloud_backup.disconnect_backup("dropbox", {"user_id": "disconnect-user"})
    saved_doc = await database.db.vault_documents.find_one({"user_id": "disconnect-user"})
    assert str(saved_first["_id"]) not in saved_doc["backup_connections"]
    assert saved_doc["backup_connections"][str(saved_second["_id"])]["backup_path"] == "b"


@pytest.mark.asyncio
async def test_manifest_only_failure_notification_matches_partial_result(monkeypatch):
    await database.db.cloud_backup_connections.delete_many({})
    await database.db.vault_documents.delete_many({})
    await database.db.notifications.delete_many({})
    conn = {"_id": "manifest-partial", "provider": "google_drive", "user_id": "manifest-user", "is_active": True}
    await database.db.cloud_backup_connections.insert_one(conn)
    await database.db.vault_documents.insert_one({
        "doc_id": "manifest-doc", "user_id": "manifest-user", "file_name": "Trust.pdf",
        "category": "trust_instrument", "file_content": b"mock", "file_content_type": "application/pdf",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    })

    class Provider:
        async def refresh_token_if_needed(self, conn): return "token"
        async def ensure_backup_folder(self, token, conn): return "root"
        async def upload_file(self, *args): return None
        async def update_manifest(self, *args):
            raise ProviderError("google_drive", "manifest upload", "Manifest rejected")

    monkeypatch.setattr(backup_service, "get_provider", lambda _: Provider())
    result = await backup_service.backup_user_vault("manifest-user", conn)
    saved = await database.db.cloud_backup_connections.find_one({"_id": "manifest-partial"})
    note = await database.db.notifications.find_one({"user_id": "manifest-user"})
    assert result["status"] == "partial" and result["failed"] == 0
    assert saved["last_backup_failed_count"] == 0
    assert "manifest failed" in note["message"]
    assert "0 failed" not in note["message"]


@pytest.mark.asyncio
async def test_active_status_stats_use_per_connection_markers_not_legacy_globals():
    await database.db.cloud_backup_connections.delete_many({})
    await database.db.vault_documents.delete_many({})
    active = {"user_id": "stats-user", "provider": "google_drive", "is_active": True}
    stale = {"user_id": "stats-user", "provider": "dropbox", "is_active": True, "status": "failed"}
    await database.db.cloud_backup_connections.insert_many([active, stale])
    saved_active = await database.db.cloud_backup_connections.find_one({"provider": "google_drive"})
    saved_stale = await database.db.cloud_backup_connections.find_one({"provider": "dropbox"})
    await database.db.vault_documents.insert_many([
        {
            "user_id": "stats-user", "file_content": b"one",
            "last_backup_at": "2026-12-15",  # Legacy global marker must not count.
            "backup_connections": {
                str(saved_active["_id"]): {"last_backup_at": "2026-12-15"},
                str(saved_stale["_id"]): {"last_backup_at": "2026-12-15"},
            },
        },
        {"user_id": "stats-user", "file_content": b"two", "last_backup_at": "2026-12-15"},
    ])
    result = await cloud_backup.get_backup_status({"user_id": "stats-user"})
    assert result["stats"] == {"total_documents": 2, "backed_up_documents": 1}


@pytest.mark.asyncio
async def test_unknown_provider_errors_are_not_persisted_or_logged_verbatim(monkeypatch, caplog):
    await database.db.cloud_backup_connections.delete_many({})
    conn = {"_id": "secret-error", "user_id": "secret-user", "provider": "dropbox", "is_active": True}
    await database.db.cloud_backup_connections.insert_one(conn)

    async def fail_with_secret(*args):
        raise RuntimeError("https://user:do-not-store@example.test/path")

    monkeypatch.setattr(backup_service, "backup_user_vault", fail_with_secret)
    with caplog.at_level("ERROR"):
        await backup_service.run_scheduled_backups()
    saved = await database.db.cloud_backup_connections.find_one({"_id": "secret-error"})
    assert "do-not-store" not in saved["last_backup_error"]
    assert "do-not-store" not in caplog.text


def test_proton_bridge_error_allowlist_redacts_provider_message_and_bad_code():
    error = BridgeClientError(500, {
        "error": "sessionKeyPassword=do-not-leak",
        "message": "session=do-not-leak\nsecond-line",
        "credentials": {"sessionKeyPassword": "do-not-leak"},
    })
    assert error.body == {
        "error": "bridge_error",
        "message": "The Proton bridge returned an error.",
    }
    assert "do-not-leak" not in str(error)
    assert "do-not-leak" not in repr(error.body)


@pytest.mark.parametrize("provider", [DropboxProvider(), GoogleDriveProvider(), OneDriveProvider()])
def test_refresh_validates_response_and_rotates_refresh_token(monkeypatch, provider):
    env_prefix = {
        "dropbox": "DROPBOX", "google_drive": "GOOGLE", "onedrive": "MICROSOFT"
    }[provider.PROVIDER_NAME]
    monkeypatch.setenv(f"{env_prefix}_CLIENT_ID", "mock-client")
    monkeypatch.setenv(f"{env_prefix}_CLIENT_SECRET", "mock-secret")
    http = MockHTTP([{"status_code": 200, "text": json.dumps({
        "access_token": "new-access", "refresh_token": "rotated-refresh", "expires_in": "3600"
    })}])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    writes = []
    async def record(query, update): writes.append((query, update))
    class Connections:
        async def update_one(self, query, update): writes.append((query, update))
    monkeypatch.setattr(database.db, "cloud_backup_connections", Connections())
    conn = {
        "_id": "refresh-conn", "refresh_token": "old-refresh",
        "token_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=5)).isoformat(),
    }
    assert asyncio.run(provider.refresh_token_if_needed(conn)) == "new-access"
    from services.oauth_credentials import decrypt_oauth_credential
    assert writes[0][1]["$unset"] == {"access_token": "", "refresh_token": ""}
    assert decrypt_oauth_credential(conn, "access_token") == "new-access"
    assert decrypt_oauth_credential(conn, "refresh_token") == "rotated-refresh"
    assert "access_token" not in conn and "refresh_token" not in conn


@pytest.mark.parametrize("payload", [
    {"access_token": "   "},
    {"access_token": "token", "expires_in": "not-a-number"},
    {"access_token": "token", "refresh_token": {"unexpected": "object"}},
])
def test_refresh_rejects_malformed_success_payloads_without_overwriting_tokens(monkeypatch, payload):
    monkeypatch.setenv("DROPBOX_CLIENT_ID", "mock-client")
    monkeypatch.setenv("DROPBOX_CLIENT_SECRET", "mock-secret")
    http = MockHTTP([{"status_code": 200, "text": json.dumps(payload)}])
    monkeypatch.setattr("services.backup_providers.httpx.AsyncClient", http)
    update = AsyncMock()
    monkeypatch.setattr(database.db, "cloud_backup_connections", type("Connections", (), {"update_one": update})())
    conn = {"_id": "bad-refresh", "refresh_token": "keep", "token_expires_at": "2000-01-01T00:00:00+00:00"}
    with pytest.raises(ProviderError):
        asyncio.run(DropboxProvider().refresh_token_if_needed(conn))
    update.assert_not_awaited()
    assert conn["refresh_token"] == "keep"


async def _async_none(*args, **kwargs):
    return None
