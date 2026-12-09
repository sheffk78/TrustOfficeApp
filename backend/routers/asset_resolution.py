"""Per-asset trustee resolution (asset_resolution) — Phase 1.

Owner override 2026-12-08 (msg 1580038190536982650 + msg 1580041853380730961):
one standalone printable instrument per Schedule A asset that both documents
the acceptance and evidences trust ownership. Print-only wet-ink execution;
TrustOffice never claims a signature — it records the trustee's ASSERTION that
the printed resolution was signed (audit action resolution_executed_recorded).

Closing language is LOCKED to RESOLUTION-TEXT-v3.md Section (A) — rendered
verbatim with merge fields substituted, never paraphrased. Per the owner
override, this module contains no acknowledgment/seal section, no related
schema fields, and no conditional acknowledgment wording of any kind.

Lifecycle (2026-12-08-EXECUTION-COUNCIL/INTEGRATED-VERDICT.md):
    none → draft → executed, plus void (superseded by a re-print after
    execution — the prior executed record is voided with a revision_of link).
    Asset edits after execution never mutate the pinned record; they flip the
    display state to "Executed • Stale" (resolution_stale flag on the item).

Version pinning: every render stores SHA-256(pdf_bytes) + template version on
a resolution_executions row; re-download serves the pinned bytes (410 Gone if
the vault file is missing). Rendering is byte-deterministic for identical
data + template (SimpleDocTemplate invariant=1).
"""
import base64
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, Spacer

from database import db
from dependencies import get_current_user, require_write_access
from pdf_utils import (
    build_legal_styles,
    legal_separator_line,
    LEGAL_FONT,
    LEGAL_FONT_BOLD,
    LEGAL_BLACK,
    LEGAL_GRAY,
)
from utils.audit import log_audit_event

router = APIRouter(tags=["asset-resolution"])

# Bumped whenever the instrument layout/wording changes; pinned on every
# execution row so old prints stay interpretable.
RESOLUTION_TEMPLATE_VERSION = "asset_resolution_v3.1"

# Merge fields (RESOLUTION-TEXT-v3.md §D.4):
#   trust_name, trust_date, trustee_name, asset_description, asset_identifier,
#   approximate_value (dated trustee estimate), date_conveyed,
#   exchange_authorization_wording, resolution_date


# ==================== Helpers ====================


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _asset_snapshot(item: dict, trust: dict) -> dict:
    """The exact merge-field payload the PDF renders from. The SHA-256 of its
    canonical JSON is stored on the execution row; asset edits change the hash
    → stale detection without touching the pinned record."""
    return {
        "trust_name": trust.get("name", ""),
        "trust_date": trust.get("start_date", ""),
        "trustee_name": (trust.get("trustees") or [""])[0],
        "asset_description": item.get("description", ""),
        "asset_identifier": item.get("identifier", ""),
        "asset_location": item.get("location", ""),
        "asset_category": item.get("category", ""),
        "approximate_value": item.get("approximate_value"),
        "last_valued_date": item.get("last_valued_date") or item.get("date_conveyed", ""),
        "date_conveyed": item.get("date_conveyed", ""),
        "resolution_date": item.get("date_conveyed", ""),
    }


def _snapshot_hash(snapshot: dict) -> str:
    return _sha256(json.dumps(snapshot, sort_keys=True, default=str).encode("utf-8"))


def _is_currency_asset(item: dict) -> bool:
    """Currency-type assets (cash, bank accounts, digital assets) get the
    parameterized exchange-authorization RESOLVED clause (§D.5)."""
    return item.get("category") in ("financial_accounts", "digital_assets")


def _money(value) -> str:
    if value is None:
        return "an amount the trustee has not separately stated"
    return f"${value:,.2f}"


async def _load_item(item_id: str, user: dict, write: bool = False) -> tuple:
    """Fetch item + owning trust scoped to the caller. 404 on miss (no
    cross-tenant existence leak)."""
    item = await db.schedule_a_items.find_one(
        {"item_id": item_id, "user_id": user["user_id"]}, {"_id": 0}
    )
    if not item:
        raise HTTPException(status_code=404, detail="Asset not found")
    trust = await db.trusts.find_one(
        {"trust_id": item["trust_id"], "user_id": user["user_id"]}, {"_id": 0}
    )
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")
    return item, trust


