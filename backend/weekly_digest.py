"""Weekly Digest (G5) — what changed this week, what's due next week, suggested actions.

Deterministic, DB-grounded digest.  Reuses change_brief and deadline_inbox.
Suggested actions become action-card stubs (deep-linkable, never auto-execute).
"""
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from database import db


async def build_weekly_digest(
    trust_id: str,
    user_id: str,
) -> tuple[str, str, Optional[str], Optional[list]]:
    """Build a weekly digest.

    Returns (answer_text, citation_note, unknown_note, suggested_actions).
    suggested_actions is a list of action-card dicts the frontend can render.
    """
    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    next_week_end = (datetime.now(timezone.utc).date() + timedelta(days=14)).isoformat()

    # ── What changed this week ──
    from change_brief import (
        _recent_assets, _recent_beneficiaries, _recent_distributions,
        _recent_documents, _recent_deadlines, _recent_ledger_actions,
    )

    assets = await _recent_assets(trust_id, user_id, since)
    beneficiaries = await _recent_beneficiaries(trust_id, user_id, since)
    distributions = await _recent_distributions(trust_id, user_id, since)
    documents = await _recent_documents(trust_id, user_id, since)
    deadlines = await _recent_deadlines(trust_id, user_id, since)
    ledger = await _recent_ledger_actions(trust_id, user_id, since)

    changes = (
        [(a, "asset") for a in assets]
        + [(b, "beneficiary") for b in beneficiaries]
        + [(d, "distribution") for d in distributions]
        + [(doc, "document") for doc in documents]
        + [(dl, "deadline") for dl in deadlines]
        + [(le, "ledger") for le in ledger]
    )

    # ── What's due next week ──
    from deadline_inbox import _deadlines as _dl_deadlines, _governance_tasks, _days_remaining

    upcoming = await _dl_deadlines(user_id, trust_id, days=14)
    tasks = await _governance_tasks(user_id, trust_id, days=14)
    due_next = upcoming + tasks
    due_next.sort(key=lambda x: x.get("days_remaining") or 9999)

    # ── Attention scan for suggested actions ──
    from attention import scan_needs_attention
    attention_items = await scan_needs_attention(trust_id, user_id)
    open_attention = [a for a in attention_items if not a.get("dismissed")]

    lines = ["## Weekly Digest"]
    lines.append("TrustOffice summary for the past 7 days and the week ahead.")

    # Changes
    lines.append(f"\n**What changed ({len(changes)} items):**")
    if not changes:
        lines.append("• No material changes recorded this week.")
    else:
        summary_counts: Dict[str, int] = {}
        for _item, ctype in changes:
            summary_counts[ctype] = summary_counts.get(ctype, 0) + 1
        for ctype, count in sorted(summary_counts.items()):
            lines.append(f"• {count} {ctype}{'s' if count != 1 else ''}")
        if len(changes) > 0:
            lines.append("\nAsk for a **change brief** to see the full list.")

    # Due next week
    lines.append(f"\n**Due in the next 14 days ({len(due_next)} items):**")
    if not due_next:
        lines.append("• Nothing due in the next 14 days.")
    else:
        for item in due_next[:7]:
            dr = item.get("days_remaining")
            dr_str = f" ({dr} days)" if dr is not None else ""
            lines.append(f"• **{item['title']}**{dr_str}")
        if len(due_next) > 7:
            lines.append(f"• ...and {len(due_next) - 7} more. Ask for **deadline inbox** to see all.")

    # Suggested actions
    suggested_actions: List[dict] = []
    lines.append("\n**Suggested actions:**")
    if open_attention:
        lines.append(f"• {len(open_attention)} attention item(s) need review.")
        suggested_actions.append({
            "type": "needs_attention",
            "label": "Review attention items",
            "url": f"/trusts/{trust_id}/attention",
            "intent": "whats_needs_attention",
        })
    if due_next:
        lines.append(f"• {len(due_next)} upcoming deadline(s) / task(s).")
        suggested_actions.append({
            "type": "deadline_inbox",
            "label": "View deadline inbox",
            "url": f"/deadlines?trust_id={trust_id}",
            "intent": "deadline_inbox",
        })
    if not changes and not open_attention and not due_next:
        lines.append("• Everything looks quiet. Consider reviewing trust documents or updating asset valuations.")
        suggested_actions.append({
            "type": "review_documents",
            "label": "Review documents",
            "url": f"/vault?trust_id={trust_id}",
            "intent": "review_document",
        })

    lines.append("\n—\n*This digest reflects only what is recorded in TrustOffice. It is not a legal compliance opinion.*")

    answer = "\n".join(lines)
    citation = (
        f"Weekly digest drawn from changes ({len(changes)}), due items ({len(due_next)}), "
        f"attention scan ({len(open_attention)})."
    )
    return answer, citation, None, suggested_actions


async def build_email_digest_payload(
    trust_id: str,
    user_id: str,
) -> dict:
    """Build the payload for a weekly-digest email stub.

    Returns a dict ready for the frontend email confirmation flow.
    Records to the ledger on explicit user confirmation.
    """
    text, citation, _unknown, actions = await build_weekly_digest(trust_id, user_id)
    return {
        "subject": "Weekly Digest",
        "preview_text": text.split("\n")[0] if text else "",
        "body_markdown": text,
        "suggested_actions": actions or [],
        "trust_id": trust_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "citation_note": citation,
        "requires_confirmation": True,
        "email_delivery_scope": "weekly_digest",
    }
