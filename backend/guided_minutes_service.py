"""
Guided Minutes Service — Phase 1 backend state machine + session store.

Follows DESIGN-GUIDED-MINUTES-2026-12-10.md council-approved flow
and GUIDED-MINUTES-CONTRACT.md API contract.

States: ASSEMBLING → LOGISTICS → ASSET_WALK → DRAFT_READY → DONE | ABANDONED
Session TTL: 24h via MongoDB TTL index on expires_at.
"""
import json
import logging
import re
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

from database import db
from ai_service import draft_minutes_from_structured_input, MinutesDraftRequest

logger = logging.getLogger(__name__)

# ── State constants ──────────────────────────────────────────────────────────
STATE_ASSEMBLING = "ASSEMBLING"
STATE_LOGISTICS = "LOGISTICS"
STATE_ASSET_WALK = "ASSET_WALK"
STATE_DECISIONS = "DECISIONS"
STATE_DRAFT_READY = "DRAFT_READY"
STATE_DONE = "DONE"
STATE_ABANDONED = "ABANDONED"

STATES = {
    STATE_ASSEMBLING, STATE_LOGISTICS, STATE_ASSET_WALK,
    STATE_DECISIONS, STATE_DRAFT_READY, STATE_DONE, STATE_ABANDONED,
}

VALID_TRANSITIONS = {
    STATE_ASSEMBLING: {STATE_LOGISTICS, STATE_ABANDONED},
    STATE_LOGISTICS: {STATE_ASSET_WALK, STATE_DRAFT_READY, STATE_ABANDONED},
    STATE_ASSET_WALK: {STATE_DECISIONS, STATE_DRAFT_READY, STATE_ABANDONED},
    # DECISIONS loops on itself: members supply several decisions across turns and
    # may add more after seeing them read back. DRAFT_READY is reachable directly for
    # resumed sessions whose state predates the DECISIONS step (2026-12-28).
    STATE_DECISIONS: {STATE_DECISIONS, STATE_DRAFT_READY, STATE_ASSET_WALK, STATE_ABANDONED},
    STATE_DRAFT_READY: {STATE_DONE, STATE_DECISIONS, STATE_ASSET_WALK, STATE_LOGISTICS, STATE_ABANDONED},
    STATE_DONE: set(),
    STATE_ABANDONED: set(),
}

# ── Banned-phrase gate (deterministic post-generation classifier) ────────────
_BANNED_PHRASES = (
    "compliance with IRC", "fiduciary duty satisfied", "IRS approved",
    "in full compliance with", "satisfies the requirements of",
    "meets all statutory", "in accordance with IRC",
)


def classify_banned_phrases(text: str) -> List[str]:
    """Return list of banned phrases found in text (case-insensitive)."""
    if not text:
        return []
    lowered = text.lower()
    found = []
    for phrase in _BANNED_PHRASES:
        if phrase.lower() in lowered:
            found.append(phrase)
    return found


# ── TTL index helper ─────────────────────────────────────────────────────────

async def ensure_guided_minutes_indexes() -> None:
    """Ensure TTL index exists on guided_minutes_sessions.expires_at."""
    try:
        await db.guided_minutes_sessions.create_index(
            "expires_at", expireAfterSeconds=0
        )
    except Exception as e:
        logger.warning(f"guided_minutes TTL index creation failed (may already exist): {e}")


# ── Session CRUD ─────────────────────────────────────────────────────────────

def _new_expires_at() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat()


def _new_session_id() -> str:
    return f"gms_{uuid.uuid4().hex[:12]}"