async def _latest_execution(item_id: str, state: Optional[str] = None):
    query = {"item_id": item_id}
    if state:
        query["state"] = state
    rows = await db.resolution_executions.find(
        query, {"_id": 0}
    ).sort("created_at", -1).to_list(1)
    return rows[0] if rows else None


def _draft_on_page(canvas, doc):
    """Light-gray diagonal DRAFT — NOT EXECUTED overlay (verdict §4). Only
    attached while the resolution is unexecuted."""
    canvas.saveState()
    canvas.setFont("Helvetica-Bold", 60)
    canvas.setFillColor(colors.Color(0.6, 0.6, 0.6, alpha=0.18))
    canvas.translate(letter[0] / 2, letter[1] / 2)
    canvas.rotate(45)
    canvas.drawCentredString(0, 0, "DRAFT — NOT EXECUTED")
    canvas.restoreState()


# ==================== PDF builder ====================


def build_resolution_pdf(snapshot: dict, item: dict, executed: bool) -> bytes:
    """Render the one-page per-asset resolution. `snapshot` is the merge-field
    payload (see _asset_snapshot); `executed` toggles the DRAFT watermark.

    Section order: title → recitals (WHEREAS) → RESOLVED → trustee authority →
    Schedule-A-on-file note → v3 Section (A) closing VERBATIM → software-only
    footer (adjacent, never part of the instrument text).
    """
    styles = build_legal_styles()
    # One-page fit (owner override: one-page instrument): 10pt body / 12.6
    # leading and compact section spacing keep the full v3 closing + recitals
    # + RESOLVED clauses on a single letter page.
    body = ParagraphStyle(
        "ResBody", parent=styles["body"], fontSize=10, leading=12.6,
        spaceAfter=4,
    )
    section = ParagraphStyle(
        "ResSection", parent=styles["section"], fontSize=11, spaceBefore=8,
        spaceAfter=3,
    )
    small = styles["small"]

    trust_name = snapshot["trust_name"]
    trust_date = snapshot["trust_date"]
    trustee_name = snapshot["trustee_name"]
    asset_description = snapshot["asset_description"]
    asset_identifier = snapshot["asset_identifier"]
    approximate_value = snapshot["approximate_value"]
    last_valued_date = snapshot["last_valued_date"]
    date_conveyed = snapshot["date_conveyed"]
    resolution_date = snapshot["resolution_date"]
    # Parameterized exchange-authorization wording (§D.4 merge field).
    if _is_currency_asset(item):
        exchange_authorization_wording = (
            "RESOLVED FURTHER, that the Trustee is authorized to hold, manage, and "
            "exchange the asset described in the recitals above, including converting "
            "it into other currencies or assets, depositing it with a financial "
            "institution, and executing such instruments as may be reasonably required "
            "to carry out those powers on behalf of the Trust."
        )
    else:
        exchange_authorization_wording = (
            "RESOLVED FURTHER, that the Trustee is authorized to hold, manage, insure, "
            "and otherwise deal with the asset described in the recitals above as "
            "property of the Trust, and to execute such instruments as may be "
            "reasonably required to carry out those powers on behalf of the Trust."
        )

    buf = io.BytesIO()
    # invariant=1 → byte-identical render for identical data + template
    # (hash-pinning requirement, verdict §3).
    from reportlab.platypus import SimpleDocTemplate
    from reportlab.lib.units import inch

    doc = SimpleDocTemplate(
        buf, pagesize=letter, invariant=1,
        topMargin=0.55 * inch, bottomMargin=0.5 * inch,
        leftMargin=0.85 * inch, rightMargin=0.85 * inch,
        title=f"Trustee Resolution — {asset_description}",
        author=trustee_name,
    )

    story = []
    title_style = ParagraphStyle(
        "ResTitle", parent=styles["title"], fontSize=15, spaceAfter=2,
    )
    subtitle_style = ParagraphStyle(
        "ResSubtitle", parent=styles["subtitle"], fontSize=10, spaceAfter=6,
    )
    story.append(Paragraph("TRUSTEE RESOLUTION", title_style))
    story.append(Paragraph(
        f"Regarding Trust Property — {trust_name}", subtitle_style,
    ))
    story.append(legal_separator_line())
    story.append(Spacer(1, 6))

    # ---- Recitals (WHEREAS) ----
    story.append(Paragraph("RECITALS", section))
    story.append(Paragraph(
        f"WHEREAS, {trustee_name} is the acting Sole Trustee of the {trust_name}, "
        f"under the trust instrument dated {trust_date} (the \u201cTrust\u201d); and",
        body,
    ))
    story.append(Paragraph(
        f"WHEREAS, the asset described as \u201c{asset_description}\u201d"
        + (f" (identifier: {asset_identifier})" if asset_identifier else "")
        + f" was conveyed to the Trust on {date_conveyed}; and",
        body,
    ))
    # §D.6 — recital value framing: dated trustee ESTIMATE, so the closing's
    # "true and correct" never certifies an estimate as precise.
    story.append(Paragraph(
        f"WHEREAS, the trustee estimates the approximate fair market value at "
        f"{_money(approximate_value)} as of {last_valued_date}; and",
        body,
    ))
    story.append(Paragraph(
        "WHEREAS, the Trustee wishes to memorialize the acceptance of this asset "
        "into the Trust and to evidence its status as Trust property;",
        body,
    ))
    story.append(Spacer(1, 4))

    # ---- Operative clauses ----
    story.append(Paragraph("RESOLUTIONS", section))
    story.append(Paragraph(
        "NOW, THEREFORE, BE IT RESOLVED, that the asset described in the recitals "
        "above is accepted into the Trust and is held as part of the Trust's "
        "Schedule A assets; and",
        body,
    ))
    story.append(Paragraph(exchange_authorization_wording, body))
    story.append(Paragraph(
        "RESOLVED FURTHER, that the full Schedule A of trust assets is on file "
        "with the Trustee and is incorporated herein by reference; this resolution "
        "pertains solely to the asset described above and does not disclose the "
        "remaining contents of Schedule A.",
        body,
    ))
    story.append(Spacer(1, 4))

    # ---- v3 Section (A) — LOCKED, verbatim with merge fields substituted ----
    story.append(Paragraph("CERTIFICATION", section))
    story.append(Paragraph(
        f"I, <b>{trustee_name}</b>, am the acting <b>Sole Trustee</b> of the "
        f"<b>{trust_name}</b>, under the trust instrument dated "
        f"<b>{trust_date}</b> (the <i>Trust</i>). I have reviewed the trust "
        "records, and to the best of my knowledge the facts stated in this "
        "resolution are true and correct based on those records as of the date "
        "of my signature below. I have custody of the original trust instrument "
        "and the full Schedule A of trust assets, and they are available for "
        "inspection upon reasonable request. The asset described in the recitals "
        "above is held by the Trust as part of its Schedule A assets.",
        body,
    ))
    story.append(Paragraph("RELIANCE BY FINANCIAL INSTITUTIONS", section))
    story.append(Paragraph(
        "You may rely on this resolution, and on any accompanying Certification "
        "of Trust, as evidence of my authority to act for the Trust with respect "
        "to the asset described above, consistent with your institution's own "
        "policies, until the earliest of: (a) your receipt of written notice "
        "from me or from a successor trustee of the Trust that this resolution "
        "has been revoked or superseded; (b) your actual knowledge of my death, "
        "incapacity, resignation, or removal as trustee; or (c) your actual "
        "knowledge that the Trust has been amended, revoked, or terminated in a "
        "way that affects the authority described here.",
        body,
    ))
    story.append(Paragraph("SIGNATURE", section))
    story.append(Spacer(1, 14))
    story.append(Paragraph("___________________________________", body))
    story.append(Paragraph("Signature of Trustee", small))
    story.append(Spacer(1, 4))
    story.append(Paragraph(f"<b>{trustee_name}</b>", body))
    story.append(Paragraph(
        f"Sole Trustee under the <b>{trust_name}</b> dated <b>{trust_date}</b>",
        body,
    ))
    story.append(Spacer(1, 4))
    story.append(Paragraph(
        f"Date: ____________________  <b>{resolution_date}</b>", body,
    ))

    # ---- Software-only footer (adjacent to, never part of, the instrument) ----
    story.append(Spacer(1, 12))
    story.append(legal_separator_line())
    footer_style = ParagraphStyle(
        "ResFooter", parent=small, fontSize=8, alignment=1, textColor=LEGAL_GRAY,
    )
    story.append(Paragraph(
        "This document was prepared using TrustOffice software. TrustOffice is "
        "software only: it does not provide legal advice, does not verify the "
        "facts stated above, and cannot verify any signature. The signed paper "
        "original is the instrument.",
        footer_style,
    ))
    story.append(Paragraph(
        f"Template {RESOLUTION_TEMPLATE_VERSION}", footer_style,
    ))

    if executed:
        doc.build(story)
    else:
        doc.build(story, onFirstPage=_draft_on_page, onLaterPages=_draft_on_page)
    return buf.getvalue()


