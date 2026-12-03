"""K7 Admin/health surface golden-path tests.

Covers /health + /api/health, one authenticated business op on a documented
dashboard/admin endpoint, and unauthorized rejection.
"""
import pytest

pytestmark = pytest.mark.golden


class TestAdminHealthSurface:
    def test_root_health_returns_ok(self, client):
        """GET /health returns 200 with expected keys."""
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "service" in data
        assert "db" in data

    def test_api_health_returns_ok(self, client):
        """GET /api/health returns 200 with expected keys."""
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert "service" in data
        assert "uptime" in data

    def test_authenticated_business_op_returns_contract(self, client, register_user, auth_headers):
        """GET /api/subscription/state is an authenticated business op returning its documented contract."""
        user = register_user(plan_type="forever_free")
        # Create a trust so the state reflects real data
        payload = {
            "name": "Health Surface Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["K7 Trustee"],
            "description": "Health",
            "review_cadence": "quarterly",
        }
        client.post("/api/trusts", json=payload, headers=auth_headers(user["token"]))
        resp = client.get("/api/subscription/state", headers=auth_headers(user["token"]))
        assert resp.status_code == 200
        data = resp.json()
        for key in ["plan_type", "status", "is_active", "is_read_only", "trust_count", "trust_limit"]:
            assert key in data, f"missing key {key} in subscription state response"

    def test_unauthorized_business_op_rejected(self, client):
        """GET /api/subscription/state without a token returns 401-class."""
        resp = client.get("/api/subscription/state")
        assert resp.status_code in (401, 403)
        assert "detail" in resp.json()
