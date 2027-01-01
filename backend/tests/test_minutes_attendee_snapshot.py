"""Regression tests for one explicit trustee-attendee snapshot across minutes I/O.

Pure in-process; no production/local server, customer account, network or writes.
The pre-fix flow deleted an attendee in the form but sent only
participants=[], then generated from trust.trustees and ignored
trustees_present in the initial-meeting renderer.
"""
import asyncio
import base64
import copy
import json
import os
from pathlib import Path
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_minutes_attendee_snapshot")
os.environ.setdefault("JWT_SECRET", "test-secret-for-minutes-attendees")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi import HTTPException

# Ensure action modules are imported for registration, not for execution bypass.
import actions_seed  # noqa: F401
import dependencies
import utils.audit

import database
import action_layer
from action_layer import ActionContext, get_action
from models import MinutesTemplateCreate, MinutesTemplateUpdate
from routers import minutes as minutes_router

# The shared fixture intentionally stubs asset creation for attendee-only tests.
# Keep the real functions available to the explicit cross-lane regression below.
_REAL_AUTO_CREATE_DRAFT_ASSET = minutes_router._auto_create_draft_asset_from_minutes
_REAL_AUTO_CREATE_BANK_ACCOUNT = minutes_router._auto_create_bank_account_from_minutes


class FakeCollection:
    def __init__(self):
        self.documents = []
        # Match Motor's loop-bound laziness without a real DB: creating a
        # Future only when awaited keeps the fake bound to the active loop.
        async def delete_many(query):
            self.documents[:] = [doc for doc in self.documents if not self._matches(doc, query)]

        self.delete_many = delete_many

    @staticmethod
    def _matches(doc, query):
        for key, value in query.items():
            if isinstance(value, dict) and "$ne" in value:
                if doc.get(key) == value["$ne"]:
                    return False
            elif doc.get(key) != value:
                return False
        return True

    async def find_one(self, query, projection=None):
        doc = next((d for d in self.documents if self._matches(d, query)), None)
        return copy.deepcopy(doc) if doc is not None else None

    async def insert_one(self, doc):
        self.documents.append(copy.deepcopy(doc))

    async def update_one(self, query, update, upsert=False):
        matched = 0
        modified = 0
        for doc in self.documents:
            if self._matches(doc, query):
                matched += 1
                before = copy.deepcopy(doc)
                doc.update(copy.deepcopy(update.get("$set", {})))
                modified += int(doc != before)
        if upsert and not matched:
            self.documents.append({**copy.deepcopy(query), **copy.deepcopy(update.get("$setOnInsert", {}))})
        return type("UpdateResult", (), {
            "matched_count": matched,
            "modified_count": modified,
        })()

    async def count_documents(self, query):
        return sum(1 for doc in self.documents if self._matches(doc, query))


class FakeDB:
    def __init__(self):
        self._collections = {}

    def __getattr__(self, name):
        if name.startswith("_"):
            return object.__getattribute__(self, name)
        return self._collections.setdefault(name, FakeCollection())

    def __getitem__(self, name):
        return getattr(self, name)


USER = {"user_id": "user_fixture", "email": "fixture@invalid.test", "name": "Fixture"}
TRUST = {
    "trust_id": "trust_fixture",
    "user_id": USER["user_id"],
    "name": "Attendee Fixture Trust",
    "trustees": "Alice Trustee, Deleted Trustee",
    "jurisdiction": "UT",
    "start_date": "2024-01-01",
}


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDB()
    fake.trusts.documents.append(copy.deepcopy(TRUST))
    # Patch the imported client objects too: these suites restore the original
    # client on teardown, including after direct `asyncio.run` tests.
    for client_name in ("client", "async_client"):
        client = getattr(database, client_name, None)
        if client is not None:
            monkeypatch.setattr(client, "get_database", lambda _name: fake)
            monkeypatch.setattr(client, "get_default_database", lambda: fake)
    monkeypatch.setattr(database, "db", fake)
    monkeypatch.setattr(minutes_router, "db", fake)
    monkeypatch.setattr(minutes_router, "require_write_access", lambda: None)
    action_layer.register_all()
    assert get_action("generate-minutes") is not None

    async def noop(*args, **kwargs):
        return None

    async def false_async(*args, **kwargs):
        return False
    class WritableSubscription:
        is_read_only = False

    async def writable_subscription(_user_id):
        return WritableSubscription()

    async def audit_noop(*args, **kwargs):
        return None

    monkeypatch.setattr(dependencies, "get_subscription_state", writable_subscription)
    monkeypatch.setattr(utils.audit, "log_audit_event", audit_noop)
    async def _ensure(_trust_id, template_data):
        return template_data

    monkeypatch.setattr(minutes_router, "ensure_minute_number", _ensure)
    monkeypatch.setattr(minutes_router, "auto_update_onboarding", noop)
    monkeypatch.setattr(minutes_router, "_state_compliance_text_block", noop)
    monkeypatch.setattr(minutes_router, "_state_compliance_pdf_block", noop)
    monkeypatch.setattr(minutes_router, "_auto_create_draft_asset_from_minutes", noop)
    monkeypatch.setattr(minutes_router, "_auto_create_bank_account_from_minutes", noop)
    monkeypatch.setattr(minutes_router, "should_show_watermark", false_async)
    monkeypatch.setattr(minutes_router, "is_white_label", false_async)
    return fake


