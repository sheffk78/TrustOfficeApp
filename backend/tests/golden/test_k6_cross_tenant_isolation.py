"""K6 Cross-tenant isolation golden-path tests.

Account A creates trust T1. Account B's list must not include T1; direct GET
and a sub-resource (beneficiary list) must reject access.
"""
import pytest

pytestmark = pytest.mark.golden


class TestCrossTenantIsolation:
    def test_account_b_list_does_not_include_account_a_trust(self, client, register_user, auth_headers):
        """GET /api/trusts for B must not include A's trust."""
        user_a = register_user(plan_type="estate")
        user_b = register_user(plan_type="estate")
        t_a_payload = {
            "name": "A Private Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["A"],
            "description": "A",
            "review_cadence": "quarterly",
        }
        t_a = client.post("/api/trusts", json=t_a_payload, headers=auth_headers(user_a["token"])).json()

        b_list = client.get("/api/trusts", headers=auth_headers(user_b["token"]))
        assert b_list.status_code == 200
        trust_ids = {t["trust_id"] for t in b_list.json()}
        assert t_a["trust_id"] not in trust_ids

    def test_account_b_cannot_read_account_a_trust(self, client, register_user, auth_headers):
        """GET /api/trusts/{T1id} as B returns 403/404 per router code."""
        user_a = register_user(plan_type="estate")
        user_b = register_user(plan_type="estate")
        t_a_payload = {
            "name": "A Protected Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["A"],
            "description": "A",
            "review_cadence": "quarterly",
        }
        t_a = client.post("/api/trusts", json=t_a_payload, headers=auth_headers(user_a["token"])).json()

        resp = client.get(f"/api/trusts/{t_a['trust_id']}", headers=auth_headers(user_b["token"]))
        assert resp.status_code in (403, 404)
        assert "detail" in resp.json()

    def test_account_b_cannot_read_account_a_sub_resource(self, client, register_user, auth_headers):
        """GET /api/beneficiaries?trust_id=T1 as B returns 403/404/empty."""
        user_a = register_user(plan_type="estate")
        user_b = register_user(plan_type="estate")
        t_a_payload = {
            "name": "A Sub-Resource Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["A"],
            "description": "A",
            "review_cadence": "quarterly",
        }
        t_a = client.post("/api/trusts", json=t_a_payload, headers=auth_headers(user_a["token"])).json()

        resp = client.get(f"/api/beneficiaries/dashboard?trust_id={t_a['trust_id']}", headers=auth_headers(user_b["token"]))
        assert resp.status_code in (200, 403, 404)
        if resp.status_code == 200:
            assert resp.json()["beneficiaries"] == []
        else:
            assert "detail" in resp.json()

    def test_account_b_cannot_update_account_a_trust(self, client, register_user, auth_headers):
        """PUT /api/trusts/{T1id} as B returns 403/404."""
        user_a = register_user(plan_type="estate")
        user_b = register_user(plan_type="estate")
        t_a_payload = {
            "name": "A Immutable Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["A"],
            "description": "A",
            "review_cadence": "quarterly",
        }
        t_a = client.post("/api/trusts", json=t_a_payload, headers=auth_headers(user_a["token"])).json()

        resp = client.put(
            f"/api/trusts/{t_a['trust_id']}",
            json={"name": "Hacked"},
            headers=auth_headers(user_b["token"]),
        )
        assert resp.status_code in (403, 404)
        assert "detail" in resp.json()
