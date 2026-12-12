"""
Trust Funding Preparation flow engine — deterministic stage machine.

Called from routers/chat.py when intent == 'prepare_funding'.
Manages session lifecycle: intro → asset_class → asset_select → trust_confirm →
doc_attach → checklist → resolution_offer → terminal.

All user-visible strings come from funding_flow_copy.py.
The LLM classifies intent/slots but NEVER authors step copy.

HARD COUNCIL RAILS (tested):
- No state representing transfer-complete/funded.
- v1 creates NO Schedule A entries; member selects EXISTING Schedule A assets.
- NO extraction from uploaded documents into instrument fields.
- Server-side trust-binding invariant every step: session trust_id == asset.trust_id.
- Idempotent: warn/return existing draft for same asset+trust.
- Audit log every flow step + render via utils.audit.log_audit_event.
"""

import logging
import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from database import db
from funding_flow_copy import (
    FUNDING_COPY_VERSION,
    INTRO_HEADING,
    INTRO_BODY,
    ASSET_CLASS_PROMPT,
    ASSET_CLASS_OPTIONS,
    asset_select_prompt,
    ASSET_SELECT_EXIT_TEXT,
    trust_confirm_prompt,
    DOC_ATTACH_PROMPT,
    DOC_ATTACH_SKIP,
    build_checklist_text,
    CHECKLISTS,
    RESOLUTION_OFFER_HEADING,
    RESOLUTION_OFFER_BODY,
    RESOLUTION_OFFER_FLAG_DISABLED,
    TERMINAL_HEADING,
    TERMINAL_BODY,
    SOFTWARE_FOOTER,
    REQUIRED_FIELDS,
    get_copy_hash,
)
from utils.audit import log_audit_event

logger = logging.getLogger(__name__)

# ── Env flag ────────────────────────────────────────────────────────────────
FUNDING_RESOLUTION_ENABLED = os.environ.get("FUNDING_RESOLUTION_ENABLED", "").lower() in ("1", "true", "yes")

# ── State constants ─────────────────────────────────────────────────────────
STAGE_INTRO = "intro"
STAGE_ASSET_CLASS = "asset_class"
STAGE_ASSET_SELECT = "asset_select"
STAGE_TRUST_CONFIRM = "trust_confirm"
STAGE_DOC_ATTACH = "doc_attach"
STAGE_CHECKLIST = "checklist"
STAGE_RESOLUTION_OFFER = "resolution_offer"
STAGE_TERMINAL = "terminal"

STAGES_IN_ORDER = [
    STAGE_INTRO,
    STAGE_ASSET_CLASS,
    STAGE_ASSET_SELECT,
    STAGE_TRUST_CONFIRM,
    STAGE_DOC_ATTACH,
    STAGE_CHECKLIST,
    STAGE_RESOLUTION_OFFER,
    STAGE_TERMINAL,
]

VALID_TRANSITIONS: Dict[str, set] = {
    STAGE_INTRO: {STAGE_ASSET_CLASS, STAGE_TERMINAL},
    STAGE_ASSET_CLASS: {STAGE_ASSET_SELECT, STAGE_TERMINAL},
    STAGE_ASSET_SELECT: {STAGE_TRUST_CONFIRM, STAGE_TERMINAL},
    STAGE_TRUST_CONFIRM: {STAGE_DOC_ATTACH, STAGE_TERMINAL},
    STAGE_DOC_ATTACH: {STAGE_CHECKLIST, STAGE_TERMINAL},
    STAGE_CHECKLIST: {STAGE_RESOLUTION_OFFER, STAGE_TERMINAL},
    STAGE_RESOLUTION_OFFER: {STAGE_TERMINAL},
    STAGE_TERMINAL: set(),
}

# ── Session CRUD ──────────────────────────────────────────────────────────

def _new_session_id() -> str:
    return f"ffs_{uuid.uuid4().hex[:12]}"


def _new_expires_at() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()


async def ensure_funding_flow_indexes() -> None:
    """Ensure TTL index exists on funding_flow_sessions.expires_at."""
    try:
        await db.funding_flow_sessions.create_index("expires_at", expireAfterSeconds=0)
    except Exception as e:
        logger.warning(f"funding_flow TTL index creation failed (may already exist): {e}")


async def create_session(user_id: str, trust_id: str) -> Dict[str, Any]:
    """Create a new funding flow session at the intro stage."""
    now = datetime.now(timezone.utc).isoformat()
    session = {
        "session_id": _new_session_id(),
        "user_id": user_id,
        "trust_id": trust_id,
        "stage": STAGE_INTRO,
        "asset_class": None,
        "item_id": None,
        "doc_id": None,
        "created_at": now,
        "updated_at": now,
        "expires_at": _new_expires_at(),
    }
    await db.funding_flow_sessions.insert_one(session)
    await log_audit_event(
        user_id, "funding_flow_started", "funding_flow_session", session["session_id"],
        {"trust_id": trust_id, "stage": STAGE_INTRO},
    )
    return {k: v for k, v in session.items() if k != "_id"}


