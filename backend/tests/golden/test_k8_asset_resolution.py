"""K8 Per-asset resolution golden-path tests (Phase 1, 2026-12-08).

Covers the 4 new endpoints against the real FastAPI app + isolated MongoDB:
  GET  /api/schedule-a/{item_id}/resolution           (render + pin draft)
  POST /api/schedule-a/{item_id}/resolution/execute   (user-assertion record)
  GET  /api/schedule-a/{item_id}/resolution/download  (pinned bytes / 410)
  GET  /api/schedule-a/{item_id}/resolution/history   (print/execute/void)
"""
import base64
import hashlib

import pytest

pytestmark = [pytest.mark.golden]


def _make_asset(client, headers, trust_id, category="real_property"):
    resp = client.post(
        "/api/schedule-a",
        json={
            "trust_id": trust_id,
            "category": category,
            "description": "K8 Golden Asset",
            "identifier": "K8-ID",
            "location": "K8 Location",
            "approximate_value": 42000.0,
            "date_conveyed": "2026-01-15",
            "notes": "golden k8",
        },
        headers=headers,
    )
    assert resp.status_code == 200, f"asset create failed: {resp.text}"
    return resp.json()


class TestAssetResolution:
    def test_render_execute_download_history_flow(self, client, register_user, auth_headers, create_trust):
        user = register_user(plan_type="estate")
        headers = auth_headers(user["token"])
        trust = create_trust(token=user["token"])
        asset = _make_asset(client, headers, trust["trust_id"])
        item_id = asset["item_id"]
        # New asset starts with no resolution
        assert asset["resolution_status"] == "none"
        assert asset["resolution_draft_version"] == 0

        # 1) Render → draft + pinned hash + base64 PDF
        render = client.get(f"/api/schedule-a/{item_id}/resolution", headers=headers)
        assert render.status_code == 200, render.text
        draft = render.json()
        assert draft["state"] == "draft"
        assert draft["draft_version"] == 1
        pdf_bytes = base64.b64decode(draft["pdf_base64"])
        assert pdf_bytes.startswith(b"%PDF")
        assert hashlib.sha256(pdf_bytes).hexdigest() == draft["pdf_hash"]

        # 2) Execute requires explicit confirmation
        bad = client.post(
            f"/api/schedule-a/{item_id}/resolution/execute",
            json={"executed_by": "Golden Trustee", "confirm_user_assertion": False},
            headers=headers,
        )
        assert bad.status_code == 400

        execute = client.post(
            f"/api/schedule-a/{item_id}/resolution/execute",
            json={
                "executed_at": "2026-12-08",
                "executed_by": "Golden Trustee",
                "confirm_user_assertion": True,
            },
            headers=headers,
        )
        assert execute.status_code == 200, execute.text
        executed = execute.json()
        assert executed["state"] == "executed"
        assert executed["executed_at"] == "2026-12-08"
        assert executed["label"] == "resolution_executed_recorded (user assertion)"

        # 3) Download serves the pinned executed PDF, hash-verified
        download = client.get(f"/api/schedule-a/{item_id}/resolution/download", headers=headers)
        assert download.status_code == 200
        assert download.headers["content-type"] == "application/pdf"
        assert hashlib.sha256(download.content).hexdigest() == executed["pdf_hash"]

        # 4) History shows print + executed_recorded, newest first
        history = client.get(f"/api/schedule-a/{item_id}/resolution/history", headers=headers)
        assert history.status_code == 200
        body = history.json()
        assert body["resolution_status"] == "executed"
        assert body["stale"] is False
        events = [e["event"] for e in body["events"]]
        assert "executed_recorded" in events
        assert "printed" in events

        # 5) Asset edit → stale flag, pin NOT mutated
        edit = client.put(
            f"/api/schedule-a/{item_id}",
            json={"description": "K8 Golden Asset (edited)"},
            headers=headers,
        )
        assert edit.status_code == 200
        assert edit.json()["resolution_stale"] is True
        assert edit.json()["resolution_status"] == "executed"
        history2 = client.get(f"/api/schedule-a/{item_id}/resolution/history", headers=headers)
        assert history2.json()["stale"] is True
        # Pinned bytes still served unchanged after the edit
        download2 = client.get(f"/api/schedule-a/{item_id}/resolution/download", headers=headers)
        assert hashlib.sha256(download2.content).hexdigest() == executed["pdf_hash"]

    def test_download_404_before_any_print(self, client, register_user, auth_headers, create_trust):
        user = register_user(plan_type="estate")
        headers = auth_headers(user["token"])
        trust = create_trust(token=user["token"])
        asset = _make_asset(client, headers, trust["trust_id"])
        resp = client.get(f"/api/schedule-a/{asset['item_id']}/resolution/download", headers=headers)
        assert resp.status_code == 404

    def test_cross_tenant_resolution_isolation(self, client, register_user, auth_headers, create_trust):
        owner = register_user(plan_type="estate")
        other = register_user(plan_type="estate")
        trust = create_trust(token=owner["token"])
        asset = _make_asset(client, auth_headers(owner["token"]), trust["trust_id"])
        for method, path in (
            ("GET", f"/api/schedule-a/{asset['item_id']}/resolution"),
            ("GET", f"/api/schedule-a/{asset['item_id']}/resolution/download"),
            ("GET", f"/api/schedule-a/{asset['item_id']}/resolution/history"),
            ("POST", f"/api/schedule-a/{asset['item_id']}/resolution/execute"),
        ):
            resp = client.request(
                method, path, headers=auth_headers(other["token"]),
                json={"executed_by": "X", "confirm_user_assertion": True} if method == "POST" else None,
            )
            assert resp.status_code == 404, f"{method} {path} leaked across tenants: {resp.status_code}"

    def test_currency_asset_resolution_includes_exchange_clause(self, client, register_user, auth_headers, create_trust):
        user = register_user(plan_type="estate")
        headers = auth_headers(user["token"])
        trust = create_trust(token=user["token"])
        asset = _make_asset(client, headers, trust["trust_id"], category="financial_accounts")
        render = client.get(f"/api/schedule-a/{asset['item_id']}/resolution", headers=headers)
        assert render.status_code == 200
        pdf_bytes = base64.b64decode(render.json()["pdf_base64"])
        try:
            import io
            from pypdf import PdfReader
            text = " ".join(PdfReader(io.BytesIO(pdf_bytes)).pages[0].extract_text().split())
        except ImportError:
            pytest.skip("pypdf unavailable")
        assert "exchange the asset" in text
        assert "the trustee estimates the approximate fair market value at" in text
        # DRAFT watermark overlay is present in the content stream pre-execution
        stream = PdfReader(io.BytesIO(pdf_bytes)).pages[0].get_contents().get_data()
        assert b"DRAFT" in stream
