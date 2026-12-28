"""
Guided Minutes Chat Integration — intent dispatcher for guided_minutes.

Called from chat_service.py classify_intent + chat router after
intent == 'guided_minutes' is detected.

Manages session lifecycle: start/resume, scanner prefill, state progression.
Emits structured cards (action cards, draft_link) to chat response.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from database import db
from guided_minutes_service import (
    STATE_ASSEMBLING,
    STATE_LOGISTICS,
    STATE_ASSET_WALK,
    STATE_DRAFT_READY,
    STATE_DONE,
    STATE_ABANDONED,
    create_session,
    get_active_session,
    update_session_state,
    abandon_session,
    categorize_assets,
    fetch_scanner_prefill,
    assemble_template_data,
    save_draft_via_minutes_router,
    validate_session_for_draft,
    build_draft_link_card,
    enforce_banned_phrase_gate,
    resume_or_offer,
    classify_banned_phrases,
    build_asset_progress,
    record_guided_minutes_event,
)

logger = logging.getLogger(__name__)


async def dispatch_guided_minutes(
    user_message: str,
    intent: str,
    entities: Dict[str, Any],
    user_id: str,
    trust_id: str,
    trust_context: Dict[str, Any],
    conversation_history: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Main entry point for guided_minutes intent.
    Returns a dict shaped like chat_service generate_response output:
    {"message": str, "action_card": Optional[dict], "citation_note": ..., ...}
    """
    period_type = entities.get("period_type") or "quarterly"
    # Infer year/quarter from entities or default to current
    year = entities.get("year")
    quarter = entities.get("quarter")
    try:
        year = int(year) if year else datetime.now(timezone.utc).year
    except Exception:
        year = datetime.now(timezone.utc).year
    try:
        quarter = int(quarter) if quarter else ((datetime.now(timezone.utc).month - 1) // 3) + 1
    except Exception:
        quarter = ((datetime.now(timezone.utc).month - 1) // 3) + 1

    # 0. If user is explicitly abandoning/discarding, skip resume offer
    if any(w in (user_message or "").lower() for w in ("discard", "abandon", "cancel")):
        pass  # fall through to state handlers which handle discard
    else:
        # 1. Resume check — only offer when user is NOT actively in-flow
        resume_offer = await resume_or_offer(trust_id, user_id, period_type)
        if resume_offer and not _is_resume_acceptance(user_message):
            # If session was updated very recently, user is actively in-flow; skip resume offer
            session_for_resume = await get_active_session(trust_id, user_id)
            if session_for_resume:
                updated_at = session_for_resume.get("updated_at", "")
                try:
                    updated_dt = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
                    if (datetime.now(timezone.utc) - updated_dt).total_seconds() < 60:
                        pass  # user is actively responding; skip resume offer
                    else:
                        return {
                            "message": (
                                f"You were working on {resume_offer['period_type']} minutes last time. "
                                "Resume where you left off?"
                            ),
                            "action_card": {
                                "type": "guided_minutes_resume",
                                "data": {
                                    "session_id": resume_offer["session_id"],
                                    "state": resume_offer["state"],
                                    "period_type": resume_offer["period_type"],
                                },
                                "requires_confirmation": True,
                            },
                            "asset_progress": build_asset_progress(
                                state=resume_offer["state"],
                                label="Review draft" if resume_offer["state"] == STATE_DRAFT_READY else "Meeting logistics",
                            ),
                            "suggested_replies": None,
                            "citation_note": "Resuming prior guided minutes session.",
                            "unknown_note": None,
                            "caveat": None,
                        }
                except Exception:
                    pass
            else:
                return {
                    "message": (
                        f"You were working on {resume_offer['period_type']} minutes last time. "
                        "Resume where you left off?"
                    ),
                    "action_card": {
                        "type": "guided_minutes_resume",
                        "data": {
                            "session_id": resume_offer["session_id"],
                            "state": resume_offer["state"],
                            "period_type": resume_offer["period_type"],
                        },
                        "requires_confirmation": True,
                    },
                    "asset_progress": build_asset_progress(
                        state=resume_offer["state"],
                        label="Review draft" if resume_offer["state"] == STATE_DRAFT_READY else "Meeting logistics",
                    ),
                    "suggested_replies": None,
                    "citation_note": "Resuming prior guided minutes session.",
                    "unknown_note": None,
                    "caveat": None,
                }

    # If resume acceptance, fetch the session and continue below
    session = await get_active_session(trust_id, user_id)
    if session and _is_resume_acceptance(user_message):
        # Continue from current state
        pass
    elif not session or session.get("state") in (STATE_DONE, STATE_ABANDONED):
        # Fresh start: fetch scanner + create session
        scanner_prefill = await fetch_scanner_prefill(trust_id, user_id, period_type, year, quarter)
        session = await create_session(trust_id, user_id, period_type, scanner_prefill)
        # Transition to LOGISTICS immediately (ASSEMBLING is a brief setup step)
        trust = trust_context.get("trust", {})
        trustees = trust.get("trustees", "")
        participants = [t.strip() for t in trustees.split(",") if t.strip()] if isinstance(trustees, str) else [str(t) for t in trustees] if isinstance(trustees, list) else []
        meeting_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        session = await update_session_state(
            session["session_id"],
            STATE_LOGISTICS,
            collected_patch={
                "meeting_date": meeting_date,
                "participants": participants,
            },
        )

    # State machine dispatch
    state = session.get("state", STATE_LOGISTICS)
    if state == STATE_LOGISTICS:
        return await _handle_logistics(session, user_message, entities, trust_context)
    elif state == STATE_ASSET_WALK:
        return await _handle_asset_walk(session, user_message, entities, trust_context)
    elif state == STATE_DRAFT_READY:
        return await _handle_draft_ready(session, user_message, entities, trust_context)
    elif state == STATE_ASSEMBLING:
        # Should not normally hit; auto-advance to logistics
        session = await update_session_state(session["session_id"], STATE_LOGISTICS)
        return await _handle_logistics(session, user_message, entities, trust_context)

    return {
        "message": "Your guided minutes session has ended. Say 'start quarterly review' to begin a new one.",
        "action_card": None,
        "citation_note": None,
        "unknown_note": None,
        "caveat": None,
    }


def _is_resume_acceptance(msg: str) -> bool:
    lowered = (msg or "").lower()
    return any(w in lowered for w in ("resume", "yes", "continue", "go ahead", "ok"))


_SHORTCUT_VARIANTS = (
    "same as last quarter", "skip the rest", "skip the walk"
)


def _is_same_as_last_quarter(msg: str) -> bool:
    lowered = (msg or "").lower()
    return any(v in lowered for v in _SHORTCUT_VARIANTS)


# ── LOGISTICS handler ────────────────────────────────────────────────────────

async def _handle_logistics(
    session: Dict[str, Any],
    user_message: str,
    entities: Dict[str, Any],
    trust_context: Dict[str, Any],
) -> Dict[str, Any]:
    """Confirm/edit meeting logistics, then transition to ASSET_WALK."""
    collected = session.get("collected", {})
    scanner = session.get("scanner_prefill", {})
    manual_mode = scanner.get("manual_mode", False)

    # If user already confirmed or provided edits, capture them
    new_date = entities.get("meeting_date") or collected.get("meeting_date")
    new_participants = entities.get("participants") or collected.get("participants", [])
    if not isinstance(new_participants, list):
        new_participants = [new_participants] if new_participants else []

    # Update collected
    if new_date or new_participants:
        patch: Dict[str, Any] = {}
        if new_date:
            patch["meeting_date"] = new_date
        if new_participants:
            patch["participants"] = new_participants
        session = await update_session_state(
            session["session_id"], STATE_LOGISTICS, collected_patch=patch
        )
        collected = session.get("collected", {})

    # Determine if user has confirmed logistics
    confirmed = ("confirm" in user_message.lower()) or ("yes" in user_message.lower()) or bool(entities.get("confirmed_logistics"))

    if not confirmed:
        # Present pre-filled logistics card
        date_prefill = collected.get("meeting_date", "")
        participants_prefill = collected.get("participants", [])
        scanner_note = ""
        if manual_mode:
            scanner_note = "I don't see much recorded this quarter. Tell me what happened, or confirm the details below."
        else:
            scanner_note = "I pulled your activity from the app. Confirm or edit the meeting details."
        return {
            "message": (
                f"{scanner_note}\n\n"
                f"Meeting date: {date_prefill}\n"
                f"Trustees: {', '.join(participants_prefill) if participants_prefill else 'Not set'}\n\n"
                "Confirm or edit."
            ),
            "action_card": {
                "type": "guided_minutes_logistics",
                "data": {
                    "meeting_date": date_prefill,
                    "participants": participants_prefill,
                    "minutes_type": session.get("period_type", "quarterly"),
                },
                "requires_confirmation": True,
            },
            "asset_progress": build_asset_progress(state=STATE_LOGISTICS, label="Meeting logistics"),
            "suggested_replies": None,
            "citation_note": "Prefilled from trust profile and scanner data.",
            "unknown_note": None,
            "caveat": "Review meeting details for accuracy.",
        }

    # Transition to ASSET_WALK + analytics
    await record_guided_minutes_event(
        session["session_id"], session["trust_id"], session["user_id"],
        event_type="logistics_confirmed",
        step=STATE_LOGISTICS,
    )
    session = await update_session_state(session["session_id"], STATE_ASSET_WALK)
    return await _handle_asset_walk(session, "", {}, trust_context)


# ── ASSET_WALK handler ───────────────────────────────────────────────────────

async def _handle_asset_walk(
    session: Dict[str, Any],
    user_message: str,
    entities: Dict[str, Any],
    trust_context: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Walk material/stale assets individually, batch unchanged routine assets.
    """
    scanner = session.get("scanner_prefill", {})
    material, stale, routine = await categorize_assets(
        session["trust_id"], session["user_id"], scanner
    )

    collected = session.get("collected", {})
    asset_updates = collected.get("asset_updates", {})
    idx = session.get("current_asset_index", 0)

    # Combine walk order: material, stale
    walk_order = material + stale
    total_individual = len(walk_order)
    total_walk = total_individual + len(routine)

    # ── Same-as-last-quarter shortcut handling ──
    if _is_same_as_last_quarter(user_message):
        # Mark ALL remaining assets (individual + routine) as carried_forward
        for asset in walk_order[idx:]:
            asset_updates[asset["item_id"]] = {
                "description": asset["description"],
                "value": asset.get("value"),
                "value_source": "carried_forward",
                "value_date": asset.get("last_valued_date", ""),
                "confirmed": True,
            }
        for asset in routine:
            asset_updates[asset["item_id"]] = {
                "description": asset["description"],
                "value": asset.get("value"),
                "value_source": "carried_forward",
                "value_date": asset.get("last_valued_date", ""),
                "confirmed": True,
            }
        session = await update_session_state(
            session["session_id"],
            STATE_ASSET_WALK,
            collected_patch={"asset_updates": asset_updates},
            current_asset_index=total_individual,
        )
        await record_guided_minutes_event(
            session["session_id"], session["trust_id"], session["user_id"],
            event_type="shortcut_used",
            step=STATE_ASSET_WALK,
            asset_index=total_walk,
            asset_total=total_walk,
            value_source="carried_forward",
        )
        # Emit batch-confirm card with {index: total} then proceed to DRAFT_READY
        return {
            "message": "All remaining assets are carried forward from last quarter. Confirm?",
            "action_card": {
                "type": "guided_minutes_batch_confirm",
                "data": {
                    "count": total_walk - idx,
                    "total_value": sum(
                        (a.get("value") or 0) for a in (walk_order[idx:] + routine)
                    ),
                    "asset_ids": [a["item_id"] for a in (walk_order[idx:] + routine)],
                    "carried_forward": True,
                },
                "requires_confirmation": True,
            },
            "asset_progress": build_asset_progress(
                state=STATE_ASSET_WALK,
                index=total_walk,
                total=total_walk,
                label=f"Asset {total_walk} of {total_walk}",
            ),
            "suggested_replies": None,
            "citation_note": "All remaining assets carried forward from last quarter.",
            "unknown_note": None,
            "caveat": "Confirm only if these assets are unchanged.",
        }

    # Process user input for current asset if applicable
    if idx < total_individual and user_message:
        current_asset = walk_order[idx]
        asset_id = current_asset["item_id"]
        lowered = user_message.lower()
        event_type = None
        if "dispose" in lowered or "sold" in lowered:
            asset_updates[asset_id] = {
                "description": current_asset["description"],
                "value": None,
                "value_source": "user",
                "value_date": "",
                "confirmed": True,
                "status": "disposed",
            }
            event_type = "asset_disposed"
        elif "skip" in lowered:
            asset_updates[asset_id] = {
                "description": current_asset["description"],
                "value": current_asset.get("value"),
                "value_source": "user",
                "value_date": current_asset.get("last_valued_date", ""),
                "confirmed": False,
                "status": "skipped",
            }
            event_type = "asset_skipped"
        elif "confirm" in lowered or "yes" in lowered or "still" in lowered:
            asset_updates[asset_id] = {
                "description": current_asset["description"],
                "value": current_asset.get("value"),
                "value_source": "scanner" if current_asset.get("value") else "user",
                "value_date": current_asset.get("last_valued_date", ""),
                "confirmed": True,
            }
            event_type = "asset_confirmed"
        else:
            # Treat as user-stated value if numeric
            nums = re.findall(r"[\d,]+", user_message)
            if nums:
                try:
                    new_val = float(nums[0].replace(",", ""))
                    asset_updates[asset_id] = {
                        "description": current_asset["description"],
                        "value": new_val,
                        "value_source": "user",
                        "value_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                        "confirmed": True,
                    }
                    event_type = "asset_updated"
                except ValueError:
                    pass

        if event_type:
            await record_guided_minutes_event(
                session["session_id"], session["trust_id"], session["user_id"],
                event_type=event_type,
                step=STATE_ASSET_WALK,
                asset_index=idx,
                asset_total=total_walk,
                value_source=asset_updates[asset_id].get("value_source"),
            )

        # Persist update and advance index
        session = await update_session_state(
            session["session_id"],
            STATE_ASSET_WALK,
            collected_patch={"asset_updates": asset_updates},
            current_asset_index=idx + 1,
        )
        idx = session.get("current_asset_index", 0)

    # If there are still individual assets left, ask about the next one
    if idx < total_individual:
        next_asset = walk_order[idx]
        desc = next_asset["description"]
        val = next_asset.get("value")
        val_str = f"${val:,.0f}" if val else "unknown value"
        stale_note = " (value is >12 months old — update?)" if next_asset.get("stale") else ""
        suggested = None
        if routine:
            suggested = [
                {"id": "same_as_last_quarter", "text": "Same as last quarter"}
            ]
        return {
            "message": (
                f"Your {desc} — current value is listed at {val_str}{stale_note}. "
                "Is that still accurate, or do you want to update it?"
            ),
            "action_card": {
                "type": "guided_minutes_asset",
                "data": {
                    "asset_id": next_asset["item_id"],
                    "description": desc,
                    "value": val,
                    "stale": next_asset.get("stale", False),
                },
                "requires_confirmation": True,
            },
            "asset_progress": build_asset_progress(
                state=STATE_ASSET_WALK,
                index=idx + 1,
                total=total_walk,
                label=f"Asset {idx + 1} of {total_walk}",
            ),
            "suggested_replies": suggested,
            "citation_note": "From your records." if not stale_note else "Value is stale; update recommended.",
            "unknown_note": None,
            "caveat": "Asset values in minutes are as stated by the trustees and are not audited.",
        }

    # All individual assets done. Present batch-unchanged card for routine assets.
    if routine:
        total_routine = sum(r.get("value", 0) or 0 for r in routine)
        routine_ids = [r["item_id"] for r in routine]
        return {
            "message": (
                f"The remaining {len(routine)} assets (totaling ${total_routine:,.0f}) "
                "are unchanged from last quarter. Confirm all?"
            ),
            "action_card": {
                "type": "guided_minutes_batch_confirm",
                "data": {
                    "count": len(routine),
                    "total_value": total_routine,
                    "asset_ids": routine_ids,
                },
                "requires_confirmation": True,
            },
            "asset_progress": build_asset_progress(
                state=STATE_ASSET_WALK,
                index=total_walk,
                total=total_walk,
                label=f"Asset {total_walk} of {total_walk}",
            ),
            "suggested_replies": None,
            "citation_note": "Routine assets — no changes flagged.",
            "unknown_note": None,
            "caveat": "Confirm only if these assets are unchanged.",
        }

    # No routine assets either — move to DRAFT_READY
    session = await update_session_state(session["session_id"], STATE_DRAFT_READY)
    return await _handle_draft_ready(session, "", {}, trust_context)


# ── DRAFT_READY handler ──────────────────────────────────────────────────────

async def _handle_draft_ready(
    session: Dict[str, Any],
    user_message: str,
    entities: Dict[str, Any],
    trust_context: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Assemble template_data, save draft via existing minutes router,
    emit draft_link structured card. NEVER full draft text in chat.
    """
    collected = session.get("collected", {})
    lowered = user_message.lower()

    # If user explicitly discards / abandons
    if "discard" in lowered or "abandon" in lowered or "no" in lowered:
        await abandon_session(session["session_id"])
        await record_guided_minutes_event(
            session["session_id"], session["trust_id"], session["user_id"],
            event_type="draft_discarded",
            step=STATE_DRAFT_READY,
        )
        return {
            "message": "No problem. Your records are unchanged.",
            "action_card": None,
            "asset_progress": build_asset_progress(state=STATE_DRAFT_READY, label="Review draft"),
            "suggested_replies": None,
            "citation_note": None,
            "unknown_note": None,
            "caveat": None,
        }

    # If user says edit / go back, offer targeted re-entry
    if "edit" in lowered or "go back" in lowered:
        session = await update_session_state(session["session_id"], STATE_ASSET_WALK)
        return await _handle_asset_walk(session, "", {}, trust_context)

    # Default: assemble and save draft
    # Phase 0 validation gate (2026-12-28): refuse to write a record that annual
    # reconciliation cannot consume. Without this a session missing a meeting date
    # or decisions still writes a minutes_records document -- it looks saved, then
    # silently vanishes from the year's reconciliation. Better to stop and ask.
    _problems = validate_session_for_draft(session)
    if _problems:
        logger.warning(
            f"Guided minutes draft blocked for {session.get('session_id')}: {_problems}"
        )
        _ask = "; ".join(_problems)
        return {
            "message": (
                f"Before I can draft your minutes I still need: {_ask}. "
                f"Tell me these and I'll put the draft together."
            ),
            "action_card": None,
            "asset_progress": build_asset_progress(
                state=STATE_DRAFT_READY, label="Review draft"
            ),
            "suggested_replies": None,
            "citation_note": None,
            "unknown_note": None,
            "caveat": (
                "Draft blocked to keep the record reconcilable with your annual "
                "review."
            ),
        }

    template_data = assemble_template_data(session)

    # Banned-phrase gate on any decisions text (pre-save safety)
    decisions_text = "\n".join(template_data.get("decisions", []))
    clean, found = enforce_banned_phrase_gate(decisions_text)
    if not clean:
        logger.warning(f"Banned phrases detected in guided minutes draft for {session['session_id']}: {found}")
        return {
            "message": (
                "I flagged some language in the draft that may include unsupported legal conclusions. "
                "Please review and rephrase."
            ),
            "action_card": None,
            "asset_progress": build_asset_progress(state=STATE_DRAFT_READY, label="Review draft"),
            "suggested_replies": None,
            "citation_note": f"Banned phrases: {', '.join(found)}",
            "unknown_note": None,
            "caveat": "Legal review recommended before finalizing.",
        }

    draft_result = await save_draft_via_minutes_router(
        session["trust_id"],
        session["user_id"],
        template_data,
    )
    minutes_id = draft_result["minutes_id"]
    await update_session_state(
        session["session_id"], STATE_DRAFT_READY, draft_minutes_id=minutes_id
    )
    await record_guided_minutes_event(
        session["session_id"], session["trust_id"], session["user_id"],
        event_type="draft_saved",
        step=STATE_DRAFT_READY,
    )

    # Emit draft_link card
    card = build_draft_link_card(minutes_id, session.get("period_type", "quarterly"))

    return {
        "message": (
            "Your draft minutes are ready. Review and approve them via the link below. "
            "You can edit wording or add decisions before finalizing."
        ),
        "action_card": {
            "type": "draft_link",
            "data": card,
            "requires_confirmation": False,
        },
        "asset_progress": build_asset_progress(state=STATE_DRAFT_READY, label="Review draft"),
        "suggested_replies": None,
        "citation_note": "Draft generated from confirmed asset values and scanner data.",
        "unknown_note": None,
        "caveat": "Asset values are as stated by the trustees and are not audited or appraised unless noted.",
    }
