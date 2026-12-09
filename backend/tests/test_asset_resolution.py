"""Phase 1 per-asset resolution — unit/integration tests (in-memory Mongo).

Covers the required acceptance paths:
  render → execute → download → stale flow
  DRAFT — NOT EXECUTED watermark present pre-execution, absent after
  hash pinning (deterministic render, executed bytes hash-verified)
  void-on-edit / reprint-after-execution auto-void with revision_of link
  410 Gone when the pinned vault file is missing
  no acknowledgment/seal schema fields or wording anywhere in the new module
"""
import base64
import hashlib
import io
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27999")
os.environ.setdefault("DB_NAME", "test_asset_resolution")
os.environ.setdefault("JWT_SECRET", "test-secret")

import mongomock_motor
import motor.motor_asyncio as motor_module

motor_module.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

from database import db  # noqa: E402
from routers import asset_resolution as ar  # noqa: E402


# ---------- fixtures ----------


@pytest.fixture(autouse=True)
async def clean_collections():
    for coll in ("schedule_a_items", "trusts", "resolution_executions",
                 "vault_documents", "audit_logs"):
        await db[coll].delete_many({})
    yield


def _trust_id():
    return f"trust_{uuid.uuid4().hex[:12]}"


async def _seed_asset(category="real_property", value=250000.0):
    trust_id = _trust_id()
    user_id = f"user_{uuid.uuid4().hex[:12]}"
    item_id = f"asset_{uuid.uuid4().hex[:12]}"
    await db.trusts.insert_one({
        "trust_id": trust_id, "user_id": user_id,
        "name": "Resolution Test Trust", "start_date": "2024-01-15",
        "trustees": ["Test Trustee"],
    })
    await db.schedule_a_items.insert_one({
        "item_id": item_id, "trust_id": trust_id, "user_id": user_id,
        "category": category, "description": "Test Asset",
        "identifier": "ID-123", "location": "Test Location",
        "approximate_value": value, "date_conveyed": "2026-01-01",
        "last_valued_date": "2026-01-01", "notes": "",
        "status": "active", "resolution_status": "none",
        "resolution_draft_version": 0, "resolution_stale": False,
        "created_at": "2026-01-01T00:00:00+00:00",
    })
    return item_id, trust_id, user_id


def _user(user_id):
    return {"user_id": user_id}


# ---------- PDF builder unit checks ----------


def test_no_acknowledgment_or_seal_language_in_module():
    import inspect
    src = inspect.getsource(ar)
    for token in ("notary", "notarized", "NOTARIAL", "Notary"):
        assert token not in src, f"forbidden token in asset_resolution: {token}"


def test_locked_closing_language_verbatim():
    """The v3 Section (A) sentences must render character-for-character on a
    SINGLE page (owner override: one-page instrument)."""
    snapshot = {
        "trust_name": "Locked Trust", "trust_date": "2024-01-15",
        "trustee_name": "Locked Trustee", "asset_description": "House",
        "asset_identifier": "", "asset_location": "", "asset_category": "real_property",
        "approximate_value": 1000.0, "last_valued_date": "2026-01-01",
        "date_conveyed": "2026-01-01", "resolution_date": "2026-01-01",
    }
    item = {"category": "real_property"}
    pdf = ar.build_resolution_pdf(snapshot, item, executed=True)
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(pdf))
        assert len(reader.pages) == 1, "resolution must render on exactly one page"
        text = reader.pages[0].extract_text()
        # PDF line wrapping inserts newlines mid-sentence; normalize.
        text = " ".join(text.split())
    except ImportError:
        pytest.skip("pypdf not available for text extraction")
    # Certification body (verbatim v3 §A, merge fields substituted)
    assert "am the acting" in text
    assert "Sole Trustee" in text
    assert "I have custody of the original trust instrument" in text
    assert "available for inspection upon reasonable request" in text
    assert "The asset described in the recitals" in text
    # Reliance clause anchors
    assert "RELIANCE BY FINANCIAL INSTITUTIONS" in text
    assert "consistent with your institution's own policies" in text
    assert "successor trustee" in text
    assert "incapacity, resignation, or removal" in text
    # Signature block
    assert "Signature of Trustee" in text
    assert "Sole Trustee under the" in text
    # Recital value framing (§D.6)
    assert "the trustee estimates the approximate fair market value at" in text