# ==================== Vault storage ====================


async def _store_pdf_in_vault(
    item: dict, user: dict, pdf_bytes: bytes, resolution_id: str, executed: bool
) -> str:
    """File the rendered PDF in vault_documents (category resolution). Returns
    the vault doc_id. Executed pins are immutable; drafts are re-filed per
    version."""
    doc_id = f"doc_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    state_label = "Executed" if executed else "Draft"
    record = {
        "doc_id": doc_id,
        "trust_id": item["trust_id"],
        "user_id": user["user_id"],
        "title": f"Trustee Resolution ({state_label}) — {item.get('description', '')}",
        "category": "resolution",
        "category_label": "Trustee Resolution",
        "date": now[:10],
        "description": f"Per-asset trustee resolution; resolution_id={resolution_id}",
        "storage_provider": "trustoffice",
        "storage_url": None,
        "storage_path": None,
        "file_name": f"resolution_{item['item_id']}_{resolution_id}.pdf",
        "file_size_bytes": len(pdf_bytes),
        "file_size": f"{len(pdf_bytes) / 1024:.1f} KB",
        "file_content_type": "application/pdf",
        "file_content": pdf_bytes,
        "tags": ["resolution", "schedule_a", "executed" if executed else "draft"],
        "created_at": now,
        "updated_at": now,
    }
    await db.vault_documents.insert_one(record)
    return doc_id


