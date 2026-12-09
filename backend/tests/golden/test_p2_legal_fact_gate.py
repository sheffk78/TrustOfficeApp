"""Legal Fact Gate golden-path tests.

Covers: suggest->confirm, reject, cross-tenant isolation,
minutes 422 when unconfirmed critical fields exist,
auto-confirm threshold (confidence >=0.95, packet <90 days, never-confirmed-before).
"""
import pytest
import uuid
import asyncio
from datetime import datetime, timezone, timedelta

pytestmark = [pytest.mark.golden]


def _sync_db_client():
    import os
    from pymongo import MongoClient
    url = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017/trustoffice_golden_e2e")
    db_name = os.environ.get("DB_NAME", "trustoffice_golden_e2e")
    return MongoClient(url)[db_name]


class TestLegalFactGate:
    def test_suggest_then_confirm(self, client, register_user, auth_headers):
        user = register_user(plan_type="estate")
        h = auth_headers(user["token"])
        t_payload = {
            "name": "LF Gate Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["T"],
            "description": "D",
            "review_cadence": "quarterly",
        }
        t = client.post("/api/trusts", json=t_payload, headers=h)
        assert t.status_code == 200, t.text
        trust_id = t.json()["trust_id"]

        db = _sync_db_client()
        db.trust_legal_facts.insert_one({
            "fact_id": f"lfact_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user["user_id"],
            "field_key": "formation_date",
            "suggested_value": "2023-06-15",
            "confirmed_value": None,
            "source_type": "TDI_EXTRACTION",
            "confidence": 0.85,
            "status": "suggested",
            "source_metadata": {},
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "confirmed_at": None,
            "confirmed_by": None,
            "rejected_at": None,
            "rejected_by": None,
        })

        r = client.get(f"/api/trusts/{trust_id}/legal-facts", headers=h)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["trust_id"] == trust_id
        facts = data["facts"]
        assert any(f["field_key"] == "formation_date" and f["status"] == "suggested" for f in facts)

        c = client.post(
            f"/api/trusts/{trust_id}/legal-facts/formation_date/confirm",
            json={"confirmed_value": "2023-06-15"},
            headers=h,
        )
        assert c.status_code == 200, c.text
        cf = c.json()
        assert cf["status"] == "confirmed"
        assert cf["confirmed_value"] == "2023-06-15"
        assert cf["confirmed_by"] == user["user_id"]

    def test_suggest_then_reject(self, client, register_user, auth_headers):
        user = register_user(plan_type="estate")
        h = auth_headers(user["token"])
        t_payload = {
            "name": "LF Gate Trust R",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["T"],
            "description": "D",
            "review_cadence": "quarterly",
        }
        t = client.post("/api/trusts", json=t_payload, headers=h)
        assert t.status_code == 200, t.text
        trust_id = t.json()["trust_id"]

        db = _sync_db_client()
        db.trust_legal_facts.insert_one({
            "fact_id": f"lfact_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user["user_id"],
            "field_key": "ein",
            "suggested_value": "12-3456789",
            "confirmed_value": None,
            "source_type": "TDI_EXTRACTION",
            "confidence": 0.80,
            "status": "suggested",
            "source_metadata": {},
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "confirmed_at": None,
            "confirmed_by": None,
            "rejected_at": None,
            "rejected_by": None,
        })

        r = client.post(f"/api/trusts/{trust_id}/legal-facts/ein/reject", headers=h)
        assert r.status_code == 200, r.text
        rf = r.json()
        assert rf["status"] == "rejected"
        assert rf["rejected_by"] == user["user_id"]

    def test_cross_tenant_isolation(self, client, register_user, auth_headers):
        user_a = register_user(plan_type="estate")
        user_b = register_user(plan_type="estate")
        h_a = auth_headers(user_a["token"])
        h_b = auth_headers(user_b["token"])
        t_payload = {
            "name": "LF Iso Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["T"],
            "description": "D",
            "review_cadence": "quarterly",
        }
        t = client.post("/api/trusts", json=t_payload, headers=h_a)
        assert t.status_code == 200, t.text
        trust_id = t.json()["trust_id"]

        db = _sync_db_client()
        db.trust_legal_facts.insert_one({
            "fact_id": f"lfact_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user_a["user_id"],
            "field_key": "trust_type",
            "suggested_value": "family",
            "confirmed_value": None,
            "source_type": "TDI_EXTRACTION",
            "confidence": 0.80,
            "status": "suggested",
            "source_metadata": {},
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "confirmed_at": None,
            "confirmed_by": None,
            "rejected_at": None,
            "rejected_by": None,
        })

        r = client.get(f"/api/trusts/{trust_id}/legal-facts", headers=h_b)
        assert r.status_code in (403, 404)

        c = client.post(
            f"/api/trusts/{trust_id}/legal-facts/trust_type/confirm",
            json={"confirmed_value": "family"},
            headers=h_b,
        )
        assert c.status_code in (403, 404)

    def test_minutes_422_when_unconfirmed_critical_fields(self, client, register_user, auth_headers):
        user = register_user(plan_type="estate")
        h = auth_headers(user["token"])
        t_payload = {
            "name": "LF Minutes Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["T"],
            "description": "D",
            "review_cadence": "quarterly",
        }
        t = client.post("/api/trusts", json=t_payload, headers=h)
        assert t.status_code == 200, t.text
        trust_id = t.json()["trust_id"]

        db = _sync_db_client()
        db.trust_legal_facts.insert_one({
            "fact_id": f"lfact_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user["user_id"],
            "field_key": "formation_date",
            "suggested_value": "2023-06-15",
            "confirmed_value": None,
            "source_type": "TDI_EXTRACTION",
            "confidence": 0.80,
            "status": "suggested",
            "source_metadata": {},
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "confirmed_at": None,
            "confirmed_by": None,
            "rejected_at": None,
            "rejected_by": None,
        })

        payload = {
            "trust_id": trust_id,
            "minutes_type": "annual",
            "meeting_date": "2024-06-01",
            "participants_text": "Trustee",
            "decisions_text": "Approved",
            "status": "finalized",
        }
        r = client.post("/api/minutes", json=payload, headers=h)
        assert r.status_code == 422, f"Expected 422, got {r.status_code}: {r.text}"
        detail = r.json().get("detail", {})
        assert "fields" in detail
        assert "formation_date" in detail["fields"]

    def test_auto_confirm_threshold(self, client):
        # Use the WingPoint provision endpoint to trigger auto-confirm inline
        email = f"lfauto+{uuid.uuid4().hex[:8]}@example.com"
        provision_payload = {
            "email": email,
            "trust_name": "Auto Confirm Trust",
            "trust_type": "FAMILY_TRUST",
            "jurisdiction": "UT",
            "ein": "12-3456789",
            "trust_formation_date": "2024-01-15",
            "trustee_first_name": "Alice",
            "wingpoint_ref": f"wp_{uuid.uuid4().hex[:8]}",
            "source_package": "single_trust",
        }
        r = client.post(
            "/api/external/provision-trustoffice",
            json=provision_payload,
            headers={"Authorization": "Bearer e2e-external-key"},
        )
        assert r.status_code == 200, f"Provision failed: {r.text}"
        data = r.json()
        trust_id = data["trust_id"]

        db = _sync_db_client()
        facts = list(db.trust_legal_facts.find({"trust_id": trust_id}, {"_id": 0}))
        by_field = {f["field_key"]: f for f in facts}
        assert by_field["formation_date"]["status"] == "confirmed"
        assert by_field["formation_date"]["confirmed_value"] == "2024-01-15"
        assert by_field["ein"]["status"] == "confirmed"
        assert by_field["ein"]["confirmed_value"] == "12-3456789"
        assert by_field["trust_type"]["status"] == "confirmed"
        assert by_field["state"]["status"] == "confirmed"
        assert by_field["state"]["confirmed_value"] == "UT"