@pytest.mark.asyncio
async def test_deleted_attendee_stays_excluded_and_deposit_creates_one_schedule_a(fake_db, monkeypatch):
    """Exercise both lanes with the real reconciliation on the shared in-memory DB."""
    monkeypatch.setattr(minutes_router, "_auto_create_draft_asset_from_minutes", _REAL_AUTO_CREATE_DRAFT_ASSET)
    monkeypatch.setattr(minutes_router, "_auto_create_bank_account_from_minutes", _REAL_AUTO_CREATE_BANK_ACCOUNT)
    fake_db.entities.documents.append({
        "entity_id": "entity_fixture", "trust_id": TRUST["trust_id"],
        "user_id": USER["user_id"], "name": TRUST["name"],
    })
    request = MinutesTemplateCreate(
        trust_id=TRUST["trust_id"],
        template_type="bank_account_authorization",
        template_data={
            "meeting_date": "2024-01-02",
            "trustees_present": ["Alice Trustee"],
            "participants_text": "Alice Trustee",
            "bank_name": "Fixture Bank",
            "account_number": "9876",
            "account_type": "checking",
            "initial_deposit": "$2,560.00",
            # bank_account_authorization is spec-gated: the resolution must name its
            # signatories. Without them the completeness gate refuses the save before
            # the attendee-snapshot behaviour under test is reached.
            "authorized_signers": ["Alice Trustee"],
        },
    )
    created = await minutes_router.create_minutes_from_template(request, USER)
    assert created["template_data"]["trustees_present"] == ["Alice Trustee"]
    assert created["template_data"]["participants_text"] == "Alice Trustee"
    assert "Deleted Trustee" not in created["generated_document"]
    assert "$2,560.00" in created["generated_document"]

    update = minutes_router.MinutesTemplateUpdate(
        status="final",
        template_data=copy.deepcopy(created["template_data"]),
    )
    first = await minutes_router.update_minutes_template(created["minutes_id"], update, USER)
    assert first["status"] == "final"
    assert fake_db.minutes_templates.documents[0]["status"] == "final"
    assert first["draft_asset_created"] is True, (first, fake_db.entities.documents, fake_db.minutes_templates.documents)
    # An idempotent finalization retry is status-only; finalized content is immutable.
    second = await minutes_router.update_minutes_template(
        created["minutes_id"], minutes_router.MinutesTemplateUpdate(status="final"), USER,
    )
    accounts = [doc for doc in fake_db.bank_accounts.documents if doc.get("source_minutes_id") == created["minutes_id"]]
    assets = [doc for doc in fake_db.schedule_a_items.documents if doc.get("source_minutes_id") == created["minutes_id"]]
    assert len(accounts) == 1
    assert len(assets) == 1
    assert assets[0]["approximate_value"] == 2560.00
    assert assets[0]["bank_account_id"] == accounts[0]["account_id"]
    assert first["draft_asset_id"] == second["draft_asset_id"] == assets[0]["item_id"]
    assert first["bank_account_id"] == second["bank_account_id"] == accounts[0]["account_id"]


def test_action_generation_uses_selected_snapshot_not_settings(fake_db):
    """Shared generate-minutes action preserves an explicitly reduced attendee list."""
    async def generate():
        result = await action_layer.call_action(
            "generate-minutes",
            {
                "minutes_type": "initial_trustee_meeting",
                "meeting_date": "2026-12-15",
                "participants": ["Alice Trustee"],
                "template_data": {"trustees_present": ["Alice Trustee"]},
                "decisions": [],
            },
            user_id=USER["user_id"],
            trust_id=TRUST["trust_id"],
            user=USER,
            surface="ui",
        )
        assert result["ok"] is True, result
        return result

    result = asyncio.run(generate())
    result = result["result"]
    assert result["status"] == "draft"
    record = next(d for d in fake_db.minutes_templates.documents if d["minutes_id"] == result["minutes_id"])
    assert record["template_data"]["trustees_present"] == ["Alice Trustee"]
    assert "Alice Trustee" in result["generated_document"]
    assert "Deleted Trustee" not in result["generated_document"]
    assert result["template_data"]["trustees_present"] == ["Alice Trustee"]
    assert result["template_data"]["participants_text"] == "Alice Trustee"
    stored = asyncio.run(fake_db.minutes_templates.find_one({"minutes_id": result["minutes_id"]}))
    assert stored["template_data"]["trustees_present"] == ["Alice Trustee"]
    assert stored["template_data"]["participants_text"] == "Alice Trustee"