# ==================== Request models ====================


class ExecuteResolutionRequest(BaseModel):
    """User assertion that the printed resolution was signed in wet ink."""
    executed_at: Optional[str] = None  # ISO date; defaults to now (UTC date)
    executed_by: str = Field(..., min_length=1)
    # Explicit confirmation — the UI copy: "this records that you signed the
    # printed resolution; TrustOffice cannot verify signing."
    confirm_user_assertion: bool = Field(...)


# ==================== Endpoints ====================


@router.get("/schedule-a/{item_id}/resolution")
async def render_resolution(item_id: str, user: dict = Depends(get_current_user)):
    """Render (and pin) the one-page resolution PDF for an asset.

    While unexecuted the PDF carries a DRAFT — NOT EXECUTED watermark and the
    item's resolution_status becomes draft (draft_version increments per
    render). An executed pin is NEVER overwritten: rendering after execution
    auto-voids the prior executed record (revision_of link) and starts a new
    draft version (verdict state machine).
    """
    item, trust = await _load_item(item_id, user)
    snapshot = _asset_snapshot(item, trust)
    now = datetime.now(timezone.utc).isoformat()

    prior_executed = await _latest_execution(item_id, state="executed")
    current_draft = await _latest_execution(item_id, state="draft")

    pdf_bytes = build_resolution_pdf(snapshot, item, executed=False)
    pdf_hash = _sha256(pdf_bytes)

    # Reuse the current draft row when nothing changed (idempotent re-render);
    # otherwise increment the draft version.
    if (
        current_draft
        and current_draft.get("asset_snapshot_hash") == _snapshot_hash(snapshot)
        and current_draft.get("print_template_version") == RESOLUTION_TEMPLATE_VERSION
    ):
        draft_version = current_draft["draft_version"]
        resolution_id = current_draft["resolution_id"]
        vault_doc_id = current_draft["vault_doc_id"]
        await db.resolution_executions.update_one(
            {"resolution_id": resolution_id},
            {"$set": {"printed_at": now, "pdf_hash": pdf_hash}},
        )
    else:
        draft_version = int(item.get("resolution_draft_version") or 0) + 1
        resolution_id = f"res_{uuid.uuid4().hex[:12]}"
        vault_doc_id = await _store_pdf_in_vault(item, user, pdf_bytes, resolution_id, executed=False)
        await db.resolution_executions.insert_one({
            "resolution_id": resolution_id,
            "item_id": item_id,
            "trust_id": item["trust_id"],
            "user_id": user["user_id"],
            "state": "draft",
            "draft_version": draft_version,
            "printed_at": now,
            "print_template_version": RESOLUTION_TEMPLATE_VERSION,
            "pdf_hash": pdf_hash,
            "vault_doc_id": vault_doc_id,
            "asset_snapshot_hash": _snapshot_hash(snapshot),
            "asset_snapshot": snapshot,
            "executed_at": None,
            "executed_by": None,
            "void_reason": None,
            "voided_at": None,
            "revision_of": None,
            "created_at": now,
            "updated_at": now,
        })
        # Re-print after execution ⇒ auto-void prior executed record
        # (prevents duplicate live executed resolutions). The pinned bytes and
        # hash stay on the voided row — history is never mutated.
        if prior_executed:
            await db.resolution_executions.update_one(
                {"resolution_id": prior_executed["resolution_id"]},
                {"$set": {
                    "state": "void",
                    "void_reason": "superseded_by_reprint",
                    "voided_at": now,
                    "updated_at": now,
                }},
            )
            await db.resolution_executions.update_one(
                {"resolution_id": resolution_id},
                {"$set": {"revision_of": prior_executed["resolution_id"]}},
            )
            await log_audit_event(
                user["user_id"], "resolution_voided", "resolution",
                prior_executed["resolution_id"],
                {"item_id": item_id, "reason": "superseded_by_reprint",
                 "revision_id": resolution_id},
            )

    await db.schedule_a_items.update_one(
        {"item_id": item_id},
        {"$set": {
            "resolution_status": "draft",
            "resolution_draft_version": draft_version,
            "resolution_stale": False,
        }},
    )
    await log_audit_event(
        user["user_id"], "resolution_printed", "resolution", resolution_id,
        {"item_id": item_id, "draft_version": draft_version, "pdf_hash": pdf_hash},
    )

    return {
        "resolution_id": resolution_id,
        "state": "draft",
        "draft_version": draft_version,
        "pdf_hash": pdf_hash,
        "template_version": RESOLUTION_TEMPLATE_VERSION,
        "pdf_base64": base64.b64encode(pdf_bytes).decode("utf-8"),
        "filename": f"resolution_{item_id}_v{draft_version}_DRAFT.pdf",
    }


