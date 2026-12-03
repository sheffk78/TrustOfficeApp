"""K3 Beneficiary / association integrity golden-path tests.

Tests attaching a beneficiary to a trust via POST /api/beneficiaries/create,
reading it back via the trust-scoped list, and updating both the trust and
beneficiary while confirming the association survives.
"""
import pytest

pytestmark = [pytest.mark.golden]


class TestBeneficiaryAssociationIntegrity:
    def test_beneficiary_attached_to_trust_survives_both_updates(self, client, register_user, auth_headers):
        """Beneficiary created under a trust survives an update to the trust and to the beneficiary."""
        user = register_user(plan_type="forever_free")
        payload = {
            "name": "Beneficiary Parent Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["K3 Trustee"],
            "description": "Parent",
            "review_cadence": "quarterly",
        }
        create_resp = client.post("/api/trusts", json=payload, headers=auth_headers(user["token"]))
        assert create_resp.status_code == 200
        trust = create_resp.json()
        trust_id = trust["trust_id"]

        # Attach beneficiary via beneficiaries/create router
        payload = {
            "trust_id": trust_id,
            "name": "K3 Beneficiary",
            "email": "k3@example.com",
            "phone": "555-1234",
            "allocation_pct": 50.0,
            "holder_type": "individual",
            "notes": "K3 initial notes",
        }
        resp = client.post("/api/beneficiaries/create", json=payload, headers=auth_headers(user["token"]))
        assert resp.status_code == 200, f"create beneficiary failed: {resp.text}"
        created = resp.json()
        beneficiary_id = created["certificate_id"]
        assert created["holder_name"] == "K3 Beneficiary"
        assert created["trust_id"] == trust_id

        # Read back via dashboard (trust-scoped beneficiary list)
        dash_resp = client.get(f"/api/beneficiaries/dashboard?trust_id={trust_id}", headers=auth_headers(user["token"]))
        assert dash_resp.status_code == 200
        beneficiaries = dash_resp.json()["beneficiaries"]
        assert any(b["holder_name"] == "K3 Beneficiary" for b in beneficiaries)

        # Update the trust
        trust_update = {"description": "Trust updated after beneficiary added"}
        put_resp = client.put(f"/api/trusts/{trust_id}", json=trust_update, headers=auth_headers(user["token"]))
        assert put_resp.status_code == 200
        assert put_resp.json()["description"] == trust_update["description"]

        # Update the beneficiary contact info
        bene_update = {"email": "k3-updated@example.com", "phone": "555-9999", "notes": "K3 updated notes"}
        patch_resp = client.patch(f"/api/beneficiaries/{beneficiary_id}", json=bene_update, headers=auth_headers(user["token"]))
        assert patch_resp.status_code == 200, f"update beneficiary failed: {patch_resp.text}"

        # Re-read trust + beneficiary; association must still exist
        get_trust = client.get(f"/api/trusts/{trust_id}", headers=auth_headers(user["token"]))
        assert get_trust.status_code == 200
        assert get_trust.json()["description"] == trust_update["description"]

        dash_resp2 = client.get(f"/api/beneficiaries/dashboard?trust_id={trust_id}", headers=auth_headers(user["token"]))
        assert dash_resp2.status_code == 200
        beneficiaries2 = dash_resp2.json()["beneficiaries"]
        match = next((b for b in beneficiaries2 if b["holder_name"] == "K3 Beneficiary"), None)
        assert match is not None, "beneficiary association lost after trust update"
        assert match["email"] == "k3-updated@example.com"
        assert match["phone"] == "555-9999"
