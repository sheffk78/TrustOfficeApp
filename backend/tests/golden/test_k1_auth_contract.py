"""K1 Auth contract golden-path tests.

Covers: register disabled (checkout-first), login issues token,
wrong password -> 401-class, invalid token -> protected route rejects.
"""
import pytest
import uuid

pytestmark = [pytest.mark.golden]


class TestAuthContract:
    def test_register_is_disabled_checkout_first(self, client):
        """Direct signup is disabled; register returns 410 (checkout-first feature)."""
        resp = client.post(
            "/api/auth/register",
            json={
                "email": f"apie2e+{uuid.uuid4().hex[:8]}@example.com",
                "password": "TestPass123",
                "name": "Should Not Create",
            },
        )
        assert resp.status_code == 410
        data = resp.json()
        assert "detail" in data
        assert (
            "signup" in data["detail"].lower()
            or "disabled" in data["detail"].lower()
            or "checkout" in data["detail"].lower()
        )

    def test_login_issues_token_and_user_shape(self, client, register_user):
        """Login returns a Bearer token and the documented user fields."""
        user = register_user()
        resp = client.post(
            "/api/auth/login",
            json={"email": user["email"], "password": user["password"]},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "token" in data and isinstance(data["token"], str) and len(data["token"]) > 20
        assert "user" in data
        user_block = data["user"]
        assert user_block["user_id"] == user["user_id"]
        assert user_block["email"] == user["email"]
        assert "name" in user_block
        assert "is_admin" in user_block

    def test_wrong_password_returns_401(self, client, register_user):
        """Wrong password must return 401 and a generic invalid-credentials message."""
        user = register_user()
        resp = client.post(
            "/api/auth/login",
            json={"email": user["email"], "password": "WrongPassword999"},
        )
        assert resp.status_code == 401
        assert "invalid" in resp.json().get("detail", "").lower()

    def test_invalid_token_rejected_by_protected_route(self, client):
        """A garbage Bearer token must be rejected by /api/auth/me."""
        resp = client.get("/api/auth/me", headers={"Authorization": "Bearer invalidtoken123"})
        assert resp.status_code == 401

    def test_me_returns_authenticated_user(self, client, register_user, auth_headers):
        """/api/auth/me returns the authenticated user's core fields."""
        user = register_user()
        resp = client.get("/api/auth/me", headers=auth_headers(user["token"]))
        assert resp.status_code == 200
        data = resp.json()
        assert data["user_id"] == user["user_id"]
        assert data["email"] == user["email"]
        assert "name" in data
