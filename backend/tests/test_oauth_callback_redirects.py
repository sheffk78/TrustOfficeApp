"""
OAuth callback redirect tests (2026-12-07).

Regression: oauth_callback used RELATIVE RedirectResponse urls (/settings, /vault)
which landed members on api.<domain> after Dropbox/OneDrive consent instead of
returning to the app. Callback must prefix FRONTEND_URL with app-domain fallback.
Covers error/missing/invalid-provider/token-failure/success/no-FRONTEND_URL paths.

Transport: mongomock_motor + minimal FastAPI + TestClient; token exchange mocked
at httpx.AsyncClient level (no real provider calls).
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_oauth_redirect")
os.environ.setdefault("JWT_SECRET", "test-secret-oauth-redirect-long-enough-32b")
os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "")
os.environ.setdefault("FRONTEND_URL", "https://app.trustoffice.app")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import asyncio
import json
from datetime import datetime, timedelta

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from dependencies import get_current_user
import routers.cloud_backup as cb

FE = "https://app.trustoffice.app"

app = FastAPI()
app.include_router(cb.router, prefix="/api")
app.dependency_overrides[get_current_user] = lambda: {
    "user_id": "test_user_oauth", "email": "oauth@test.example"
}
client = TestClient(app)

db = database.db


def _make_state(provider: str) -> str:
    return jwt.encode(
        {
            "user_id": "test_user_oauth",
            "provider": provider,
            "nonce": "nonce-1",
            "exp": datetime.utcnow() + timedelta(minutes=5),
        },
        os.environ["JWT_SECRET"],
        algorithm="HS256",
    )


class FakeResp:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._p = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._p


class FakeAsyncClient:
    """Replaces httpx.AsyncClient for the token exchange inside oauth_callback.
    Pops from this module's TOKEN_RESULTS queue (set per-test)."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, *a, **k):
        return TOKEN_RESULTS.pop(0)


TOKEN_RESULTS: list = []


@pytest.fixture(autouse=True)
def _patch_async_client(monkeypatch):
    """Replace httpx.AsyncClient ONLY for the duration of each test in this module.

    This used to be a module-level assignment (`cb.httpx.AsyncClient =
    FakeAsyncClient`), which was never restored: it corrupted the global httpx
    module for every test file collected afterwards. The visible damage was
    tests/test_tas_gift_status_access.py failing in the full run with
    `'FakeAsyncClient' object has no attribute 'get'` while passing standalone
    (found 2026-12-31). monkeypatch reverts it automatically at teardown, so this
    module's stub can no longer leak into anyone else's run.
    """
    monkeypatch.setattr(cb.httpx, "AsyncClient", FakeAsyncClient)


@pytest.fixture(autouse=True)
def _reset_tokens():
    global TOKEN_RESULTS
    TOKEN_RESULTS = []
    yield
    TOKEN_RESULTS = []


def _location(resp) -> str:
    return resp.headers.get("location", "")


def test_error_param_redirects_to_app_settings():
    r = client.get(
        "/api/backup/oauth/callback",
        params={"error": "consent_denied", "state": "x"},
        follow_redirects=False,
    )
    assert _location(r) == FE + "/settings?backup_error=consent_denied"


def test_missing_params_redirects_to_app_settings():
    r = client.get("/api/backup/oauth/callback", params={}, follow_redirects=False)
    assert _location(r) == FE + "/settings?backup_error=missing_params"


def test_invalid_provider_in_state_redirects_to_app_settings():
    r = client.get(
        "/api/backup/oauth/callback",
        params={"code": "c1", "state": _make_state("not_a_provider")},
        follow_redirects=False,
    )
    assert _location(r) == FE + "/settings?backup_error=invalid_provider"


def test_token_exchange_failure_redirects_to_app_settings():
    TOKEN_RESULTS.append(FakeResp(403, {"error": "bad_code"}))
    r = client.get(
        "/api/backup/oauth/callback",
        params={"code": "c1", "state": _make_state("dropbox")},
        follow_redirects=False,
    )
    assert _location(r) == FE + "/settings?backup_error=token_exchange_failed"


def test_success_redirects_to_app_vault_and_saves_connection():
    TOKEN_RESULTS.append(
        FakeResp(200, {"access_token": "at", "refresh_token": "rt", "expires_in": 3600})
    )
    r = client.get(
        "/api/backup/oauth/callback",
        params={"code": "c1", "state": _make_state("dropbox")},
        follow_redirects=False,
    )
    assert _location(r) == FE + "/vault?backup_connected=true"
    conn = asyncio.run(
        db.cloud_backup_connections.find_one(
            {"user_id": "test_user_oauth", "provider": "dropbox"}
        )
    )
    assert conn and conn.get("is_active")
    # OAuth credentials are stored ENCRYPTED AT REST (493a350,
    # services/oauth_credentials.py): the plaintext `access_token` field must
    # not exist, the ciphertext field must be present and must not be the
    # plaintext token, and it must round-trip to the real value.
    from services.oauth_credentials import ENCRYPTED_FIELDS, decrypt_oauth_credential

    ciphertext = conn.get(ENCRYPTED_FIELDS["access_token"])
    assert isinstance(ciphertext, str) and ciphertext
    # Do NOT assert `"at" not in ciphertext`. The token is the 2-char string "at"
    # and the ciphertext is base64, whose alphabet includes both 'a' and 't'.
    # Fernet uses a fresh random IV on every encrypt, so that assertion failed by
    # chance roughly 2% of runs (it fired on 2026-12-28 after passing three
    # consecutive full gates). The property we care about is that the stored value
    # is not the plaintext -- assert that directly:
    assert ciphertext != "at"
    assert not ciphertext.startswith("at")
    assert "access_token" not in conn
    assert conn.get("oauth_credentials_version") == 1
    assert decrypt_oauth_credential(conn, "access_token") == "at"


def test_missing_frontend_url_falls_back_to_app_domain(monkeypatch):
    monkeypatch.delenv("FRONTEND_URL", raising=False)
    r = client.get(
        "/api/backup/oauth/callback", params={"error": "e2"}, follow_redirects=False
    )
    assert _location(r) == "https://app.trustoffice.app/settings?backup_error=e2"
