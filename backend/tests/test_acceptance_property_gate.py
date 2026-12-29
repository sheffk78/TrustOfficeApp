"""
Tests for acceptance_of_property completeness gate in create_minutes_from_template.
"""
import os

# dependencies.py hard-requires these at import time — set dummies first.
os.environ.setdefault("JWT_SECRET", "test-secret-not-used-in-unit-tests")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")

import pytest
import asyncio

# Patch db before importing minutes router
import routers.minutes as minutes_mod


class FakeCollection:
    def __init__(self, items):
        self._items = items

    async def find_one(self, query, projection=None):
        for t in self._items:
            if t.get("trust_id") == query.get("trust_id") and t.get("user_id") == query.get("user_id"):
                return t
        return None

    async def insert_one(self, doc):
        self._items.append(doc)
        class R:
            inserted_id = "mock_id"
        return R()

    async def update_one(self, *args, **kwargs):
        pass


class FakeDB:
    def __init__(self):
        self._trusts = [{
            "trust_id": "trust_test",
            "user_id": "user_test",
            "name": "Test Trust",
            "trustees": "Alice Smith",
            "start_date": "2023-01-01",
        }]
        self._minutes = []
        self._schedule = []
        self.trusts = FakeCollection(self._trusts)
        self.minutes_templates = FakeCollection(self._minutes)
        self.schedule_a_items = FakeCollection(self._schedule)


@pytest.fixture
def fake_db():
    db = FakeDB()
    minutes_mod.db = db
    return db


@pytest.fixture
def user_ctx():
    return {"user_id": "user_test", "email": "test@example.com"}


async def _mock_state_compliance(*a, **kw):
    return ""


def _call_create(template_type, template_data, user):
    from models import MinutesTemplateCreate
    payload = MinutesTemplateCreate(
        trust_id="trust_test",
        template_type=template_type,
        template_data=template_data,
    )
    return asyncio.run(minutes_mod.create_minutes_from_template(payload, user))


class TestAcceptanceOfPropertyGate:
    def test_valid_multi_item_passes(self, fake_db, user_ctx, monkeypatch):
        async def _fake_ensure(tid, td):
            return td
        monkeypatch.setattr(minutes_mod, "ensure_minute_number", _fake_ensure)
        monkeypatch.setattr(minutes_mod, "generate_template_document", lambda *a, **kw: "MOCK DOC")
        async def _fake_onboarding(*a, **kw):
            pass
        monkeypatch.setattr(minutes_mod, "auto_update_onboarding", _fake_onboarding)
        monkeypatch.setattr(minutes_mod, "_state_compliance_text_block", _mock_state_compliance)
        result = _call_create("acceptance_of_property", {
            "meeting_date": "2025-01-01",
            "property_items": [
                {"property_description": "2004 Ford F-150", "property_value": 12500},
                {"property_description": "3 acres in Provo", "property_value": 35700},
            ],
        }, user_ctx)
        assert result["status"] == "draft"
        assert "minutes_id" in result

    def test_item_2_missing_description_422(self, fake_db, user_ctx, monkeypatch):
        async def _fake_ensure(tid, td):
            return td
        monkeypatch.setattr(minutes_mod, "ensure_minute_number", _fake_ensure)
        monkeypatch.setattr(minutes_mod, "generate_template_document", lambda *a, **kw: "MOCK DOC")
        async def _fake_onboarding(*a, **kw):
            pass
        monkeypatch.setattr(minutes_mod, "auto_update_onboarding", _fake_onboarding)
        monkeypatch.setattr(minutes_mod, "_state_compliance_text_block", _mock_state_compliance)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _call_create("acceptance_of_property", {
                "meeting_date": "2025-01-01",
                "property_items": [
                    {"property_description": "2004 Ford F-150", "property_value": 12500},
                    {"property_description": "", "property_value": 35700},
                ],
            }, user_ctx)
        assert ei.value.status_code == 422
        assert "item(s) 2" in str(ei.value.detail)

    def test_zero_value_422(self, fake_db, user_ctx, monkeypatch):
        async def _fake_ensure(tid, td):
            return td
        monkeypatch.setattr(minutes_mod, "ensure_minute_number", _fake_ensure)
        monkeypatch.setattr(minutes_mod, "generate_template_document", lambda *a, **kw: "MOCK DOC")
        async def _fake_onboarding(*a, **kw):
            pass
        monkeypatch.setattr(minutes_mod, "auto_update_onboarding", _fake_onboarding)
        monkeypatch.setattr(minutes_mod, "_state_compliance_text_block", _mock_state_compliance)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _call_create("acceptance_of_property", {
                "meeting_date": "2025-01-01",
                "property_items": [
                    {"property_description": "Desk", "property_value": 0},
                ],
            }, user_ctx)
        assert ei.value.status_code == 422
        assert "item(s) 1" in str(ei.value.detail)

    def test_legacy_single_blank_422(self, fake_db, user_ctx, monkeypatch):
        async def _fake_ensure(tid, td):
            return td
        monkeypatch.setattr(minutes_mod, "ensure_minute_number", _fake_ensure)
        monkeypatch.setattr(minutes_mod, "generate_template_document", lambda *a, **kw: "MOCK DOC")
        async def _fake_onboarding(*a, **kw):
            pass
        monkeypatch.setattr(minutes_mod, "auto_update_onboarding", _fake_onboarding)
        monkeypatch.setattr(minutes_mod, "_state_compliance_text_block", _mock_state_compliance)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _call_create("acceptance_of_property", {
                "meeting_date": "2025-01-01",
                "property_description": "",
                "property_value": "",
            }, user_ctx)
        assert ei.value.status_code == 422
        assert "The property is missing" in str(ei.value.detail)

    def test_legacy_single_present_passes(self, fake_db, user_ctx, monkeypatch):
        async def _fake_ensure(tid, td):
            return td
        monkeypatch.setattr(minutes_mod, "ensure_minute_number", _fake_ensure)
        monkeypatch.setattr(minutes_mod, "generate_template_document", lambda *a, **kw: "MOCK DOC")
        async def _fake_onboarding(*a, **kw):
            pass
        monkeypatch.setattr(minutes_mod, "auto_update_onboarding", _fake_onboarding)
        monkeypatch.setattr(minutes_mod, "_state_compliance_text_block", _mock_state_compliance)
        result = _call_create("acceptance_of_property", {
            "meeting_date": "2025-01-01",
            "property_description": "2004 Ford F-150",
            "property_value": 12500,
        }, user_ctx)
        assert result["status"] == "draft"
        assert "minutes_id" in result

    def test_multi_item_both_bad_reported(self, fake_db, user_ctx, monkeypatch):
        async def _fake_ensure(tid, td):
            return td
        monkeypatch.setattr(minutes_mod, "ensure_minute_number", _fake_ensure)
        monkeypatch.setattr(minutes_mod, "generate_template_document", lambda *a, **kw: "MOCK DOC")
        async def _fake_onboarding(*a, **kw):
            pass
        monkeypatch.setattr(minutes_mod, "auto_update_onboarding", _fake_onboarding)
        monkeypatch.setattr(minutes_mod, "_state_compliance_text_block", _mock_state_compliance)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _call_create("acceptance_of_property", {
                "meeting_date": "2025-01-01",
                "property_items": [
                    {"property_description": "", "property_value": 0},
                    {"property_description": "", "property_value": -1},
                ],
            }, user_ctx)
        assert ei.value.status_code == 422
        detail = str(ei.value.detail)
        assert "item(s) 1, 2" in detail