def test_render_is_byte_deterministic():
    snapshot = {
        "trust_name": "Det Trust", "trust_date": "2024-01-15",
        "trustee_name": "Det Trustee", "asset_description": "Car",
        "asset_identifier": "VIN1", "asset_location": "", "asset_category": "personal_property",
        "approximate_value": 100.0, "last_valued_date": "2026-01-01",
        "date_conveyed": "2026-01-01", "resolution_date": "2026-01-01",
    }
    item = {"category": "personal_property"}
    a = ar.build_resolution_pdf(snapshot, item, executed=False)
    b = ar.build_resolution_pdf(snapshot, item, executed=False)
    assert hashlib.sha256(a).hexdigest() == hashlib.sha256(b).hexdigest()


def test_currency_asset_gets_exchange_clause():
    snap = {
        "trust_name": "T", "trust_date": "2024-01-15", "trustee_name": "X",
        "asset_description": "Cash", "asset_identifier": "", "asset_location": "",
        "asset_category": "financial_accounts", "approximate_value": 10.0,
        "last_valued_date": "2026-01-01", "date_conveyed": "2026-01-01",
        "resolution_date": "2026-01-01",
    }
    item_fx = {"category": "financial_accounts"}
    item_re = {"category": "real_property"}
    try:
        from pypdf import PdfReader
        fx_text = PdfReader(io.BytesIO(ar.build_resolution_pdf(snap, item_fx, True))).pages[0].extract_text()
        re_text = PdfReader(io.BytesIO(ar.build_resolution_pdf(snap, item_re, True))).pages[0].extract_text()
    except ImportError:
        pytest.skip("pypdf not available")
    assert "exchange the asset" in fx_text
    assert "converting" in fx_text
    assert "exchange the asset" not in re_text
    assert "insure" in re_text


# ---------- endpoint flow ----------


@pytest.mark.asyncio
async def test_render_sets_draft_and_watermark():
    item_id, _tid, uid = await _seed_asset()
    result = await ar.render_resolution(item_id, _user(uid))
    assert result["state"] == "draft"
    assert result["draft_version"] == 1
    pdf = base64.b64decode(result["pdf_base64"])
    assert hashlib.sha256(pdf).hexdigest() == result["pdf_hash"]
    item = await db.schedule_a_items.find_one({"item_id": item_id})
    assert item["resolution_status"] == "draft"
    assert item["resolution_draft_version"] == 1
    row = await db.resolution_executions.find_one({"resolution_id": result["resolution_id"]})
    assert row["state"] == "draft"
    assert row["pdf_hash"] == result["pdf_hash"]
    assert row["print_template_version"] == ar.RESOLUTION_TEMPLATE_VERSION
    # No acknowledgment/seal fields on the stored row
    for field in row:
        assert "notar" not in field.lower()
    # Watermark: draft content stream contains the DRAFT overlay text;
    # executed render of the same data does not.
    snap = row["asset_snapshot"]
    executed_bytes = ar.build_resolution_pdf(snap, {"category": "real_property"}, executed=True)
    assert pdf != executed_bytes
    try:
        from pypdf import PdfReader
        draft_stream = PdfReader(io.BytesIO(pdf)).pages[0].get_contents().get_data()
        executed_stream = PdfReader(io.BytesIO(executed_bytes)).pages[0].get_contents().get_data()
        assert b"DRAFT" in draft_stream
        assert b"EXECUTED" in draft_stream
        assert b"DRAFT" not in executed_stream
    except ImportError:
        pass


