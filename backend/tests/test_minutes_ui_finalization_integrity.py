"""Actual UI save/GET/PDF and guarded, retryable template finalization.

All network/provider work is mocked. PDFs are generated and extracted locally.
"""
import asyncio
import base64
import io
import os
import sys
from datetime import timezone

import mongomock_motor
import motor.motor_asyncio
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27999")
os.environ.setdefault("DB_NAME", "trustoffice_test_ui_minutes_integrity")
os.environ.setdefault("JWT_SECRET", "test-secret")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import database
import dependencies
from routers import minutes

OWNER = {"user_id": "owner_ui", "email": "owner@test.invalid"}
DELEGATE = {"user_id": "delegate_ui", "email": "delegate@test.invalid"}


@pytest.fixture
def app_db(monkeypatch):
    fresh = mongomock_motor.AsyncMongoMockClient()[os.environ["DB_NAME"]]
    for module in (database, dependencies, minutes):
        monkeypatch.setattr(module, "db", fresh)

    async def noop(*args, **kwargs):
        return None

    async def false_async(*args):
        return False

    monkeypatch.setattr(minutes, "auto_update_onboarding", noop)
    monkeypatch.setattr(minutes, "should_show_watermark", false_async)
    monkeypatch.setattr(minutes, "is_white_label", false_async)
    monkeypatch.setattr(minutes, "_state_compliance_pdf_block", noop)
    app = FastAPI()
    app.include_router(minutes.router, prefix="/api")

    async def owner():
        return OWNER

    app.dependency_overrides[dependencies.get_current_user] = owner
    app.dependency_overrides[dependencies.require_write_access] = owner
    app.dependency_overrides[minutes.get_current_user] = owner
    app.dependency_overrides[minutes.require_write_access] = owner
    asyncio.run(fresh.entities.insert_one({"entity_id": "entity_ui", "trust_id": "trust_ui", "user_id": "owner_ui", "name": "UI Test Trust"}))
    asyncio.run(fresh.trusts.insert_one({"trust_id": "trust_ui", "user_id": "owner_ui", "name": "UI Test Trust"}))
    return app, fresh


def _seed_bank(db, minutes_id="minutes_ui", user_id="owner_ui"):
    doc = {
        "minutes_id": minutes_id, "trust_id": "trust_ui", "user_id": user_id,
        "template_type": "bank_account_authorization", "status": "draft",
        "meeting_date": "2026-12-15", "created_at": "2026-12-15T00:00:00+00:00",
        "generated_document": "TRUST MINUTES\n\nAlice Trustee\nOriginal legal body.",
        "template_data": {
            "trustees_present": ["Alice Trustee", "Deleted Trustee"],
            "participants_text": "Alice Trustee, Deleted Trustee",
            "other_attendees_text": "", "bank_name": "Fixture Bank",
            "account_number": "9876", "account_type": "checking", "initial_deposit": "$2,560.00",
            # bank_account_authorization is now spec-gated: the resolution must name its
            # signatories explicitly rather than inherit them, so a fixture that omits them
            # would fail the completeness gate before reaching the validation under test.
            "authorized_signers": ["Alice Trustee"],
        },
    }
    asyncio.run(db.minutes_templates.insert_one(doc))
    return doc


def _pdf_text(response):
    assert response.status_code == 200, response.text
    data = base64.b64decode(response.json()["pdf_base64"])
    assert data.startswith(b"%PDF")
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