def build_asset_progress(
    state: str,
    index: Optional[int] = None,
    total: Optional[int] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    """Build asset_progress payload per P2 contract §1."""
    return {
        "state": state,
        "index": index,
        "total": total,
        "label": label or state,
    }


# ── Analytics best-effort event logging ──────────────────────────────────────

async def record_guided_minutes_event(
    session_id: str,
    trust_id: str,
    user_id: str,
    event_type: str,
    step: Optional[str] = None,
    asset_index: Optional[int] = None,
    asset_total: Optional[int] = None,
    value_source: Optional[str] = None,
) -> None:
    """
    Write an event to guided_minutes_events.  Best-effort: any failure is
    logged and swallowed — must NEVER break chat flow.
    """
    EVENT_TYPES = {
        "session_started", "logistics_confirmed", "asset_confirmed",
        "asset_updated", "asset_disposed", "asset_skipped", "batch_confirmed",
        "shortcut_used", "abandoned", "draft_saved", "draft_discarded", "finalized",
        "decisions_collected",
    }
    if event_type not in EVENT_TYPES:
        logger.warning(f"Unknown guided_minutes event_type: {event_type}")
    doc = {
        "event_id": f"gme_{uuid.uuid4().hex[:12]}",
        "session_id": session_id,
        "trust_id": trust_id,
        "user_id": user_id,
        "event_type": event_type,
        "step": step,
        "asset_index": asset_index,
        "asset_total": asset_total,
        "value_source": value_source,
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    try:
        await db.guided_minutes_events.insert_one(doc)
    except Exception as e:
        logger.warning(f"guided_minutes analytics event failed (ignored): {e}")


async def ensure_guided_minutes_events_indexes() -> None:
    """Ensure indexes for analytics reads."""
    try:
        await db.guided_minutes_events.create_index("trust_id")
        await db.guided_minutes_events.create_index("user_id")
        await db.guided_minutes_events.create_index("event_type")
        await db.guided_minutes_events.create_index("ts")
    except Exception as e:
        logger.warning(f"guided_minutes_events index creation failed (may already exist): {e}")


async def create_session(
    trust_id: str,
    user_id: str,
    period_type: str,
    scanner_prefill: Dict[str, Any],
) -> Dict[str, Any]:
    """Create a fresh GuidedMinutesSession in ASSEMBLING state."""
    await ensure_guided_minutes_indexes()
    session_id = _new_session_id()
    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "session_id": session_id,
        "trust_id": trust_id,
        "user_id": user_id,
        "state": STATE_ASSEMBLING,
        "period_type": period_type,
        "assets_individual": [],
        "assets_batched": [],
        "collected": {
            "meeting_date": None,
            "participants": [],
            "decisions": [],
            "agenda": [],
            "asset_updates": {},
        },
        "scanner_prefill": scanner_prefill,
        "draft_minutes_id": None,
        "current_asset_index": 0,
        "created_at": now,
        "updated_at": now,
        "expires_at": _new_expires_at(),
    }
    await db.guided_minutes_sessions.insert_one(doc)
    doc.pop("_id", None)
    # Best-effort analytics — never block
    try:
        await record_guided_minutes_event(
            session_id=doc["session_id"],
            trust_id=doc["trust_id"],
            user_id=doc["user_id"],
            event_type="session_started",
            step=STATE_ASSEMBLING,
        )
    except Exception:
        pass
    return doc


async def get_active_session(trust_id: str, user_id: str) -> Optional[Dict[str, Any]]:
    """Fetch the most recent non-terminal session for this trust+user."""
    try:
        doc = await db.guided_minutes_sessions.find_one(
            {
                "trust_id": trust_id,
                "user_id": user_id,
                "state": {"$nin": [STATE_DONE, STATE_ABANDONED]},
            },
            sort=[("updated_at", -1)],
        )
    except Exception as e:
        logger.warning(f"get_active_session failed: {e}")
        return None
    if doc:
        doc.pop("_id", None)
    return doc


async def update_session_state(
    session_id: str,
    new_state: str,
    collected_patch: Optional[Dict[str, Any]] = None,
    current_asset_index: Optional[int] = None,
    draft_minutes_id: Optional[str] = None,
    scanner_prefill: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Transition session to a new state with optional field patches."""
    if new_state not in STATES:
        raise ValueError(f"Invalid state: {new_state}")
    existing = await db.guided_minutes_sessions.find_one({"session_id": session_id})
    if not existing:
        return None
    old_state = existing.get("state", STATE_ASSEMBLING)
    if new_state not in VALID_TRANSITIONS.get(old_state, set()) and old_state != new_state:
        raise ValueError(f"Invalid transition: {old_state} -> {new_state}")

    set_fields: Dict[str, Any] = {
        "state": new_state,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": _new_expires_at(),
    }
    if collected_patch is not None:
        # Merge into existing collected dict atomically via $set on keys
        for key, val in collected_patch.items():
            set_fields[f"collected.{key}"] = val
    if current_asset_index is not None:
        set_fields["current_asset_index"] = current_asset_index
    if draft_minutes_id is not None:
        set_fields["draft_minutes_id"] = draft_minutes_id
    if scanner_prefill is not None:
        set_fields["scanner_prefill"] = scanner_prefill

    await db.guided_minutes_sessions.update_one(
        {"session_id": session_id},
        {"$set": set_fields},
    )
    updated = await db.guided_minutes_sessions.find_one({"session_id": session_id})
    if updated:
        updated.pop("_id", None)
    return updated


async def abandon_session(session_id: str) -> Optional[Dict[str, Any]]:
    """Mark session as ABANDONED and record the state it came from."""
    existing = await db.guided_minutes_sessions.find_one({"session_id": session_id})
    if not existing:
        return None
    from_state = existing.get("state", STATE_ASSET_WALK)
    updated = await update_session_state(session_id, STATE_ABANDONED)
    if updated:
        await db.guided_minutes_sessions.update_one(
            {"session_id": session_id},
            {"$set": {"abandoned_from": from_state}}
        )
        updated["abandoned_from"] = from_state
        await record_guided_minutes_event(
            session_id=session_id,
            trust_id=updated.get("trust_id", ""),
            user_id=updated.get("user_id", ""),
            event_type="abandoned",
            step=from_state,
        )
    return updated


# ── Asset categorisation ─────────────────────────────────────────────────────

async def _get_active_assets(trust_id: str, user_id: str) -> List[Dict[str, Any]]:
    """Fetch active Schedule A items for this trust."""
    items = await db.schedule_a_items.find(
        {"trust_id": trust_id, "user_id": user_id, "status": "active"},
        {"_id": 0},
    ).to_list(length=1000)
    return items


async def categorize_assets(
    trust_id: str,
    user_id: str,
    scanner_prefill: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Categorize assets into material (>10% corpus OR changed this period),
    stale (>12 months since valuation), routine (everything else).
    Returns (material, stale, routine) lists.
    """
    assets = await _get_active_assets(trust_id, user_id)
    if not assets:
        return [], [], []

    # Corpus total for material threshold
    total_corpus = sum(
        float(a.get("approximate_value") or 0) for a in assets
    )
    threshold = total_corpus * 0.10 if total_corpus > 0 else 0

    # Changed this period: additions/dispositions in scanner prefill
    changed_ids = set()
    for group in scanner_prefill.get("groups", []):
        for item in group.get("items", []):
            if item.get("type") in ("asset_addition", "asset_disposition"):
                ref = item.get("source_ref", "")
                if ref:
                    changed_ids.add(ref)

    material: List[Dict[str, Any]] = []
    stale: List[Dict[str, Any]] = []
    routine: List[Dict[str, Any]] = []

    today = datetime.now(timezone.utc).date()

    for asset in assets:
        val = float(asset.get("approximate_value") or 0)
        item_id = asset.get("item_id", "")
        lvd = asset.get("last_valued_date") or asset.get("date_conveyed")

        is_material = val >= threshold or item_id in changed_ids or not total_corpus
        is_stale = False
        if lvd:
            try:
                d = datetime.strptime(lvd[:10], "%Y-%m-%d").date()
                is_stale = (today - d).days > 365
            except Exception:
                is_stale = True
        else:
            is_stale = True

        enriched = {
            "item_id": item_id,
            "description": asset.get("description", "Asset"),
            "value": val,
            "last_valued_date": lvd,
            "stale": is_stale,
        }
        if is_material:
            material.append(enriched)
        elif is_stale:
            stale.append(enriched)
        else:
            routine.append(enriched)

    return material, stale, routine


# ── Scanner wiring ─────────────────────────────────────────────────────────────

async def fetch_scanner_prefill(
    trust_id: str,
    user_id: str,
    period_type: str,
    year: int,
    quarter: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Fetch quarterly or annual scanner data and return a prefill payload.
    If data is sparse (< 3 items total), downgrade to manual mode.
    """
    from routers.quarterly_scanner import get_quarterly_scan
    from routers.annual_scanner import get_annual_scan

    if period_type == "quarterly":
        if quarter is None:
            quarter = ((datetime.now(timezone.utc).month - 1) // 3) + 1
        try:
            scan = await get_quarterly_scan(trust_id=trust_id, year=year, quarter=quarter)
        except Exception as e:
            logger.warning(f"Quarterly scanner failed for {trust_id}: {e}")
            scan = {"groups": [], "summary": {}, "quiet_quarter": True}
    else:
        try:
            scan = await get_annual_scan(trust_id=trust_id, year=year)
        except Exception as e:
            logger.warning(f"Annual scanner failed for {trust_id}: {e}")
            scan = {"groups": [], "summary": {}, "quiet_year": True}

    total_items = sum(len(g.get("items", [])) for g in scan.get("groups", []))
    manual_mode = total_items < 3

    prefill = {
        "period_type": period_type,
        "year": year,
        "quarter": quarter,
        "scan": scan,
        "manual_mode": manual_mode,
        "total_items": total_items,
    }
    return prefill


# ── Template_data assembly with value_source provenance ──────────────────────

def assemble_template_data(
    session: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Build template_data from session collected fields + scanner prefill.
    Every asset value carries value_source provenance.
    """
    collected = session.get("collected", {})
    asset_updates = collected.get("asset_updates", {})
    scanner = session.get("scanner_prefill", {})
    period_type = session.get("period_type", "quarterly")

    # Asset walk results with provenance
    asset_walk: List[Dict[str, Any]] = []
    for asset_id, update in asset_updates.items():
        src = update.get("value_source", "user")
        if src == "scanner":
            mapped_src = "app_verified"
        elif src == "carried_forward":
            mapped_src = "carried_forward"
        else:
            mapped_src = "user_stated"
        asset_walk.append({
            "description": update.get("description", "Asset"),
            "value": update.get("value"),
            "value_source": mapped_src,
            "value_date": update.get("value_date", ""),
            "user_confirmed": update.get("confirmed", False),
            "asset_id": asset_id,
        })

    # Include scanner-derived items as app_verified where user confirmed
    for group in scanner.get("scan", {}).get("groups", []):
        for item in group.get("items", []):
            if item.get("type") in ("asset_addition", "asset_disposition"):
                # Only add if not already in asset_walk
                existing_ids = {a["asset_id"] for a in asset_walk}
                ref = item.get("source_ref", "")
                if ref and ref not in existing_ids:
                    asset_walk.append({
                        "description": item.get("label", "Asset"),
                        "value": item.get("amount"),
                        "value_source": "app_verified",
                        "value_date": item.get("date", ""),
                        "user_confirmed": True,
                        "asset_id": ref,
                    })

    template_data = {
        "minutes_type": period_type,
        "meeting_date": collected.get("meeting_date", ""),
        "participants": collected.get("participants", []),
        "decisions": collected.get("decisions", []),
        "agenda": collected.get("agenda", []),
        "asset_walk": asset_walk,
        "scanner_manual_mode": scanner.get("manual_mode", False),
        "scanner_total_items": scanner.get("total_items", 0),
    }
    return template_data


# ── Draft generation via existing minutes router ──────────────────────────────

async def save_draft_via_minutes_router(
    trust_id: str,
    user_id: str,
    template_data: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Save draft minutes via the existing minutes_records collection,
    reusing the pattern from routers/minutes.py create_minutes.
    Returns {"minutes_id": str, "status": str}.
    """
    minutes_id = f"minutes_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    participants = template_data.get("participants", [])
    participants_text = ", ".join(participants) if isinstance(participants, list) else str(participants)
    decisions = template_data.get("decisions", [])
    decisions_text = "\n".join(decisions) if isinstance(decisions, list) else str(decisions)
    asset_walk = template_data.get("asset_walk", [])

    # Value_source labels in the decisions text for legal traceability
    if asset_walk:
        provenance_lines = ["Asset review:"]
        for asset in asset_walk:
            desc = asset.get("description", "Asset")
            val = asset.get("value")
            src = asset.get("value_source", "user_stated")
            confirmed = "confirmed" if asset.get("user_confirmed") else "not affirmed"
            line = f"- {desc}: {'$' + f'{val:,.0f}' if val is not None else 'N/A'} ({src}, {confirmed})"
            provenance_lines.append(line)
        decisions_text = decisions_text + "\n\n" + "\n".join(provenance_lines)

    minutes_doc = {
        "minutes_id": minutes_id,
        "trust_id": trust_id,
        "user_id": user_id,
        "minutes_type": template_data.get("minutes_type", "quarterly"),
        "meeting_date": template_data.get("meeting_date", now[:10]),
        "participants_text": participants_text,
        "decisions_text": decisions_text,
        "created_at": now,
        "template_type": "guided_minutes",
        "template_data": template_data,
        "status": "draft",
    }
    await db.minutes_records.insert_one(minutes_doc)
    return {"minutes_id": minutes_id, "status": "draft", "url": f"/minutes/{minutes_id}"}


# ── Session completeness validation (Phase 0, 2026-12-28) ─────────────────────
#
# Exit criterion for Phase 0: the backend can persist, resume AND VALIDATE a
# quarterly minutes session independently of the chat conversation. Persist and
# resume already existed; validation did not. Without it a session can reach
# DRAFT_READY carrying a record the annual scanner cannot reconcile -- the exact
# failure the plan calls out as non-negotiable ("Do not build a chat path that
# saves only polished prose").
#
# These checks are deliberately about the ANNUAL RECONCILIATION CONTRACT, not
# about prose quality. annual_scanner._minutes_to_item consumes four fields:
#   minutes_id, minutes_type, meeting_date, trust_id   (plus user_id scoping)
# A record missing any of them is silently invisible to the annual review -- the
# minutes appear to exist but the year's reconciliation omits them.

_REQUIRED_RECORD_FIELDS = (
    "minutes_id",
    "trust_id",
    "user_id",
    "minutes_type",
    "meeting_date",
    "participants_text",
    "status",
)

_VALID_MINUTES_TYPES = {"quarterly", "annual", "special", "meeting", "event"}


def validate_session_for_draft(session: Dict[str, Any]) -> List[str]:
    """Return a list of problems preventing this session from producing a
    reconcilable draft. Empty list == safe to draft.

    Checks the minimum information a trustee meeting record needs, and the
    fields the annual reconciliation consumes. It does not judge wording.
    """
    problems: List[str] = []
    collected = session.get("collected") or {}

    # Meeting must have a date -- it drives the year/quarter window. A missing or
    # malformed date means the record never lands in any reconciliation window.
    mdate = (collected.get("meeting_date") or "").strip()
    if not mdate:
        problems.append("meeting_date is required")
    else:
        try:
            datetime.strptime(mdate[:10], "%Y-%m-%d")
        except ValueError:
            problems.append(
                f"meeting_date must be YYYY-MM-DD, got {mdate!r}"
            )

    # At least one participant: minutes record who decided.
    participants = collected.get("participants") or []
    if not participants:
        problems.append("at least one participant is required")

    # At least one decision -- otherwise there is nothing to minute.
    if not (collected.get("decisions") or []):
        problems.append("at least one decision is required")

    # Every asset update must carry a confirmed value AND its source, so the
    # provenance survives into the written record. Exception: a DISPOSED asset has
    # no value by definition -- the walk records value=None with status="disposed".
    # Requiring a number there would block a legitimate session forever (false
    # positive caught while building Phase 1, 2026-12-28).
    for key, upd in (collected.get("asset_updates") or {}).items():
        if not isinstance(upd, dict):
            problems.append(f"asset update {key} must be an object")
            continue
        disposed = upd.get("status") == "disposed"
        if upd.get("value") is None and not disposed:
            problems.append(f"asset update {key} has no value")
        if not upd.get("value_source"):
            problems.append(f"asset update {key} has no value_source")

    if not session.get("trust_id"):
        problems.append("trust_id is required")
    if not session.get("user_id"):
        problems.append("user_id is required")

    return problems


def validate_minutes_record(doc: Dict[str, Any]) -> List[str]:
    """Return problems that would make this minutes_records document unusable by
    annual reconciliation. Empty list == reconcilable."""
    problems: List[str] = []

    for field in _REQUIRED_RECORD_FIELDS:
        if doc.get(field) in (None, ""):
            problems.append(f"{field} is required")

    mdate = (doc.get("meeting_date") or "")
    if mdate:
        try:
            datetime.strptime(str(mdate)[:10], "%Y-%m-%d")
        except ValueError:
            problems.append(f"meeting_date must be YYYY-MM-DD, got {mdate!r}")

    mtype = doc.get("minutes_type")
    if mtype and mtype not in _VALID_MINUTES_TYPES:
        problems.append(
            f"minutes_type {mtype!r} not in {sorted(_VALID_MINUTES_TYPES)}"
        )

    # annual_scanner groups by type and reads meeting_date; a minutes_id that is
    # not a plain string breaks _item_id() and the dedup map.
    mid = doc.get("minutes_id")
    if mid is not None and not isinstance(mid, str):
        problems.append("minutes_id must be a string")

    return problems


# ── Draft_link card emission ─────────────────────────────────────────────────
def build_draft_link_card(minutes_id: str, period_type: str) -> Dict[str, Any]:
    """
    Build the structured draft_link card per contract.
    NEVER includes full draft text in chat.
    """
    label = "Your Q3 minutes draft is ready" if period_type == "quarterly" else "Your annual minutes draft is ready"
    summary = "Review and approve your draft minutes."
    return {
        "kind": "draft_link",
        "minutes_id": minutes_id,
        "url": f"/minutes/{minutes_id}",
        "headline": label,
        "summary": summary,
    }


# ── Banned-phrase enforcement on draft body ────────────────────────────────────

def enforce_banned_phrase_gate(draft_body: str) -> Tuple[bool, List[str]]:
    """
    Run the deterministic banned-phrase classifier on a draft.
    Returns (clean: bool, found_phrases: list).
    """
    found = classify_banned_phrases(draft_body)
    return (not bool(found)), found


# ── Resume / abandon helpers ─────────────────────────────────────────────────

async def resume_or_offer(
    trust_id: str,
    user_id: str,
    period_type: str,
) -> Optional[Dict[str, Any]]:
    """
    Check for an existing active session and return resume offer payload.
    Returns None if no active session.
    """
    session = await get_active_session(trust_id, user_id)
    if not session:
        return None
    # Only offer resume if in ASSET_WALK or DRAFT_READY
    if session.get("state") not in (STATE_ASSET_WALK, STATE_DRAFT_READY):
        return None
    return {
        "offer_resume": True,
        "session_id": session["session_id"],
        "state": session["state"],
        "period_type": session.get("period_type", period_type),
    }
