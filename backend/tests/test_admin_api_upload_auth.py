"""Regression: the archive guard must not hijack admin-api (API-key) auth.

apply_archive_guard() wires guard_trust_archive — which depends on
get_current_user (session auth) — onto every mutating {trust_id} route.
The admin vault upload is the one admin-api route in that shape, so the guard
ran BEFORE the route's own Depends(verify_api_key) and every key-authenticated
upload died with 401 "Not authenticated" in prod (2026-09-22 .. 2026-12-28).

These tests build the real router + real guard exactly as server startup does.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("ADMIN_API_KEY", "test-admin-key-not-a-secret")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-not-real")
os.environ.setdefault("JWT_ALGORITHM", "HS256")

USER, TRUST = "user_admin_upload", "trust_admin_upload"
URL = f"/api/admin-api/users/{USER}/trusts/{TRUST}/vault/upload"
PDF = ("file", ("decl.pdf", b"%PDF-1.4 test", "application/pdf"))


class _NullColl:
    async def find_one(self, *a, **k):
        return None

    async def insert_one(self, *a, **k):
        raise AssertionError("admin upload must not write when user/trust is missing")


class _NullDB:
    def __getattr__(self, name):
        return _NullColl()


@pytest.fixture
def admin_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import routers.admin_api
    from services.trust_archive import apply_archive_guard

    routers_admin = routers.admin_api
    # Key is read at import time; make sure it matches what we send.
    routers_admin.ADMIN_API_KEY = os.environ["ADMIN_API_KEY"]
    routers_admin.db = _NullDB()
    routers_admin.rate_limit_store.clear()

    app = FastAPI()
    app.include_router(routers_admin.router, prefix="/api")
    apply_archive_guard(app)  # exactly what server.py startup does
    return TestClient(app, raise_server_exceptions=True)


def test_admin_upload_with_valid_key_is_not_session_rejected(admin_client):
    """Valid X-Admin-API-Key must reach the handler (its own 404 for a missing
    user) — never the session-auth 401 that the archive guard produced."""
    r = admin_client.post(
        URL,
        headers={"X-Admin-API-Key": os.environ["ADMIN_API_KEY"]},
        files=[PDF],
        data={"title": "Declaration of Trust", "category": "trust_instrument"},
    )
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "User not found"


def test_admin_upload_without_key_reports_the_key_error(admin_client):
    """No key: the response must be verify_api_key's own message, proving the
    route's key dependency — not get_current_user — is the first gate."""
    r = admin_client.post(URL, files=[PDF], data={"title": "t"})
    assert r.status_code == 401
    assert "X-Admin-API-Key" in r.json()["detail"]


def test_admin_upload_guard_not_wired_onto_admin_api_routes():
    """Structural guard: no admin-api route may carry the session-auth guard."""
    from fastapi import FastAPI
    import routers.admin_api
    import dependencies
    from services.trust_archive import apply_archive_guard

    app = FastAPI()
    app.include_router(routers.admin_api.router, prefix="/api")
    apply_archive_guard(app)

    for route in app.router.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/admin-api/"):
            continue
        deps = getattr(getattr(route, "dependant", None), "dependencies", None) or []
        for sub in deps:
            if sub.call is dependencies.guard_trust_archive:
                pytest.fail(f"session-auth archive guard wired onto admin-api route {path}")