@router.post("/schedule-a/{item_id}/resolution/execute")
async def execute_resolution(
    item_id: str,
    body: ExecuteResolutionRequest,
    user: dict = Depends(require_write_access),
):
    """Record the trustee's ASSERTION that the current draft was signed.

    Freezes the current draft: re-renders without the watermark, files the
    executed bytes to the vault, pins hash + executed_at/executed_by, and
    writes the resolution_executed_recorded audit event (user assertion —
    TrustOffice cannot verify signing). Does NOT claim a signature.
    """
    if not body.confirm_user_assertion:
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation required: this records that you signed "
                   "the printed resolution; TrustOffice cannot verify signing.",
        )
    item, trust = await _load_item(item_id, user, write=True)
    draft = await _latest_execution(item_id, state="draft")
    if not draft:
        raise HTTPException(status_code=409, detail="No draft resolution to execute — print first")

    now = datetime.now(timezone.utc).isoformat()
    executed_at = body.executed_at or now[:10]
    # The executed bytes render from the SAME snapshot the draft pinned —
    # executing never picks up later asset edits silently.
    snapshot = draft["asset_snapshot"]
    pdf_bytes = build_resolution_pdf(snapshot, item, executed=True)
    pdf_hash = _sha256(pdf_bytes)
    vault_doc_id = await _store_pdf_in_vault(item, user, pdf_bytes, draft["resolution_id"], executed=True)

    await db.resolution_executions.update_one(
        {"resolution_id": draft["resolution_id"]},
        {"$set": {
            "state": "executed",
            "executed_at": executed_at,
            "executed_by": body.executed_by,
            "executed_pdf_hash": pdf_hash,
            "vault_doc_id": vault_doc_id,
            "updated_at": now,
        }},
    )
    await db.schedule_a_items.update_one(
        {"item_id": item_id},
        {"$set": {"resolution_status": "executed", "resolution_stale": False}},
    )
    # Audit action name distinguishes assertion from fact (verdict labeling
    # compromise) — never bare "signed/executed by TrustOffice".
    await log_audit_event(
        user["user_id"], "resolution_executed_recorded", "resolution",
        draft["resolution_id"],
        {"item_id": item_id, "executed_at": executed_at,
         "executed_by": body.executed_by, "pdf_hash": pdf_hash,
         "assertion": "user_assertion_no_verification"},
    )

    return {
        "resolution_id": draft["resolution_id"],
        "state": "executed",
        "executed_at": executed_at,
        "executed_by": body.executed_by,
        "pdf_hash": pdf_hash,
        "vault_doc_id": vault_doc_id,
        "label": "resolution_executed_recorded (user assertion)",
    }


