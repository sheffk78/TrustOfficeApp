"""Change Brief (G3) — deterministic, DB-grounded 'what changed and what it means'.

Scans real collections for material changes on a trust, returns a plain-language
brief.  No fabrication: every claim is asserted against a seeded/read-back record.
"""
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from database import db


def _days_ago(n: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=n)).isoformat()


async def _recent_assets(trust_id: str, user_id: str, since: str) -> List[dict]:
    """Assets created or updated since `since`."""
    return await db.schedule_a.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "updated_at": {"$gte": since},
        },
        {"_id": 0, "asset_id": 1, "description": 1, "value": 1, "asset_type": 1, "updated_at": 1},
    ).sort("updated_at", -1).limit(20).to_list(20)


async def _recent_beneficiaries(trust_id: str, user_id: str, since: str) -> List[dict]:
    """Beneficiary changes since `since`."""
    return await db.beneficiaries.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "updated_at": {"$gte": since},
        },
        {"_id": 0, "beneficiary_id": 1, "name": 1, "allocation_pct": 1, "status": 1, "updated_at": 1},
    ).sort("updated_at", -1).limit(20).to_list(20)


async def _recent_distributions(trust_id: str, user_id: str, since: str) -> List[dict]:
    return await db.distributions.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "created_at": {"$gte": since},
        },
        {"_id": 0, "distribution_id": 1, "amount": 1, "purpose": 1, "status": 1, "created_at": 1},
    ).sort("created_at", -1).limit(20).to_list(20)


async def _recent_documents(trust_id: str, user_id: str, since: str) -> List[dict]:
    return await db.vault_documents.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "created_at": {"$gte": since},
        },
        {"_id": 0, "doc_id": 1, "title": 1, "category": 1, "created_at": 1},
    ).sort("created_at", -1).limit(20).to_list(20)


async def _recent_deadlines(trust_id: str, user_id: str, since: str) -> List[dict]:
    return await db.deadlines.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "created_at": {"$gte": since},
        },
        {"_id": 0, "deadline_id": 1, "title": 1, "due_date": 1, "category": 1, "created_at": 1},
    ).sort("created_at", -1).limit(20).to_list(20)


async def _recent_ledger_actions(trust_id: str, user_id: str, since: str) -> List[dict]:
    return await db.action_executions.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "created_at": {"$gte": since},
            "status": {"$in": ["completed", "pending"]},
        },
        {"_id": 0, "action_type": 1, "status": 1, "created_at": 1, "verification_result": 1},
    ).sort("created_at", -1).limit(20).to_list(20)


def _format_change(item: dict, change_type: str) -> str:
    """Single-line change description."""
    if change_type == "asset":
        desc = item.get("description", "Unnamed asset")
        val = item.get("value")
        val_str = f" ({val})" if val is not None else ""
        return f"• Asset updated: **{desc}**{val_str}"
    if change_type == "beneficiary":
        name = item.get("name", "Unnamed beneficiary")
        alloc = item.get("allocation_pct")
        alloc_str = f" — allocation {alloc}%" if alloc is not None else ""
        return f"• Beneficiary change: **{name}**{alloc_str}"
    if change_type == "distribution":
        amt = item.get("amount")
        purpose = item.get("purpose", "Unnamed distribution")
        amt_str = f" of {amt}" if amt is not None else ""
        return f"• Distribution recorded{amt_str}: **{purpose}**"
    if change_type == "document":
        title = item.get("title", "Untitled document")
        cat = item.get("category", "")
        cat_str = f" ({cat})" if cat else ""
        return f"• Document added{cat_str}: **{title}**"
    if change_type == "deadline":
        title = item.get("title", "Unnamed deadline")
        dd = (item.get("due_date") or "")[:10]
        return f"• Deadline added: **{title}** due {dd}"
    if change_type == "ledger":
        at = item.get("action_type", "action")
        st = item.get("status", "")
        return f"• Action executed: **{at}** ({st})"
    return f"• Change: {item}"


async def build_change_brief(
    trust_id: str,
    user_id: str,
    lookback_days: int = 14,
) -> tuple[str, str, Optional[str]]:
    """Build a plain-language change brief.

    Returns (answer_text, citation_note, unknown_note).
    """
    since = _days_ago(lookback_days)

    assets = await _recent_assets(trust_id, user_id, since)
    beneficiaries = await _recent_beneficiaries(trust_id, user_id, since)
    distributions = await _recent_distributions(trust_id, user_id, since)
    documents = await _recent_documents(trust_id, user_id, since)
    deadlines = await _recent_deadlines(trust_id, user_id, since)
    ledger = await _recent_ledger_actions(trust_id, user_id, since)

    all_changes = (
        [(a, "asset") for a in assets]
        + [(b, "beneficiary") for b in beneficiaries]
        + [(d, "distribution") for d in distributions]
        + [(doc, "document") for doc in documents]
        + [(dl, "deadline") for dl in deadlines]
        + [(le, "ledger") for le in ledger]
    )

    # Sort by timestamp desc
    all_changes.sort(key=lambda x: x[0].get("updated_at", x[0].get("created_at", "")), reverse=True)

    lines = ["## Change Brief"]
    lines.append(f"Changes in the last {lookback_days} days based on TrustOffice records.")

    if not all_changes:
        lines.append("\nNo material changes recorded in this period.")
        lines.append("\n—\n*This brief reflects only what is recorded in TrustOffice. If you made changes outside the system, they will not appear here.*")
        return "\n".join(lines), "No changes found in the lookback period.", None

    for item, ctype in all_changes[:15]:
        lines.append(_format_change(item, ctype))

    lines.append("\n—\n*This brief reflects only what is recorded in TrustOffice. If you made changes outside the system, they will not appear here. Suggested next steps appear in the Weekly Digest.*")

    answer = "\n".join(lines)
    citation = (
        f"Change brief drawn from schedule_a ({len(assets)}), beneficiaries ({len(beneficiaries)}), "
        f"distributions ({len(distributions)}), vault_documents ({len(documents)}), "
        f"deadlines ({len(deadlines)}), action_executions ({len(ledger)})."
    )
    return answer, citation, None