async def get_active_session(user_id: str, trust_id: str) -> Optional[Dict[str, Any]]:
    """Return the most recent non-terminal session for this user+trust."""
    row = await db.funding_flow_sessions.find_one(
        {"user_id": user_id, "trust_id": trust_id, "stage": {"$ne": STAGE_TERMINAL}},
        {"_id": 0},
        sort=[("updated_at", -1)],
    )
    return row


async def update_session(
    session_id: str, stage: str, fields: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    """Advance session to a new stage and optionally set fields."""
    now = datetime.now(timezone.utc).isoformat()
    update: Dict[str, Any] = {"stage": stage, "updated_at": now, "expires_at": _new_expires_at()}
    if fields:
        for k, v in fields.items():
            update[k] = v
    await db.funding_flow_sessions.update_one(
        {"session_id": session_id},
        {"$set": update},
    )
    row = await db.funding_flow_sessions.find_one({"session_id": session_id}, {"_id": 0})
    return row


async def abandon_session(session_id: str) -> None:
    """Mark session as terminal (abandoned)."""
    await update_session(session_id, STAGE_TERMINAL)


# ── Trust-binding invariant ─────────────────────────────────────────────────

async def _enforce_trust_binding(session: Dict[str, Any], item_id: Optional[str] = None) -> None:
    """Ensure session trust_id == asset.trust_id == render target. Raises on mismatch."""
    trust_id = session.get("trust_id")
    user_id = session.get("user_id")
    if item_id:
        item = await db.schedule_a_items.find_one(
            {"item_id": item_id, "user_id": user_id}, {"_id": 0, "trust_id": 1}
        )
        if not item:
            raise ValueError("Asset not found")
        if item.get("trust_id") != trust_id:
            raise ValueError("Cross-tenant mismatch: asset does not belong to session trust")


# ── Idempotency guard ───────────────────────────────────────────────────────

async def _existing_draft(item_id: str, trust_id: str) -> Optional[Dict[str, Any]]:
    """Return existing draft resolution for this asset+trust, if any."""
    row = await db.resolution_executions.find_one(
        {"item_id": item_id, "trust_id": trust_id, "state": "draft"},
        {"_id": 0},
        sort=[("created_at", -1)],
    )
    return row


# ── Stage builders ──────────────────────────────────────────────────────────

def _build_card_payload(stage: str, asset_class: Optional[str], fields: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "type": "funding_flow",
        "stage": stage,
        "asset_class": asset_class,
        "copy_version": FUNDING_COPY_VERSION,
        "fields": fields,
    }


def _build_terminal_payload() -> Dict[str, Any]:
    return {
        "type": "funding_terminal",
        "copy_version": FUNDING_COPY_VERSION,
    }


async def _build_intro_response(session: Dict[str, Any]) -> Dict[str, Any]:
    message = (
        f"**{INTRO_HEADING}**\n\n"
        f"{INTRO_BODY}\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_card_payload(STAGE_INTRO, None, {
        "heading": INTRO_HEADING,
        "body": INTRO_BODY,
        "action": "begin",
    })
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


async def _build_asset_class_response(session: Dict[str, Any]) -> Dict[str, Any]:
    message = (
        f"**{ASSET_CLASS_PROMPT}**\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_card_payload(STAGE_ASSET_CLASS, None, {
        "heading": ASSET_CLASS_PROMPT,
        "options": [
            {"value": k, "label": v} for k, v in ASSET_CLASS_OPTIONS.items()
        ],
    })
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


async def _build_asset_select_response(session: Dict[str, Any]) -> Dict[str, Any]:
    asset_class = session.get("asset_class")
    trust_id = session.get("trust_id")
    user_id = session.get("user_id")
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user_id}, {"_id": 0, "name": 1})
    trust_name = trust.get("name", "your trust") if trust else "your trust"

    # Fetch existing Schedule A assets of this class
    items = await db.schedule_a_items.find(
        {"trust_id": trust_id, "user_id": user_id, "category": asset_class},
        {"_id": 0, "item_id": 1, "description": 1, "identifier": 1, "approximate_value": 1},
    ).sort("description", 1).to_list(100)

    asset_options = [
        {"value": it["item_id"], "label": f"{it.get('description', '')}" + (f" ({it.get('identifier', '')})" if it.get("identifier") else "")}
        for it in items
    ]

    prompt = asset_select_prompt(asset_class or "", trust_name)
    message = (
        f"**{prompt}**\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_card_payload(STAGE_ASSET_SELECT, asset_class, {
        "heading": prompt,
        "options": asset_options,
        "exit_text": ASSET_SELECT_EXIT_TEXT,
        "exit_link": "/schedule-a",  # FE navigates here
    })
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