async def _serve_pdf(pdf_bytes: bytes, filename: str) -> StreamingResponse:
    return StreamingResponse(
        io.BytesIO(pdf_bytes), media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/schedule-a/{item_id}/resolution/download")
async def download_resolution(item_id: str, user: dict = Depends(get_current_user)):
    """Serve the pinned executed PDF (hash-verified) or the current draft.

    Executed: bytes come from the vault row pinned at execution; a missing
    vault file ⇒ 410 Gone (verdict §3); a hash mismatch ⇒ 409 (tamper signal).
    Draft: serves the current draft's pinned bytes with the DRAFT watermark.
    """
    item, _trust = await _load_item(item_id, user)
    executed = await _latest_execution(item_id, state="executed")
    row = executed or await _latest_execution(item_id, state="draft")
    if not row:
        raise HTTPException(status_code=404, detail="No resolution found — print one first")

    vault_doc = await db.vault_documents.find_one(
        {"doc_id": row["vault_doc_id"], "user_id": user["user_id"]}
    )
    if not vault_doc or not vault_doc.get("file_content"):
        raise HTTPException(
            status_code=410,
            detail="Pinned resolution file is gone from vault storage",
        )
    pdf_bytes = bytes(vault_doc["file_content"])
    expected = row.get("executed_pdf_hash") if executed else row.get("pdf_hash")
    if expected and _sha256(pdf_bytes) != expected:
        raise HTTPException(status_code=409, detail="Pinned PDF hash mismatch — file does not match the recorded pin")

    suffix = "executed" if executed else f"v{row['draft_version']}_DRAFT"
    return await _serve_pdf(pdf_bytes, f"resolution_{item_id}_{suffix}.pdf")


@router.get("/schedule-a/{item_id}/resolution/history")
async def resolution_history(item_id: str, user: dict = Depends(get_current_user)):
    """Execution / void / print events for an asset, newest first."""
    item, _trust = await _load_item(item_id, user)
    rows = await db.resolution_executions.find(
        {"item_id": item_id},
        {"_id": 0, "asset_snapshot": 0},
    ).sort("created_at", -1).to_list(100)

    events = []
    for row in rows:
        if row.get("printed_at"):
            events.append({
                "event": "printed",
                "at": row["printed_at"],
                "resolution_id": row["resolution_id"],
                "draft_version": row["draft_version"],
                "pdf_hash": row["pdf_hash"],
            })
        if row.get("state") == "executed" or row.get("executed_at"):
            events.append({
                "event": "executed_recorded",
                "at": row.get("executed_at"),
                "resolution_id": row["resolution_id"],
                "executed_by": row.get("executed_by"),
                "note": "user assertion — TrustOffice cannot verify signing",
            })
        if row.get("state") == "void":
            events.append({
                "event": "voided",
                "at": row.get("voided_at"),
                "resolution_id": row["resolution_id"],
                "reason": row.get("void_reason"),
            })
    events.sort(key=lambda e: e.get("at") or "", reverse=True)

    # Stale display: executed pin exists but the asset has been edited since.
    current_snapshot_hash = None
    trust = await db.trusts.find_one({"trust_id": item["trust_id"]}, {"_id": 0})
    if trust:
        current_snapshot_hash = _snapshot_hash(_asset_snapshot(item, trust))
    latest_executed = await _latest_execution(item_id, state="executed")
    stale = bool(
        item.get("resolution_stale")
        or (
            latest_executed
            and current_snapshot_hash
            and latest_executed.get("asset_snapshot_hash") != current_snapshot_hash
        )
    )

    return {
        "item_id": item_id,
        "resolution_status": item.get("resolution_status", "none"),
        "resolution_draft_version": item.get("resolution_draft_version", 0),
        "stale": stale,
        "events": events,
    }
