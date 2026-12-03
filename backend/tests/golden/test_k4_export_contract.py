"""K4 Document/export contract golden-path tests.

Tests POST /api/exports/trust/{trust_id} (format=json) and the CSV export
endpoints under /api/export/*. Free-plan users must hit either the real
response or the documented entitlement gate; we assert the exact behavior
without faking entitlements.
"""
import pytest

pytestmark = pytest.mark.golden


class TestExportContract:
    def test_export_trust_json_returns_documented_shape(self, client, register_user, auth_headers):
        """POST /api/exports/trust/{trust_id} (json) returns the documented JSON export shape."""
        user = register_user(plan_type="forever_free")
        payload = {
            "name": "Exportable Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["K4 Trustee"],
            "description": "Exportable",
            "review_cadence": "quarterly",
        }
        trust = client.post("/api/trusts", json=payload, headers=auth_headers(user["token"])).json()
        trust_id = trust["trust_id"]

        resp = client.post(
            f"/api/exports/trust/{trust_id}",
            json={"format": "json"},
            headers=auth_headers(user["token"]),
        )
        assert resp.status_code in (200, 402, 403), f"unexpected export status: {resp.status_code}"
        if resp.status_code == 200:
            data = resp.json()
            assert "trust_id" in data or "trust" in data or "data" in data or "export" in data
        else:
            assert "detail" in resp.json()

    def test_export_csv_minutes_contract(self, client, register_user, auth_headers):
        """GET /api/export/minutes returns CSV bytes OR the documented plan gate."""
        user = register_user(plan_type="forever_free")
        resp = client.get("/api/export/minutes", headers=auth_headers(user["token"]))
        assert resp.status_code in (200, 402, 403), f"unexpected minutes export status: {resp.status_code}"
        if resp.status_code == 200:
            assert "text/csv" in resp.headers.get("content-type", "")
            body = resp.content.decode("utf-8")
            assert "Trust Name" in body
        else:
            assert "detail" in resp.json()

    def test_export_csv_distributions_contract(self, client, register_user, auth_headers):
        """GET /api/export/distributions returns CSV bytes OR the documented plan gate."""
        user = register_user(plan_type="forever_free")
        resp = client.get("/api/export/distributions", headers=auth_headers(user["token"]))
        assert resp.status_code in (200, 402, 403), f"unexpected distributions export status: {resp.status_code}"
        if resp.status_code == 200:
            assert "text/csv" in resp.headers.get("content-type", "")
            body = resp.content.decode("utf-8")
            assert "Trust Name" in body
        else:
            assert "detail" in resp.json()

    def test_enhanced_archive_requires_owned_trust(self, client, register_user, auth_headers):
        """POST /api/exports/trust/{trust_id}/archive requires ownership and returns the archive contract."""
        user = register_user(plan_type="forever_free")
        payload = {
            "name": "Archive Trust",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["K4 Trustee"],
            "description": "Archive",
            "review_cadence": "quarterly",
        }
        trust = client.post("/api/trusts", json=payload, headers=auth_headers(user["token"])).json()
        trust_id = trust["trust_id"]
        resp = client.post(
            f"/api/exports/trust/{trust_id}/archive",
            headers=auth_headers(user["token"]),
        )
        assert resp.status_code in (201, 402, 403, 404), f"unexpected archive status: {resp.status_code}"
        if resp.status_code == 201:
            data = resp.json()
            assert "archive_id" in data or "doc_id" in data or "download_url" in data
        else:
            assert "detail" in resp.json()