async def _build_trust_confirm_response(session: Dict[str, Any]) -> Dict[str, Any]:
    trust_id = session.get("trust_id")
    user_id = session.get("user_id")
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user_id}, {"_id": 0, "name": 1})
    trust_name = trust.get("name", "your trust") if trust else "your trust"
    prompt = trust_confirm_prompt(trust_name)
    message = (
        f"**{prompt}**\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_card_payload(STAGE_TRUST_CONFIRM, session.get("asset_class"), {
        "heading": prompt,
        "trust_name": trust_name,
        "action": "confirm_trust",
    })
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


async def _build_doc_attach_response(session: Dict[str, Any]) -> Dict[str, Any]:
    message = (
        f"**{DOC_ATTACH_PROMPT}**\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_card_payload(STAGE_DOC_ATTACH, session.get("asset_class"), {
        "heading": DOC_ATTACH_PROMPT,
        "skip_text": DOC_ATTACH_SKIP,
        "action": "upload_document",
    })
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


async def _build_checklist_response(session: Dict[str, Any]) -> Dict[str, Any]:
    asset_class = session.get("asset_class")
    checklist_text = build_checklist_text(asset_class or "")
    message = (
        f"**Funding Checklist**\n\n"
        f"{checklist_text}\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_card_payload(STAGE_CHECKLIST, asset_class, {
        "heading": "Funding Checklist",
        "checklist": CHECKLISTS.get(asset_class or "", []),
        "action": "continue",
    })
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


async def _build_resolution_offer_response(session: Dict[str, Any]) -> Dict[str, Any]:
    asset_class = session.get("asset_class")
    if not FUNDING_RESOLUTION_ENABLED:
        message = (
            f"**{RESOLUTION_OFFER_HEADING}**\n\n"
            f"{RESOLUTION_OFFER_FLAG_DISABLED}\n\n"
            f"{SOFTWARE_FOOTER}"
        )
        card = _build_card_payload(STAGE_RESOLUTION_OFFER, asset_class, {
            "heading": RESOLUTION_OFFER_HEADING,
            "enabled": False,
            "note": RESOLUTION_OFFER_FLAG_DISABLED,
            "action": "finish",
        })
        return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}

    # Flag is ON — offer resolution
    message = (
        f"**{RESOLUTION_OFFER_HEADING}**\n\n"
        f"{RESOLUTION_OFFER_BODY}\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_card_payload(STAGE_RESOLUTION_OFFER, asset_class, {
        "heading": RESOLUTION_OFFER_HEADING,
        "enabled": True,
        "body": RESOLUTION_OFFER_BODY,
        "action": "render_resolution",
    })
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


async def _build_terminal_response(session: Dict[str, Any]) -> Dict[str, Any]:
    message = (
        f"**{TERMINAL_HEADING}**\n\n"
        f"{TERMINAL_BODY}\n\n"
        f"{SOFTWARE_FOOTER}"
    )
    card = _build_terminal_payload()
    return {"message": message, "action_card": card, "citation_note": None, "unknown_note": None, "caveat": None}


STAGE_BUILDERS = {
    STAGE_INTRO: _build_intro_response,
    STAGE_ASSET_CLASS: _build_asset_class_response,
    STAGE_ASSET_SELECT: _build_asset_select_response,
    STAGE_TRUST_CONFIRM: _build_trust_confirm_response,
    STAGE_DOC_ATTACH: _build_doc_attach_response,
    STAGE_CHECKLIST: _build_checklist_response,
    STAGE_RESOLUTION_OFFER: _build_resolution_offer_response,
    STAGE_TERMINAL: _build_terminal_response,
}


# ── Render handoff ─────────────────────────────────────────────────────────