def test_exact_legacy_ui_save_get_and_both_pdfs(app_db):
    app, db = app_db
    record = _seed_bank(db)
    body = (
        "RESOLVED, that the trustees adopt this complete replacement legal record; "
        "the selected attendee alone is recorded as present, and every other name is removed. "
        "The trustees further direct that the linked bank account and Schedule A draft preserve "
        "the stated deposit, while this edited operative body controls all later PDF output."
    )
    assert len(body) > 200
    # Deliberately no generated_document top-level field: the legacy UI payload
    # sends the body as template_data.decisions_text and removes one attendee.
    payload = {"template_data": {
        **record["template_data"], "decisions_text": body,
        "participants_text": "Alice Trustee", "trustees_present": ["Alice Trustee"],
    }, "status": "finalized"}
    with TestClient(app) as client:
        saved = client.put(f"/api/minutes/{record['minutes_id']}", json=payload)
        assert saved.status_code == 200, saved.text
        stored = asyncio.run(db.minutes_templates.find_one({"minutes_id": record["minutes_id"]}))
        assert stored["generated_document"] == body
        assert stored["template_data"]["decisions_text"] == body
        assert stored["template_data"]["trustees_present"] == ["Alice Trustee"]
        fetched = client.get(f"/api/minutes/{record['minutes_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["decisions_text"] == body
        assert fetched.json()["participants_text"] == "Alice Trustee"
        for path in (f"/api/minutes/{record['minutes_id']}/pdf", f"/api/minutes-templates/{record['minutes_id']}/pdf"):
            pdf_text = _pdf_text(client.get(path))
            assert "RESOLVED, that the trustees adopt" in pdf_text
            assert "Original legal body" not in pdf_text
            assert "Deleted Trustee" not in pdf_text


def test_direct_minutes_finalization_failure_retry_and_existing_unfinalize(app_db, monkeypatch):
    app, db = app_db
    record = _seed_bank(db, "direct_minutes")
    direct = {**record, "status": "draft", "generated_content": record["generated_document"]}
    asyncio.run(db.minutes_templates.delete_one({"minutes_id": record["minutes_id"]}))
    asyncio.run(db.minutes_records.insert_one(direct))
    original = minutes._auto_create_draft_asset_from_minutes
    calls = 0

    async def fail_once(**kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise HTTPException(status_code=503, detail="Retryable direct asset failure")
        return await original(**kwargs)

    monkeypatch.setattr(minutes, "_auto_create_draft_asset_from_minutes", fail_once)
    with TestClient(app) as client:
        failure = client.put(f"/api/minutes/{record['minutes_id']}", json={"status": "finalized"})
        assert failure.status_code == 503
        assert asyncio.run(db.minutes_records.find_one({}))["status"] == "draft"
        success = client.put(f"/api/minutes/{record['minutes_id']}", json={
            "status": "finalized",
            "template_data": record["template_data"],
            "meeting_date": record["meeting_date"],
        })
        assert success.status_code == 200, success.text
        assert success.json()["draft_asset_created"] is True
        assert asyncio.run(db.bank_accounts.count_documents({})) == 1
        assert asyncio.run(db.schedule_a_items.count_documents({})) == 1
        amended = client.put(f"/api/minutes/{record['minutes_id']}", json={"status": "draft", "unfinalize_reason": "Documented amendment"})
        assert amended.status_code == 200, amended.text
        assert asyncio.run(db.minutes_version_history.count_documents({"action": "unfinalized"})) == 1
        assert asyncio.run(db.minutes_records.find_one({}))["status"] == "draft"


@pytest.mark.parametrize("endpoint", ["minutes", "minutes-templates"])
def test_finalize_failure_then_retry_and_final_edit_rejection(app_db, endpoint, monkeypatch):
    app, db = app_db
    record = _seed_bank(db, f"failure_{endpoint}")
    original = minutes._auto_create_draft_asset_from_minutes
    calls = 0

    async def fail_once(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise HTTPException(status_code=503, detail="Retryable asset write failure")
        return await original(*args, **kwargs)

    monkeypatch.setattr(minutes, "_auto_create_draft_asset_from_minutes", fail_once)
    with TestClient(app) as client:
        payload = {"status": "finalized"} if endpoint == "minutes" else {"status": "final"}
        failed = client.put(f"/api/{endpoint}/{record['minutes_id']}", json=payload)
        assert failed.status_code == 503
        assert asyncio.run(db.minutes_templates.find_one({"minutes_id": record["minutes_id"]}))["status"] == "draft"
        assert asyncio.run(db.schedule_a_items.count_documents({})) == 0
        success = client.put(f"/api/{endpoint}/{record['minutes_id']}", json=payload)
        assert success.status_code == 200, success.text
        assert success.json()["bank_account_id"]
        assert asyncio.run(db.bank_accounts.count_documents({})) == 1
        assert asyncio.run(db.schedule_a_items.count_documents({})) == 1
        assert asyncio.run(db.schedule_a_items.find_one({}))["approximate_value"] == 2560.00
        # Immutable body/snapshot, but status-only finalization remains retryable.
        edit = client.put(f"/api/{endpoint}/{record['minutes_id']}", json={"template_data": {"trustees_present": []}})
        assert edit.status_code == 403
        assert asyncio.run(db.minutes_templates.find_one({"minutes_id": record["minutes_id"]}))["template_data"]["trustees_present"] == ["Alice Trustee", "Deleted Trustee"]


def test_viewer_denial_precedes_any_write_on_both_routes(app_db, monkeypatch):
    app, db = app_db
    record = _seed_bank(db, "viewer_minutes")
    asyncio.run(db.org_members.insert_one({
        "member_id": "member_viewer", "user_id": "delegate_ui", "email": DELEGATE["email"], "status": "active",
    }))
    asyncio.run(db.trust_grants.insert_one({
        "trust_id": "trust_ui", "member_id": "member_viewer", "status": "active", "level": "viewer",
    }))
    monkeypatch.setenv("TOGGLE_INSTITUTION", "true")
    monkeypatch.setenv("TOGGLE_TRUST_PARTIES", "true")

    async def viewer_user():
        return DELEGATE

    async def deny(*args, **kwargs):
        raise HTTPException(status_code=403, detail={"code": "viewer_denied"})

    monkeypatch.setattr(minutes, "_apply_minutes_write_guards", deny)
    app.dependency_overrides[dependencies.require_write_access] = viewer_user
    app.dependency_overrides[minutes.require_write_access] = viewer_user
    with TestClient(app) as client:
        for endpoint in ("minutes", "minutes-templates"):
            result = client.put(f"/api/{endpoint}/{record['minutes_id']}", json={"template_data": {"trustees_present": []}})
            assert result.status_code == 403
            result = client.put(f"/api/{endpoint}/{record['minutes_id']}", json={"status": "finalized" if endpoint == "minutes" else "final"})
            assert result.status_code == 403
    assert asyncio.run(db.minutes_templates.find_one({"minutes_id": record["minutes_id"]}))["status"] == "draft"
    assert asyncio.run(db.bank_accounts.count_documents({})) == 0
    assert asyncio.run(db.schedule_a_items.count_documents({})) == 0


def test_delegated_preparer_can_edit_owner_record_without_cross_tenant_match(app_db, monkeypatch):
    """This test is about tenant isolation, not about any one template's
    completeness. It clears trustees_present and asserts the clear stuck, so it
    needs a template that has no spec gate — otherwise the completeness gate
    refuses the save before the isolation path is exercised. general_meeting is
    spec-ungated and meeting-shaped, which keeps the assertion meaningful.
    """
    app, db = app_db
    record = _seed_bank(db, "delegated_minutes")
    asyncio.run(db.minutes_templates.update_one(
        {"minutes_id": "delegated_minutes"}, {"$set": {"template_type": "general_meeting"}},
    ))

    async def preparer():
        return DELEGATE

    async def grant(*args, **kwargs):
        return {**DELEGATE, "org_grant": {"org_id": "org_test", "level": "preparer"}}
    monkeypatch.setattr(minutes, "_apply_minutes_write_guards", grant)
    app.dependency_overrides[dependencies.require_write_access] = preparer
    app.dependency_overrides[minutes.require_write_access] = preparer
    with TestClient(app) as client:
        result = client.put(f"/api/minutes-templates/{record['minutes_id']}", json={"template_data": {"trustees_present": []}})
        assert result.status_code == 200, result.text
    stored = asyncio.run(db.minutes_templates.find_one({"minutes_id": record["minutes_id"]}))
    assert stored["user_id"] == "owner_ui"
    assert stored["template_data"]["trustees_present"] == []
    assert stored["template_data"]["participants_text"] == ""
    assert stored["status"] == "draft"


@pytest.mark.parametrize("endpoint", ["minutes", "minutes-templates"])
@pytest.mark.parametrize("bank_data, expected_detail", [
    ({"bank_name": "Fixture Bank", "account_number": "12", "initial_deposit": "5.00"}, "last four"),
    ({"bank_name": "Fixture Bank", "account_number": "9876", "initial_deposit": "-5.00"}, "non-negative"),
])
def test_bank_validation_failure_is_not_final_and_has_no_asset_writes(app_db, endpoint, bank_data, expected_detail):
    app, db = app_db
    record = _seed_bank(db, f"invalid_{endpoint}_{len(bank_data['initial_deposit'])}")
    snapshot = {**record["template_data"], **bank_data}
    with TestClient(app) as client:
        response = client.put(f"/api/{endpoint}/{record['minutes_id']}", json={
            "template_data": snapshot, "status": "finalized" if endpoint == "minutes" else "final",
        })
        assert response.status_code == 422, response.text
        assert expected_detail in response.json()["detail"]
    assert asyncio.run(db.minutes_templates.find_one({"minutes_id": record["minutes_id"]}))["status"] == "draft"
    assert asyncio.run(db.minutes_templates.find_one({"minutes_id": record["minutes_id"]}))["template_data"]["account_number"] == "9876"
    assert asyncio.run(db.bank_accounts.count_documents({})) == 0
    assert asyncio.run(db.schedule_a_items.count_documents({})) == 0


@pytest.mark.parametrize("endpoint", ["minutes", "minutes-templates"])
def test_property_validation_failure_is_retryable_without_partial_writes(app_db, endpoint):
    app, db = app_db
    record = {
        "minutes_id": f"property_{endpoint}", "trust_id": "trust_ui", "user_id": "owner_ui",
        "template_type": "acceptance_of_property", "status": "draft", "meeting_date": "2026-12-15",
        "generated_document": "TRUST MINUTES\n\nAlice Trustee\nProperty review.",
        # A conveyance record cannot be generated without the grantor and the
        # conveyance date: the generator writes "[Grantor/Creator]" / "[Date]"
        # and the ban layer refuses those placeholders. This fixture supplied
        # neither, which went unnoticed only because acceptance_of_property had
        # no _SPEC_GATES entry, so the update path never regenerated. Both facts
        # are supplied here so the retry exercises a real generation.
        "template_data": {"trustees_present": ["Alice Trustee"], "add_to_schedule_a": True,
                          "property_description": "Synthetic property", "property_value": "invalid",
                          "grantor_name": "Alice Grantor", "conveyance_date": "2026-12-15"},
    }
    asyncio.run(db.minutes_templates.insert_one(record))
    with TestClient(app) as client:
        response = client.put(f"/api/{endpoint}/{record['minutes_id']}", json={"status": "finalized" if endpoint == "minutes" else "final"})
        assert response.status_code == 422, response.text
        assert "Property value" in response.json()["detail"]
        assert asyncio.run(db.schedule_a_items.count_documents({})) == 0
        response = client.put(f"/api/{endpoint}/{record['minutes_id']}", json={
            "template_data": {**record["template_data"], "property_value": "125.25"},
            "status": "finalized" if endpoint == "minutes" else "final",
        })
        assert response.status_code == 200, response.text
        assert asyncio.run(db.schedule_a_items.count_documents({"source_minutes_id": record["minutes_id"]})) == 1


def test_delegated_direct_finalize_uses_owner_and_rejects_late_edit(app_db, monkeypatch):
    app, db = app_db
    record = _seed_bank(db, "delegated_direct_integrity")
    direct = {**record, "status": "draft", "generated_content": record["generated_document"]}
    asyncio.run(db.minutes_templates.delete_one({"minutes_id": record["minutes_id"]}))
    asyncio.run(db.minutes_records.insert_one(direct))

    async def preparer():
        return DELEGATE

    async def grant(*args, **kwargs):
        return {**DELEGATE, "org_grant": {"org_id": "org_test", "level": "preparer"}}

    monkeypatch.setattr(minutes, "_apply_minutes_write_guards", grant)
    app.dependency_overrides[dependencies.require_write_access] = preparer
    app.dependency_overrides[minutes.require_write_access] = preparer
    with TestClient(app) as client:
        finalized = client.put(f"/api/minutes/{record['minutes_id']}", json={
            "status": "finalized", "template_data": record["template_data"],
            "meeting_date": record["meeting_date"],
        })
        assert finalized.status_code == 200, finalized.text
        assert finalized.json()["bank_account_created"] is True
        assert asyncio.run(db.minutes_records.find_one({}))["status"] == "finalized"
        assert asyncio.run(db.bank_accounts.find_one({}))["user_id"] == "owner_ui"
        assert asyncio.run(db.schedule_a_items.find_one({}))["user_id"] == "owner_ui"
        late_edit = client.put(f"/api/minutes/{record['minutes_id']}", json={"decisions_text": "late content"})
        assert late_edit.status_code == 403


def test_direct_record_content_write_cannot_overwrite_concurrent_finalization(app_db):
    """Mongomock-level guard; the same race is proven separately on real Mongo."""
    app, db = app_db
    record = _seed_bank(db, "direct_race_integrity")
    direct = {**record, "status": "draft", "generated_content": record["generated_document"]}
    asyncio.run(db.minutes_templates.delete_one({"minutes_id": record["minutes_id"]}))
    asyncio.run(db.minutes_records.insert_one(direct))
    with TestClient(app) as client:
        finalized = client.put(f"/api/minutes/{record['minutes_id']}", json={"status": "finalized"})
        assert finalized.status_code == 200, finalized.text
        late_edit = client.put(f"/api/minutes/{record['minutes_id']}", json={"decisions_text": "stale content"})
        assert late_edit.status_code == 403, late_edit.text
    stored = asyncio.run(db.minutes_records.find_one({"minutes_id": record["minutes_id"]}))
    assert stored["status"] == "finalized"
    assert stored["generated_content"] != "stale content"


def test_delegate_annual_review_checks_owner_schedule_a_assets(app_db, monkeypatch):
    app, db = app_db
    old_date = minutes.datetime

    class BeforeYearEnd(old_date):
        @classmethod
        def now(cls, tz=None):
            return old_date(2026, 12, 15, tzinfo=timezone.utc)

    monkeypatch.setattr(minutes, "datetime", BeforeYearEnd)
    record = {
        "minutes_id": "annual_delegate_ownership", "trust_id": "trust_ui", "user_id": "owner_ui",
        "template_type": "annual_review", "status": "draft", "meeting_date": "2025-06-15",
        "generated_document": "TRUST MINUTES\nAnnual review.", "template_data": {
            "fiscal_year": "2025", "annual_review_items": [{"item_id": "owner_asset", "status": "unchanged"}],
        },
    }
    asyncio.run(db.minutes_templates.insert_one(record))
    asyncio.run(db.schedule_a_items.insert_one({
        "item_id": "owner_asset", "trust_id": "trust_ui", "user_id": "owner_ui", "status": "active",
    }))

    async def preparer():
        return DELEGATE

    async def grant(*args, **kwargs):
        return {**DELEGATE, "org_grant": {"org_id": "org_test", "level": "preparer"}}

    monkeypatch.setattr(minutes, "_apply_minutes_write_guards", grant)
    app.dependency_overrides[dependencies.require_write_access] = preparer
    app.dependency_overrides[minutes.require_write_access] = preparer
    with TestClient(app) as client:
        result = client.put(f"/api/minutes-templates/{record['minutes_id']}", json={"status": "final"})
        assert result.status_code == 200, result.text
    assert asyncio.run(db.minutes_templates.find_one({}))["status"] == "final"


def test_delegate_annual_review_rejects_omitted_owner_asset(app_db, monkeypatch):
    app, db = app_db
    old_date = minutes.datetime

    class BeforeYearEnd(old_date):
        @classmethod
        def now(cls, tz=None):
            return old_date(2026, 12, 15, tzinfo=timezone.utc)

    monkeypatch.setattr(minutes, "datetime", BeforeYearEnd)
    record = {
        "minutes_id": "annual_delegate_omitted_asset", "trust_id": "trust_ui", "user_id": "owner_ui",
        "template_type": "annual_review", "status": "draft", "meeting_date": "2025-06-15",
        "generated_document": "TRUST MINUTES\nAnnual review.", "template_data": {
            "fiscal_year": "2025", "annual_review_items": [],
        },
    }
    asyncio.run(db.minutes_templates.insert_one(record))
    asyncio.run(db.schedule_a_items.insert_one({
        "item_id": "owner_asset_omitted", "trust_id": "trust_ui", "user_id": "owner_ui", "status": "active",
    }))

    async def preparer():
        return DELEGATE

    async def grant(*args, **kwargs):
        return {**DELEGATE, "org_grant": {"org_id": "org_test", "level": "preparer"}}

    monkeypatch.setattr(minutes, "_apply_minutes_write_guards", grant)
    app.dependency_overrides[dependencies.require_write_access] = preparer
    app.dependency_overrides[minutes.require_write_access] = preparer
    with TestClient(app) as client:
        result = client.put(f"/api/minutes-templates/{record['minutes_id']}", json={"status": "final"})
        assert result.status_code == 422, result.text
        assert "owner_asset_omitted" in str(result.json()["detail"])
    assert asyncio.run(db.minutes_templates.find_one({}))["status"] == "draft"
