"""Multi-turn action-card refinement.

Problem this solves (found by the 2026-12-28 acceptance session on live prod):
a member says "I want to add a brokerage account", gets a card with
description="Brokerage account" and value=null, then answers the obvious
follow-up ("it's a Fidelity account, about $85,000, ending 4471"). The model
replied "I've updated the contribution card with those details" — but nothing
merged those details into the stored card. Approving executed the blank card
and wrote a value-less Schedule A row, while the success message named the
blank record.

Root cause: card fields are only mutated by the confirm endpoint when it is
called with action=edit/approve plus edited_data. A follow-up conversational
turn takes the normal stream path, classifies as general_chat (no write
intent), and appends a new message pair. The pending card at its original index
is never revisited.

This module is called on a turn that produced NO new card. If a pending card
exists, it re-runs the extractor over the new message and merges extracted
fields into the pending card, recomputes the dry-run so validation reflects the
merged data, and returns a short description of what the card now holds so the
model can describe it instead of inventing an update.

Rules kept deliberately conservative:
  * Only non-empty extracted values are merged; a null never erases a value.
  * The card `type` is never changed — the action stays what it was.
  * If the merged card would fail its dry-run, nothing is written to the card
    and the caller is told, so the member hears a real problem instead of a
    silent success.
  * The dry_run_result of the previous card is discarded and recomputed; a
    stale "would_succeed: true" computed against old data must not survive.
"""

import logging
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

# Card `data` keys that describe the action itself rather than member-supplied
# detail. Never merged from extraction, never used to decide a merge happened.
_NON_MERGEABLE = {
    "dry_run_result",
    "doctrine_hint",
    "conversation_id",
    "assistant_message_id",
    "document_reference",
}

# Extraction sometimes returns prose wrappers; values shorter than this are
# real answers ("Fidelity", "2019", "4471").
_MAX_VALUE_LEN = 500


def _mergeable(extracted: Dict[str, Any]) -> Dict[str, Any]:
    """Extracted fields that carry real new information."""
    out = {}
    for k, v in (extracted or {}).items():
        if k in _NON_MERGEABLE:
            continue
        if v is None:
            continue
        if isinstance(v, str) and (not v.strip() or len(v) > _MAX_VALUE_LEN):
            continue
        if isinstance(v, (list, dict)) and not v:
            continue
        out[k] = v
    return out