def test_initial_renderer_honors_snapshot_in_all_resolutions_and_signatures():
    """The self-contained initial-meeting generator must not re-read settings."""
    document = minutes_router.generate_initial_trustee_meeting_content(
        TRUST,
        {"trustees_present": ["Alice Trustee"], "meeting_date": "2026-12-15"},
    )
    assert "Alice Trustee" in document
    assert "Deleted Trustee" not in document
    assert document.count("Alice Trustee, Trustee") >= 2


def test_initial_renderer_distinguishes_missing_defaults_from_explicit_empty():
    """Legacy calls with no selection still default; an explicit empty selection stays empty."""
    defaulted = minutes_router.generate_initial_trustee_meeting_content(TRUST, {})
    explicit = minutes_router.generate_initial_trustee_meeting_content(
        TRUST, {"trustees_present": []},
    )
    assert "Alice Trustee" in defaulted
    assert "Deleted Trustee" in defaulted
    assert "[Trustee Name]" in explicit


def test_direct_create_read_update_and_final_pdf_share_snapshot(fake_db, monkeypatch):
    """Authorization remains user/trust-scoped while every persisted view uses one list."""
    async def exercise():
        created = await minutes_router.create_minutes_from_template(
            MinutesTemplateCreate(
                trust_id=TRUST["trust_id"],
                template_type="initial_trustee_meeting",
                template_data={
                    "trustees_present": ["Alice Trustee"],
                    "meeting_date": "2026-12-15",
                    "other_attendees_text": "Fixture Advisor",
                },
            ),
            USER,
        )
        mid = created["minutes_id"]
        fetched = await minutes_router.get_minutes_by_id(mid, USER)
        assert fetched.participants_text == "Alice Trustee"
        assert fetched.decisions_text == created["generated_document"]

        await minutes_router.update_minutes_template(
            mid,
            MinutesTemplateUpdate(template_data={
                "trustees_present": ["Alice Trustee"],
                "participants_text": "Alice Trustee",
                "other_attendees_text": "Fixture Advisor",
            }),
            USER,
        )
        updated = await minutes_router.get_minutes_by_id(mid, USER)
        assert updated.participants_text == "Alice Trustee"
        assert updated.other_attendees_text == "Fixture Advisor"

        class Request:
            async def json(self):
                return {"status": "finalized"}

        finalized = await minutes_router.update_minutes(mid, Request(), USER)
        assert finalized["message"] == "Minutes finalized"
        record = await fake_db.minutes_templates.find_one({"minutes_id": mid})
        assert record["template_data"]["trustees_present"] == ["Alice Trustee"]
        assert record["template_data"]["participants_text"] == "Alice Trustee"

        exported = await minutes_router.get_minutes_pdf(mid, USER)
        pdf_bytes = base64.b64decode(exported["pdf_base64"])
        assert pdf_bytes.startswith(b"%PDF")
        assert len(pdf_bytes) > 500
        from io import BytesIO
        from pypdf import PdfReader

        pdf_text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf_bytes)).pages)
        assert "Alice Trustee" in pdf_text
        assert "Fixture Advisor" in pdf_text
        assert "Deleted Trustee" not in pdf_text
        assert "FIRST ORGANIZATIONAL MEETING" in pdf_text
        assert fetched.participants_text == "Alice Trustee"
        assert "ATTESTATION" in fetched.decisions_text
        assert "Alice Trustee, Trustee" in fetched.decisions_text
        return record

    record = asyncio.run(exercise())
    assert "Deleted Trustee" not in record["generated_document"]


def test_template_pdf_renders_saved_document_without_resurrecting_deleted_attendee(fake_db):
    """The draft-preview PDF uses the exact saved generated document text."""
    record = {
        "minutes_id": "minutes_pdf_fixture",
        "trust_id": TRUST["trust_id"],
        "user_id": USER["user_id"],
        "template_type": "initial_trustee_meeting",
        "meeting_date": "2026-12-15",
        "status": "draft",
        "generated_document": "FIRST ORGANIZATIONAL MEETING MINUTES\nAlice Trustee only",
        "template_data": {"trustees_present": ["Alice Trustee"]},
    }
    fake_db.minutes_templates.documents.append(record)
    result = asyncio.run(minutes_router.get_minutes_template_pdf(record["minutes_id"], USER))
    pdf_bytes = base64.b64decode(result["pdf_base64"])
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 500
    from io import BytesIO
    from pypdf import PdfReader

    pdf_text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf_bytes)).pages)
    assert "Alice Trustee only" in pdf_text
    assert "Deleted Trustee" not in pdf_text