@pytest.mark.asyncio
async def test_execute_download_stale_flow():
    item_id, _tid, uid = await _seed_asset()
    user = _user(uid)

    # Execute before print → 409
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await ar.execute_resolution(item_id, ar.ExecuteResolutionRequest(
            executed_by="Test Trustee", confirm_user_assertion=True), user)
    assert exc.value.status_code == 409

    # Confirmation required
    await ar.render_resolution(item_id, user)
    with pytest.raises(HTTPException) as exc:
        await ar.execute_resolution(item_id, ar.ExecuteResolutionRequest(
            executed_by="Test Trustee", confirm_user_assertion=False), user)
    assert exc.value.status_code == 400

    # Execute
    result = await ar.execute_resolution(item_id, ar.ExecuteResolutionRequest(
        executed_at="2026-12-08", executed_by="Test Trustee",
        confirm_user_assertion=True), user)
    assert result["state"] == "executed"
    assert result["label"] == "resolution_executed_recorded (user assertion)"
    item = await db.schedule_a_items.find_one({"item_id": item_id})
    assert item["resolution_status"] == "executed"

    # Audit event name is the assertion label
    audit = await db.audit_logs.find_one({"action": "resolution_executed_recorded"})
    assert audit is not None
    assert audit["details"]["assertion"] == "user_assertion_no_verification"

    # Download serves pinned executed bytes, hash-verified
    resp = await ar.download_resolution(item_id, user)
    body = b""
    async for chunk in resp.body_iterator:
        body += chunk
    assert hashlib.sha256(body).hexdigest() == result["pdf_hash"]
    # Executed PDF has no watermark → differs from the draft bytes
    draft_row = await db.resolution_executions.find_one({"item_id": item_id})
    assert draft_row["executed_pdf_hash"] != draft_row["pdf_hash"]

    # Asset edit → stale flag; pin untouched
    from routers.schedule_a import update_schedule_a_item
    from models import ScheduleAItemUpdate
    await update_schedule_a_item(item_id, ScheduleAItemUpdate(description="Edited Asset"), user)
    item = await db.schedule_a_items.find_one({"item_id": item_id})
    assert item["resolution_stale"] is True
    assert item["resolution_status"] == "executed"  # status NOT mutated
    pinned = await db.resolution_executions.find_one({"item_id": item_id})
    assert pinned["state"] == "executed"
    assert pinned["asset_snapshot"]["asset_description"] == "Test Asset"

    # History reflects stale + executed events, newest first
    hist = await ar.resolution_history(item_id, user)
    assert hist["stale"] is True
    names = [e["event"] for e in hist["events"]]
    assert "executed_recorded" in names and "printed" in names

    # Download still serves the ORIGINAL pin after the edit
    resp2 = await ar.download_resolution(item_id, user)
    body2 = b""
    async for chunk in resp2.body_iterator:
        body2 += chunk
    assert hashlib.sha256(body2).hexdigest() == result["pdf_hash"]


@pytest.mark.asyncio
async def test_reprint_after_execution_voids_prior():
    item_id, _tid, uid = await _seed_asset()
    user = _user(uid)
    first = await ar.render_resolution(item_id, user)
    await ar.execute_resolution(item_id, ar.ExecuteResolutionRequest(
        executed_by="T", confirm_user_assertion=True), user)
    second = await ar.render_resolution(item_id, user)
    assert second["draft_version"] == 2
    assert second["state"] == "draft"
    old = await db.resolution_executions.find_one({"resolution_id": first["resolution_id"]})
    assert old["state"] == "void"
    assert old["void_reason"] == "superseded_by_reprint"
    new = await db.resolution_executions.find_one({"resolution_id": second["resolution_id"]})
    assert new["revision_of"] == first["resolution_id"]
    hist = await ar.resolution_history(item_id, user)
    assert any(e["event"] == "voided" for e in hist["events"])


@pytest.mark.asyncio
async def test_download_410_when_vault_file_missing():
    item_id, _tid, uid = await _seed_asset()
    user = _user(uid)
    await ar.render_resolution(item_id, user)
    result = await ar.execute_resolution(item_id, ar.ExecuteResolutionRequest(
        executed_by="T", confirm_user_assertion=True), user)
    await db.vault_documents.delete_one({"doc_id": result["vault_doc_id"]})
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await ar.download_resolution(item_id, user)
    assert exc.value.status_code == 410


@pytest.mark.asyncio
async def test_download_404_when_no_resolution():
    item_id, _tid, uid = await _seed_asset()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await ar.download_resolution(item_id, _user(uid))
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_cross_tenant_isolation():
    item_id, _tid, _uid = await _seed_asset()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:
        await ar.render_resolution(item_id, _user("user_someone_else"))
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_idempotent_rerender_same_data_keeps_version():
    item_id, _tid, uid = await _seed_asset()
    user = _user(uid)
    first = await ar.render_resolution(item_id, user)
    second = await ar.render_resolution(item_id, user)
    assert second["resolution_id"] == first["resolution_id"]
    assert second["draft_version"] == 1
    count = await db.resolution_executions.count_documents({"item_id": item_id})
    assert count == 1