class TestConveyanceGateWidened:
    """Parent-review hardening (Kit 2026-12-09): desc always required on all
    4 conveyance types; value required when feeding Schedule A or acceptance."""

    @staticmethod
    def _patches(monkeypatch):
        async def _fake_ensure(tid, td):
            return td
        monkeypatch.setattr(minutes_mod, "ensure_minute_number", _fake_ensure)
        monkeypatch.setattr(minutes_mod, "generate_template_document", lambda *a, **kw: "MOCK DOC")
        async def _fake_onboarding(*a, **kw):
            pass
        monkeypatch.setattr(minutes_mod, "auto_update_onboarding", _fake_onboarding)
        monkeypatch.setattr(minutes_mod, "_state_compliance_text_block", _mock_state_compliance)

    def test_bill_of_sale_consideration_allowed_when_not_schedule_a(self, fake_db, user_ctx, monkeypatch):
        # $1-consideration conveyance excluded from Schedule A: no value is legit
        # The other facts are supplied because bill_of_sale now has a completeness
        # gate (specs/bill_of_sale.json); this test is about the VALUE rule only.
        self._patches(monkeypatch)
        result = _call_create("bill_of_sale", {
            "meeting_date": "2025-01-01",
            "grantor_name": "Marisol Vane",
            "trustees_present": ["Alan Chen"],
            "property_description": "Antique writing desk",
            "conveyance_date": "2025-01-01",
            "property_value": "",
            "add_to_schedule_a": False,
        }, user_ctx)
        assert result["status"] == "draft"

    def test_bill_of_sale_value_required_when_feeding_schedule_a(self, fake_db, user_ctx, monkeypatch):
        self._patches(monkeypatch)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _call_create("bill_of_sale", {
                "meeting_date": "2025-01-01",
                "grantor_name": "Marisol Vane",
                "trustees_present": ["Alan Chen"],
                "property_description": "Antique writing desk",
                "conveyance_date": "2025-01-01",
                "property_value": "",
                "add_to_schedule_a": True,
            }, user_ctx)
        assert ei.value.status_code == 422
        assert "Approximate Value" in str(ei.value.detail)

    def test_bill_of_sale_blank_description_422(self, fake_db, user_ctx, monkeypatch):
        # Description is always required — blank makes the resolution incomplete
        self._patches(monkeypatch)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _call_create("bill_of_sale", {
                "meeting_date": "2025-01-01",
                "property_description": "",
                "property_value": 500,
            }, user_ctx)
        assert ei.value.status_code == 422
        assert "Property Description" in str(ei.value.detail)

    def test_acceptance_value_required_even_without_schedule_a(self, fake_db, user_ctx, monkeypatch):
        # Jeff's named case: Accept Property always needs description + value
        self._patches(monkeypatch)
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            _call_create("acceptance_of_property", {
                "meeting_date": "2025-01-01",
                "property_description": "3 acres in Provo",
                "property_value": None,
                "add_to_schedule_a": False,
            }, user_ctx)
        assert ei.value.status_code == 422

    def test_general_assignment_desc_only_required_without_schedule_a(self, fake_db, user_ctx, monkeypatch):
        # Completeness gate supplies the mandatory facts; the assertion is that a
        # blank VALUE alone does not block a draft outside Schedule A.
        self._patches(monkeypatch)
        result = _call_create("general_assignment", {
            "meeting_date": "2025-01-01",
            "grantor_name": "Marisol Vane",
            "trustees_present": ["Alan Chen"],
            "property_description": "Assorted collectibles",
            "conveyance_date": "2025-01-01",
            "add_to_schedule_a": False,
        }, user_ctx)
        assert result["status"] == "draft"