def _changed(card_data: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """Fields whose value differs from what the card already holds."""
    diffs = {}
    for k, v in incoming.items():
        current = (card_data or {}).get(k)
        if current is None or (isinstance(current, str) and not current.strip()):
            diffs[k] = v
        elif current != v:
            diffs[k] = v
    return diffs


async def refine_pending_card(
    *,
    db,
    conversation_id: str,
    user_id: str,
    message: str,
    intent: str,
    entities: Optional[dict],
    trust_context: Optional[dict],
    trust_id: Optional[str],
) -> Tuple[Optional[dict], Optional[int], Optional[str], Optional[dict]]:
    """Merge a follow-up turn into the newest pending action card.

    Returns (merged_card, message_index, note_for_model, blocked_info).
      merged_card      -- the full updated card dict to persist (or None)
      message_index    -- index of the card in messages[]
      note_for_model   -- sentence telling the model what the card now holds
      blocked_info     -- {"reason": ...} when the merge would break the action
    """
    from approval_handler import get_latest_pending_action
    from chat_service import (
        extract_action_data,
        _map_action_card_data,
        _map_card_type_to_endpoint,
    )
    from action_layer import call_action
    from actions_seed import get_chat_intent_action

    index, card = await get_latest_pending_action(conversation_id, user_id)
    if index is None or not card:
        return None, None, None, None

    # Already decided cards are history, not something to keep editing.
    if (card.get("confirmation_status") or "pending") != "pending":
        return None, None, None, None

    card_data = dict(card.get("data") or {})
    card_type = card.get("type") or ""

    # Documents shared in this conversation are what the extractor needs to
    # read a deed or statement rather than a bare chat line.
    conv_docs = (trust_context or {}).get("conversation_documents") or []
    doc_text = "\n\n".join(
        (d.get("extracted_text") or "") for d in conv_docs if d.get("extracted_text")
    ).strip()
    doc_titles = [
        d.get("title") or "Untitled" for d in conv_docs if d.get("extracted_text")
    ]

    try:
        extracted = await extract_action_data(
            message,
            intent or "general_chat",
            entities or {},
            None,
            document_text=doc_text,
            document_titles=doc_titles,
        )
    except Exception as exc:
        logger.warning("card refinement extraction failed: %s", exc)
        return None, None, None, None

    incoming = _mergeable((extracted or {}).get("extracted") or {})
    if not incoming:
        return None, None, None, None

    diffs = _changed(card_data, incoming)
    if not diffs:
        # The turn restated what the card already had: no write needed, but tell
        # the model the card is already current so it does not claim an update.
        return None, index, _describe(card_type, card_data), None

    merged_data = dict(card_data)
    merged_data.update(diffs)
    # A dry-run computed against the old fields is not evidence about the new
    # ones. Drop it and recompute below.
    merged_data.pop("dry_run_result", None)

    blocked = None
    endpoint_type = _map_card_type_to_endpoint(card_type) if card_type else None
    action_name = get_chat_intent_action(endpoint_type) if endpoint_type else None
    if action_name and user_id and trust_id:
        try:
            mapped = _map_action_card_data(card_type, merged_data)
            if mapped is not None:
                outcome = await call_action(
                    action_name,
                    mapped,
                    user_id=user_id,
                    trust_id=trust_id,
                    surface="chat",
                    dry_run=True,
                )
                result = outcome.get("result") or {}
                errors = result.get("validation_errors") or []
                if errors:
                    # Do not persist: the member must not be able to approve a
                    # card that the action layer already knows is invalid.
                    blocked = {"reason": "; ".join(str(e) for e in errors)}
                    return None, index, None, blocked
                if outcome.get("dry_run"):
                    merged_data["dry_run_result"] = result
        except Exception as exc:
            logger.warning("card refinement dry-run failed for %s: %s",
                           action_name, exc)

    merged_card = dict(card)
    merged_card["data"] = merged_data
    merged_card["confirmation_status"] = "pending"

    return merged_card, index, _describe(card_type, merged_data), None


def _describe(card_type: str, data: Dict[str, Any]) -> str:
    """One line telling the model what the pending card actually contains."""
    label = card_type.replace("_preview", "").replace("_", " ") or "action"
    parts = []
    for key in (
        "description", "name", "asset_type", "institution",
        "account_last_four", "value", "date_acquired", "grantor_name",
        "beneficiary_name", "amount", "date",
    ):
        v = (data or {}).get(key)
        if v not in (None, "", [], {}):
            parts.append(f"{key}={v}")
    detail = ", ".join(parts) if parts else "no fields recorded yet"
    return (
        f"The pending {label} card now holds: {detail}. Describe the card as it "
        f"now stands. Do not claim the card was updated unless you list exactly "
        f"these values, and never state a value the card does not contain."
    )


async def persist_merged_card(
    *, db, conversation_id: str, user_id: str, index: int, merged_card: dict
) -> bool:
    """Write the merged card back onto its original message index."""
    try:
        res = await db.chat_conversations.update_one(
            {"conversation_id": conversation_id, "user_id": user_id},
            {
                "$set": {
                    f"messages.{index}.action_card.data": merged_card.get("data", {}),
                    f"messages.{index}.action_card.confirmation_status": "pending",
                }
            },
        )
        return bool(getattr(res, "modified_count", 0))
    except Exception as exc:
        logger.warning("persist_merged_card failed: %s", exc)
        return False