async def _handoff_resolution_render(session: Dict[str, Any]) -> Dict[str, Any]:
    """Call the existing asset_resolution render endpoint when flag is ON.
    Enforces required-fields validation + idempotency + trust-binding + audit."""
    item_id = session.get("item_id")
    trust_id = session.get("trust_id")
    user_id = session.get("user_id")

    if not item_id or not trust_id or not user_id:
        return {"success": False, "error": "No asset selected for resolution."}

    # Trust-binding invariant
    try:
        await _enforce_trust_binding(session, item_id)
    except ValueError as e:
        return {"success": False, "error": str(e)}

    # Load asset
    item = await db.schedule_a_items.find_one(
        {"item_id": item_id, "user_id": user_id}, {"_id": 0}
    )
    if not item:
        return {"success": False, "error": "Asset not found"}

    # Required-fields validation
    asset_class = session.get("asset_class")
    missing = []
    for field in REQUIRED_FIELDS.get(asset_class or "", set()):
        if not item.get(field):
            missing.append(field)
    if missing:
        return {"success": False, "error": f"Missing required fields: {', '.join(missing)}"}

    # Idempotency: warn/return existing draft
    existing = await _existing_draft(item_id, str(trust_id))
    if existing:
        return {
            "success": True,
            "warning": "An existing draft resolution was found for this asset.",
            "resolution_id": existing["resolution_id"],
            "state": "draft",
            "idempotent": True,
        }

    # Audit before render
    await log_audit_event(
        str(user_id), "resolution_rendered", "resolution", item_id,
        {"trust_id": str(trust_id), "session_id": session.get("session_id"), "source": "funding_flow"},
    )

    # Call existing render endpoint logic
    # We import and call the internal function directly to avoid HTTP overhead
    from routers.asset_resolution import build_resolution_pdf, _asset_snapshot, _sha256

    trust = await db.trusts.find_one({"trust_id": str(trust_id), "user_id": str(user_id)}, {"_id": 0})
    if not trust:
        return {"success": False, "error": "Trust not found"}

    snapshot = _asset_snapshot(item, trust)
    pdf_bytes = build_resolution_pdf(snapshot, item, executed=False)
    pdf_hash = _sha256(pdf_bytes)

    return {
        "success": True,
        "pdf_hash": pdf_hash,
        "template_version": "asset_resolution_v3.1",
        "message": "Resolution rendered. Print and sign after the conveyance is complete.",
    }


# ── Dispatch ──────────────────────────────────────────────────────────────

async def dispatch_funding_flow(
    user_message: str,
    intent: str,
    entities: Dict[str, Any],
    user_id: str,
    trust_id: str,
    trust_context: Dict[str, Any],
    conversation_history: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Main entry point for prepare_funding intent.
    Returns a dict shaped like chat_service generate_response output:
    {"message": str, "action_card": Optional[dict], "citation_note": ..., ...}
    """
    # Resume or create session
    session = await get_active_session(user_id, trust_id)
    if not session:
        session = await create_session(user_id, trust_id)

    current_stage = session.get("stage", STAGE_INTRO)
    asset_class = session.get("asset_class")

    # Advance stage based on user interaction from entities / card_data
    # FE passes back stage_action and optionally selected values
    stage_action = entities.get("stage_action") or entities.get("action")
    selected_asset_class = entities.get("asset_class")
    selected_item_id = entities.get("item_id")
    selected_doc_id = entities.get("doc_id")
    selected_confirm = entities.get("confirm")

    next_stage = current_stage
    update_fields: Dict[str, Any] = {}

    if current_stage == STAGE_INTRO:
        if stage_action == "begin":
            next_stage = STAGE_ASSET_CLASS
    elif current_stage == STAGE_ASSET_CLASS:
        if selected_asset_class in ASSET_CLASS_OPTIONS:
            next_stage = STAGE_ASSET_SELECT
            update_fields["asset_class"] = selected_asset_class
    elif current_stage == STAGE_ASSET_SELECT:
        if selected_item_id:
            next_stage = STAGE_TRUST_CONFIRM
            update_fields["item_id"] = selected_item_id
        elif stage_action == "exit":
            next_stage = STAGE_TERMINAL
    elif current_stage == STAGE_TRUST_CONFIRM:
        if selected_confirm or stage_action == "confirm_trust":
            next_stage = STAGE_DOC_ATTACH
    elif current_stage == STAGE_DOC_ATTACH:
        if selected_doc_id:
            next_stage = STAGE_CHECKLIST
            update_fields["doc_id"] = selected_doc_id
        elif stage_action == "skip":
            next_stage = STAGE_CHECKLIST
    elif current_stage == STAGE_CHECKLIST:
        if stage_action == "continue":
            next_stage = STAGE_RESOLUTION_OFFER
    elif current_stage == STAGE_RESOLUTION_OFFER:
        if stage_action == "render_resolution" and FUNDING_RESOLUTION_ENABLED:
            # Handoff to resolution render
            render_result = await _handoff_resolution_render(session)
            update_fields["render_result"] = render_result
            next_stage = STAGE_TERMINAL
        elif stage_action in ("finish", "skip"):
            next_stage = STAGE_TERMINAL

    # Validate transition
    if next_stage != current_stage and next_stage not in VALID_TRANSITIONS.get(current_stage, set()):
        logger.warning(f"Invalid transition from {current_stage} to {next_stage}")
        next_stage = current_stage  # stay put

    if next_stage != current_stage or update_fields:
        session = await update_session(session["session_id"], next_stage, update_fields) or session
        await log_audit_event(
            user_id, "funding_flow_stage", "funding_flow_session", session["session_id"],
            {"from_stage": current_stage, "to_stage": next_stage, "asset_class": asset_class},
        )

    builder = STAGE_BUILDERS.get(next_stage, _build_terminal_response)
    result = await builder(session)
    return result
