"""K2 Trust lifecycle golden-path tests.

Covers create (exact body contract), read-back of all persisted fields,
update via PUT, and re-read proving persistence.
"""
import pytest

pytestmark = [pytest.mark.golden]


class TestTrustLifecycle:
    def test_create_trust_persists_all_fields(self, client, register_user, auth_headers):
        """POST /api/trusts with the documented body returns a TrustResponse and the DB keeps the fields."""
        user = register_user(plan_type="forever_free")
        name = "K2 Golden Trust"
        payload = {
            "name": name,
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-15",
            "trustees": ["K2 Trustee"],
            "authority_clause": "Sole and absolute",
            "successor_trustee_name": "K2 Successor",
            "successor_trustee_email": "successor@example.com",
            "grantor_name": "K2 Grantor",
            "attorney_name": "K2 Attorney",
            "cpa_name": "K2 CPA",
            "financial_advisor_name": "K2 Advisor",
            "description": "K2 lifecycle proof",
            "review_cadence": "quarterly",
            "ein": "123456789",
        }
        resp = client.post("/api/trusts", json=payload, headers=auth_headers(user["token"]))
        assert resp.status_code == 200
        created = resp.json()
        assert created["name"] == name
        assert created["trust_type"] == "revocable_living"
        assert created["jurisdiction"] == "UT"
        assert created["state_code"] == "UT"
        assert created["start_date"] == "2024-01-15"
        assert created["trustees"] == ["K2 Trustee"]
        assert created["authority_clause"] == "Sole and absolute"
        assert created["successor_trustee_name"] == "K2 Successor"
        assert created["grantor_name"] == "K2 Grantor"
        assert created["ein"] == "12-3456789"
        assert created["user_id"] == user["user_id"]
        assert "trust_id" in created
        assert "created_at" in created

        # Read it back
        trust_id = created["trust_id"]
        get_resp = client.get(f"/api/trusts/{trust_id}", headers=auth_headers(user["token"]))
        assert get_resp.status_code == 200
        fetched = get_resp.json()
        for key in ["name", "trust_type", "jurisdiction", "state_code", "start_date",
                    "trustees", "authority_clause", "successor_trustee_name",
                    "successor_trustee_email", "grantor_name", "attorney_name",
                    "cpa_name", "financial_advisor_name", "description", "ein"]:
            assert fetched[key] == created[key], f"field {key} did not survive persistence"

    def test_update_trust_persists_change(self, client, register_user, auth_headers):
        """PUT /api/trusts/{id} updates a field and re-read shows the new value."""
        user = register_user(plan_type="forever_free")
        payload = {
            "name": "Before Update",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["K2 Trustee"],
            "description": "Before",
            "review_cadence": "quarterly",
        }
        create_resp = client.post("/api/trusts", json=payload, headers=auth_headers(user["token"]))
        assert create_resp.status_code == 200
        trust = create_resp.json()
        trust_id = trust["trust_id"]

        update_payload = {
            "name": "After Update",
            "description": "Updated by K2",
            "review_cadence": "annual",
        }
        resp = client.put(f"/api/trusts/{trust_id}", json=update_payload, headers=auth_headers(user["token"]))
        assert resp.status_code == 200
        updated = resp.json()
        assert updated["name"] == "After Update"
        assert updated["description"] == "Updated by K2"
        assert updated["review_cadence"] == "annual"

        get_resp = client.get(f"/api/trusts/{trust_id}", headers=auth_headers(user["token"]))
        assert get_resp.status_code == 200
        fetched = get_resp.json()
        assert fetched["name"] == "After Update"
        assert fetched["description"] == "Updated by K2"
        assert fetched["review_cadence"] == "annual"

    def test_trust_creation_limit_enforced(self, client, register_user, auth_headers):
        """Second trust create for a forever_free user returns the documented 403-class limit error."""
        user = register_user(plan_type="forever_free")
        first_payload = {
            "name": "First Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["K2 Trustee"],
            "description": "First",
            "review_cadence": "quarterly",
        }
        first = client.post("/api/trusts", json=first_payload, headers=auth_headers(user["token"]))
        assert first.status_code == 200

        second_payload = {
            "name": "Second Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["K2 Trustee"],
            "description": "Second",
            "review_cadence": "quarterly",
        }
        second = client.post("/api/trusts", json=second_payload, headers=auth_headers(user["token"]))
        assert second.status_code in (402, 403)
        detail = second.json().get("detail", "")
        assert "limit" in detail.lower() or "plan" in detail.lower() or "upgrade" in detail.lower()

    def test_list_trusts_excludes_others(self, client, register_user, auth_headers):
        """GET /api/trusts returns only the caller's trusts."""
        user_a = register_user(plan_type="estate")
        user_b = register_user(plan_type="estate")
        t_a = client.post(
            "/api/trusts",
            json={
                "name": "A Trust",
                "trust_type": "revocable_living",
                "jurisdiction": "UT",
                "state_code": "UT",
                "start_date": "2024-01-01",
                "trustees": ["A"],
                "description": "A",
                "review_cadence": "quarterly",
            },
            headers=auth_headers(user_a["token"]),
        ).json()
        client.post(
            "/api/trusts",
            json={
                "name": "B Trust",
                "trust_type": "revocable_living",
                "jurisdiction": "UT",
                "state_code": "UT",
                "start_date": "2024-01-01",
                "trustees": ["B"],
                "description": "B",
                "review_cadence": "quarterly",
            },
            headers=auth_headers(user_b["token"]),
        )

        list_resp = client.get("/api/trusts", headers=auth_headers(user_a["token"]))
        assert list_resp.status_code == 200
        items = list_resp.json()
        assert len(items) == 1
        assert items[0]["trust_id"] == t_a["trust_id"]