def test_all_generate_minutes_template_values_route_to_snapshot_contract(monkeypatch):
    """Advertised templates use the snapshot-aware route, not legacy generation."""
    from models import MinutesTemplateType, MinutesType
    captured = []
    legacy_called = False

    async def fake_template(*, template, user):
        captured.append((template.trust_id, template.template_type.value))
        return {"minutes_id": "minutes_routing_fixture", "status": "draft"}

    async def fake_legacy(*, minutes, background_tasks, user):
        nonlocal legacy_called
        legacy_called = True
        raise AssertionError("Template form submissions must not fall back to legacy generation")

    monkeypatch.setattr(minutes_router, "create_minutes_from_template", fake_template)
    monkeypatch.setattr(minutes_router, "create_minutes", fake_legacy)
    fake_db = FakeDB()
    fake_db.trusts.documents.append({
        "trust_id": TRUST["trust_id"], "user_id": USER["user_id"],
        "name": TRUST["name"], "status": "active",
    })
    async def audit_noop_for_contract(*args, **kwargs):
        return None

    monkeypatch.setattr(database, "db", fake_db)
    # The action layer logs an audit event through utils.audit's OWN `from database
    # import db` binding, which the line above does not touch. Without this the
    # insert runs on the real Motor client inside asyncio.run(), which caches this
    # test's loop on that shared client; asyncio.run() then closes the loop and
    # every later suite awaiting that client dies with "Event loop is closed"
    # (measured: both tests in test_minutes_template_edit_routing.py errored at
    # setup in the combined run and passed alone). Same stub the fake_db fixture
    # applies to utils.audit above.
    monkeypatch.setattr(utils.audit, "log_audit_event", audit_noop_for_contract)
    class WritableSubscription:
        is_read_only = False

    async def writable_subscription(_user_id):
        return WritableSubscription()

    monkeypatch.setattr(dependencies, "get_subscription_state", writable_subscription)
    action_layer.register_all()

    async def exercise():
        for template_type in MinutesTemplateType:
            if template_type == MinutesTemplateType.blank:
                continue
            result = await action_layer.call_action(
                "generate-minutes",
                {
                    "minutes_type": template_type.value,
                    "meeting_date": "2026-12-15",
                    "participants": ["Alice Trustee"],
                    "template_data": {"trustees_present": ["Alice Trustee"]},
                    "decisions": [],
                },
                user_id=USER["user_id"], trust_id=TRUST["trust_id"],
                user=USER, surface="ui",
            )
            assert result["ok"] is True, result

        general = await action_layer.call_action(
            "generate-minutes",
            {"minutes_type": "general", "meeting_date": "2026-12-15", "participants": ["Alice Trustee"], "template_data": {"trustees_present": ["Alice Trustee"]}, "decisions": []},
            user_id=USER["user_id"], trust_id=TRUST["trust_id"],
            user=USER, surface="ui",
        )
        assert general["ok"] is False
        assert "Unsupported template type" in json.dumps(general)

    asyncio.run(exercise())
    expected = [item.value for item in MinutesTemplateType if item != MinutesTemplateType.blank]
    assert captured == [(TRUST["trust_id"], value) for value in expected]
    assert legacy_called is False


def test_other_user_cannot_read_or_update_fixture_minutes(fake_db):
    record = {
        "minutes_id": "minutes_private_fixture",
        "trust_id": TRUST["trust_id"],
        "user_id": USER["user_id"],
        "template_type": "initial_trustee_meeting",
        "status": "draft",
        "template_data": {"trustees_present": ["Alice Trustee"]},
        "generated_document": "Alice Trustee",
        "created_at": "2026-12-15T00:00:00+00:00",
    }
    fake_db.minutes_templates.documents.append(record)
    stranger = {"user_id": "user_other", "email": "other@invalid.test"}

    with pytest.raises(HTTPException) as read_error:
        asyncio.run(minutes_router.get_minutes_by_id(record["minutes_id"], stranger))
    assert read_error.value.status_code == 404

    with pytest.raises(HTTPException) as update_error:
        asyncio.run(minutes_router.update_minutes_template(
            record["minutes_id"],
            MinutesTemplateUpdate(template_data={"trustees_present": ["Other User"]}),
            stranger,
        ))
    assert update_error.value.status_code == 404
    assert record["template_data"]["trustees_present"] == ["Alice Trustee"]
