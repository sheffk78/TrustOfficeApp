"""Behavior tests for Google OAuth continuation, without network or real Mongo."""
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")
os.environ.setdefault("JWT_SECRET", "test-secret-google-oauth-wp")

from fastapi import Request, Response
from routers import auth

FRONTEND = "https://app.trustoffice.test"
WP_REDIRECT = (
    "/connect/wingpoint?wp=1&action=subscribe&plan=wingpoint&billing=annual"
    "&wp_ref=WP-20261124-0001&email=member%40example.com"
    "&redirect_url=https%3A%2F%2Fwingpointtrust.com%2Fcb%3Fapp_id%3Dapp_abc"
    "&app_id=app_abc"
)


class FakeGoogleClient:
    def __init__(self, email):
        self.email = email

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, *args, **kwargs):
        return SimpleNamespace(status_code=200, json=lambda: {"access_token": "google-access"})

    async def get(self, *args, **kwargs):
        return SimpleNamespace(status_code=200, json=lambda: {
            "id": "google-id", "email": self.email, "name": "Test Member", "picture": "",
        })


@pytest.fixture
def oauth_setup(monkeypatch):
    monkeypatch.setenv("FRONTEND_URL", FRONTEND)
    monkeypatch.setattr(auth, "create_jwt_token", lambda user_id, email: "test-jwt")
    state = {
        "state": "state-1",
        "redirect_after": "/onboarding",
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    }
    db = SimpleNamespace(
        oauth_states=SimpleNamespace(find_one=AsyncMock(return_value=state), delete_one=AsyncMock()),
        users=SimpleNamespace(find_one=AsyncMock(return_value=None), update_one=AsyncMock(), insert_one=AsyncMock()),
        user_sessions=SimpleNamespace(update_one=AsyncMock()),
        oauth_auth_codes=SimpleNamespace(insert_one=AsyncMock()),
    )
    monkeypatch.setattr(auth, "db", db)
    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda: FakeGoogleClient("member@example.com"))
    return db, state


def request():
    return Request({"type": "http", "method": "GET", "path": "/api/auth/google/callback", "headers": []})


def location(response):
    assert response.status_code == 307
    return urlsplit(response.headers["location"])


@pytest.mark.asyncio
async def test_unknown_wp_google_identity_returns_to_connect_resolution(oauth_setup):
    db, state = oauth_setup
    state["redirect_after"] = WP_REDIRECT

    response = await auth.google_callback(request(), Response(), code="google-code", state="state-1")
    target = location(response)
    params = parse_qs(target.query)

    assert target.scheme == "https" and target.netloc == "app.trustoffice.test"
    assert target.path == "/connect/wingpoint"
    assert params["wp"] == ["1"] and params["plan"] == ["wingpoint"]
    assert params["billing"] == ["annual"] and params["wp_ref"] == ["WP-20261124-0001"]
    assert params["email"] == ["member@example.com"] and params["error"] == ["google_account_not_found"]
    assert "code" not in params and "token" not in params
    assert "google_email" not in params and "google_name" not in params
    db.users.insert_one.assert_not_awaited()
    db.user_sessions.update_one.assert_not_awaited()
    db.oauth_auth_codes.insert_one.assert_not_awaited()


@pytest.mark.asyncio
async def test_existing_wp_google_identity_preserves_purchase_redirect(oauth_setup):
    db, state = oauth_setup
    state["redirect_after"] = "/pricing?wp=1&action=subscribe&plan=wingpoint_trustee&billing=monthly&wp_ref=WP-20261124-0001"
    db.users.find_one.return_value = {"user_id": "user-1", "email": "member@example.com", "name": "Existing"}

    response = await auth.google_callback(request(), Response(), code="google-code", state="state-1")
    target = location(response)
    params = parse_qs(target.query)

    assert target.path == "/auth/callback"
    assert params["redirect"] == [state["redirect_after"]]
    assert params["code"] != ["google-code"]
    db.users.insert_one.assert_not_awaited()
    db.user_sessions.update_one.assert_awaited_once()
    db.oauth_auth_codes.insert_one.assert_awaited_once()


@pytest.mark.asyncio
async def test_unknown_generic_google_identity_keeps_existing_fallback(oauth_setup):
    db, state = oauth_setup
    state["redirect_after"] = "/dashboard"

    response = await auth.google_callback(request(), Response(), code="google-code", state="state-1")
    target = location(response)
    params = parse_qs(target.query)

    assert target.path == "/pricing"
    assert params == {"google_email": ["member@example.com"], "google_name": ["Test Member"], "error": ["signup_disabled"]}
    db.users.insert_one.assert_not_awaited()
    db.oauth_auth_codes.insert_one.assert_not_awaited()


@pytest.mark.asyncio
async def test_existing_generic_google_identity_keeps_default_redirect(oauth_setup):
    db, _ = oauth_setup
    db.users.find_one.return_value = {"user_id": "user-1", "email": "member@example.com"}

    response = await auth.google_callback(request(), Response(), code="google-code", state="state-1")
    params = parse_qs(location(response).query)

    assert params["redirect"] == ["/onboarding"]
    db.users.insert_one.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("unsafe", [
    "https://evil.example/connect/wingpoint?wp=1&action=subscribe&plan=wingpoint&billing=monthly",
    "//evil.example/connect/wingpoint?wp=1&action=subscribe&plan=wingpoint&billing=monthly",
    "/\\evil.example/connect/wingpoint?wp=1&action=subscribe&plan=wingpoint&billing=monthly",
    "/pricing?wp=1&action=subscribe&plan=wingpoint&billing=monthly&code=untrusted-oauth-code",
    "/pricing?wp=1&action=subscribe&plan=wingpoint&billing=monthly&plan=trustee",
])
async def test_unknown_wp_rejects_offsite_or_malformed_redirect(oauth_setup, unsafe):
    db, state = oauth_setup
    state["redirect_after"] = unsafe

    response = await auth.google_callback(request(), Response(), code="google-code", state="state-1")
    target = location(response)

    assert target.netloc == "app.trustoffice.test" and target.path == "/pricing"
    assert parse_qs(target.query)["error"] == ["signup_disabled"]
    db.users.insert_one.assert_not_awaited()
