"""Read-only status cards for the Trust Assistant (Wave 2).

Deterministic, DB-backed summaries with no false reassurance.
All functions are async and trust-scoped.
"""
import re
from datetime import datetime, timezone
from typing import Optional

from database import db


async def build_compliance_status(trust_id: str, user_id: str) -> tuple[str, str, Optional[str]]:
    """Build a compliance-status read-only card.

    Returns (answer_text, citation_note, unknown_note).
    """
    # Fetch trust and state profile
    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "name": 1, "state_code": 1, "jurisdiction": 1, "status": 1, "start_date": 1}
    )
    state_code = (trust or {}).get("state_code", "")
    profile = None
    if state_code:
        profile = await db.state_compliance_profiles.find_one(
            {"_id": str(state_code).upper()},
            {"_id": 0, "state_name": 1, "utc_adopted": 1, "accounting_frequency": 1,
             "notice_required": 1, "notice_timing_days": 1, "utc_note": 1,
             "trustee_removal_standard": 1, "spendthrift_default": 1},
        )

    lines = ["## Compliance Status"]

    if not trust:
        lines.append("• Trust profile: **not found** — data is missing.")
        return "\n".join(lines), "Trust record missing.", "Unable to locate this trust in your account."

    lines.append(f"• Trust: **{trust.get('name', 'Unnamed')}**")
    lines.append(f"• State: **{state_code or 'Not set'}**")

    if not profile:
        lines.append("• State compliance profile: **not on file** — we don't have jurisdiction rules loaded for this state.")
    else:
        state_name = profile.get('state_name', state_code)
        lines.append(f"• State: **{state_name}**")
        lines.append(f"• UTC adopted: **{profile.get('utc_adopted', 'unknown')}**")
        af = profile.get('accounting_frequency', '')
        if af:
            lines.append(f"• Accounting frequency: **{af}**")
        nr = profile.get('notice_required')
        if nr is True:
            nt = profile.get('notice_timing_days', '')
            lines.append(f"• Beneficiary notice: **required** ({nt} days)")
        elif nr is False:
            lines.append("• Beneficiary notice: **not required**")
        else:
            lines.append("• Beneficiary notice: **unknown** — no data on file.")
        trs = profile.get('trustee_removal_standard', '')
        if trs:
            lines.append(f"• Trustee removal standard: **{trs}**")
        sd = profile.get('spendthrift_default')
        if sd is True:
            lines.append("• Spendthrift protection: **default yes**")
        elif sd is False:
            lines.append("• Spendthrift protection: **default no**")
        else:
            lines.append("• Spendthrift protection: **unknown** — no data on file.")

    # Deadlines on file
    two_weeks = (datetime.now(timezone.utc) + __import__('datetime').timedelta(days=14)).isoformat()
    deadlines = await db.governance_tasks.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "completed_at": None,
            "due_date": {"$lte": two_weeks},
        },
        {"_id": 0, "task_type": 1, "due_date": 1, "description": 1, "priority": 1}
    ).sort("due_date", 1).limit(5).to_list(5)
    if deadlines:
        lines.append(f"• Upcoming deadlines: **{len(deadlines)}** within 14 days")
        for d in deadlines:
            dd = (d.get("due_date") or "")[:10]
            lines.append(f"  – {d.get('task_type', 'task')} due {dd}")
    else:
        lines.append("• Upcoming deadlines: **none scheduled** within 14 days.")

    lines.append("\n—\n*This is a read-only summary based on records within TrustOffice. It is not a legal compliance opinion.*")

    answer = "\n".join(lines)
    citation_note = "Compliance data drawn from state_compliance_profiles + governance_tasks."
    unknown_note = None if profile else "State compliance profile missing — jurisdiction rules unavailable."
    return answer, citation_note, unknown_note


async def build_financial_overview(trust_id: str, user_id: str) -> tuple[str, str, Optional[str]]:
    """Build a financial-overview read-only card.

    Pulls Schedule A totals, recent transactions, distribution history.
    Returns (answer_text, citation_note, unknown_note).
    """
    lines = ["## Financial Overview"]

    # Schedule A totals
    assets = await db.schedule_a_items.find(
        {"trust_id": trust_id, "user_id": user_id, "status": "active"},
        {"_id": 0, "approximate_value": 1, "category": 1, "description": 1},
    ).to_list(1000)
    total_value = sum(a.get("approximate_value", 0) or 0 for a in assets)
    if assets:
        lines.append(f"• Schedule A assets: **{len(assets)}** active item(s), total estimated value **${total_value:,.2f}**")
    else:
        lines.append("• Schedule A assets: **none on file** — add assets to see totals.")

    # Recent transactions (last 90 days)
    ninety_days = (datetime.now(timezone.utc) - __import__('datetime').timedelta(days=90)).isoformat()
    transactions = await db.transactions.find(
        {"trust_id": trust_id, "user_id": user_id, "date": {"$gte": ninety_days}},
        {"_id": 0, "amount": 1, "type": 1, "category": 1, "date": 1, "description": 1},
    ).sort("date", -1).limit(5).to_list(5)
    if transactions:
        lines.append(f"• Recent transactions (90 days): **{len(transactions)}**")
        for t in transactions:
            amt = t.get("amount", 0) or 0
            dt = (t.get("date") or "")[:10]
            lines.append(f"  – {t.get('type', 'transaction')} ${amt:,.2f} on {dt}")
    else:
        lines.append("• Recent transactions (90 days): **none recorded**.")

    # Distribution history (last 12 months)
    one_year = (datetime.now(timezone.utc) - __import__('datetime').timedelta(days=365)).isoformat()
    distributions = await db.distribution_records.find(
        {"trust_id": trust_id, "user_id": user_id, "date": {"$gte": one_year}},
        {"_id": 0, "amount": 1, "beneficiary_name": 1, "date": 1, "status": 1},
    ).sort("date", -1).limit(5).to_list(5)
    if distributions:
        total_distributed = sum(d.get("amount", 0) or 0 for d in distributions)
        lines.append(f"• Distributions (last 12 months): **{len(distributions)}** total **${total_distributed:,.2f}**")
        for d in distributions:
            amt = d.get("amount", 0) or 0
            dt = (d.get("date") or "")[:10]
            status = d.get("status", "")
            lines.append(f"  – ${amt:,.2f} to {d.get('beneficiary_name', 'unknown')} on {dt} ({status})")
    else:
        lines.append("• Distributions (last 12 months): **none recorded**.")

    lines.append("\n—\n*This is a read-only summary based on records within TrustOffice. Verify all figures before making decisions.*")

    answer = "\n".join(lines)
    citation_note = "Financial data drawn from schedule_a_items, transactions, distribution_records."
    unknown_note = None
    return answer, citation_note, unknown_note
