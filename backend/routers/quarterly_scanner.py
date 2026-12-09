# Quarterly scanner router — Phase-1 auto-assembly digest for quarterly minutes
# Contract: GET /quarterly-scan/{trust_id}?year&quarter → grouped items + summary + dedup + overdue tasks
from fastapi import APIRouter, HTTPException, Depends, Query
from datetime import datetime, timezone
from typing import List, Optional
import uuid

from database import db
from dependencies import get_current_user, require_write_access, require_org_grant
from models import GrantLevel

router = APIRouter(tags=["quarterly-scan"])


# ─── Helpers ────────────────────────────────────────────────────────────────

_GROUP_LABELS = {
    "financial_activity": "Financial Activity",
    "assets_safeguarding": "Assets & Safeguarding",
    "people_governance": "People & Governance",
    "structural_documentation": "Structural & Documentation",
    "compliance_external": "Compliance & External",
}


def _quarter_bounds(year: int, quarter: int) -> tuple[str, str]:
    """Return (start_date, end_date) as inclusive ISO strings for a calendar quarter."""
    if quarter == 1:
        return (f"{year}-01-01", f"{year}-03-31")
    if quarter == 2:
        return (f"{year}-04-01", f"{year}-06-30")
    if quarter == 3:
        return (f"{year}-07-01", f"{year}-09-30")
    return (f"{year}-10-01", f"{year}-12-31")


def _date_in_window(date_str: Optional[str], start: str, end: str) -> bool:
    """Inclusive string-date compare; truncates ISO datetimes to date part."""
    if not date_str:
        return False
    d = date_str[:10]
    return start <= d <= end


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _quarter_end(year: int, quarter: int) -> str:
    """Return the inclusive end date for a calendar quarter."""
    if quarter == 1:
        return f"{year}-03-31"
    if quarter == 2:
        return f"{year}-06-30"
    if quarter == 3:
        return f"{year}-09-30"
    return f"{year}-12-31"


def _item_id(source_collection: str, source_ref: str, item_type: str) -> str:
    """Stable identifier for digest items."""
    ref_short = source_ref[:12] if source_ref else "none"
    return f"{source_collection}:{ref_short}:{item_type}"


# ─── Item builders ───────────────────────────────────────────────────────────

def _txn_to_item(txn: dict) -> dict:
    """Map a transaction document to a scanner item."""
    direction = txn.get("direction", "")
    amount = float(txn.get("amount") or 0)
    label = txn.get("purpose_memo", "Transaction")
    if direction == "inflow":
        item_type = "income"
    elif direction == "outflow":
        item_type = "expense"
    else:
        item_type = "transaction"
    group = "financial_activity"
    if item_type == "income":
        label = f"Income: {label}" if not label.startswith("Income") else label
    return {
        "item_id": _item_id("transactions", txn.get("transaction_id", ""), item_type),
        "type": item_type,
        "label": label,
        "amount": amount,
        "date": txn.get("date", ""),
        "provenance": "Transactions",
        "source_collection": "transactions",
        "source_ref": txn.get("transaction_id", ""),
        "material": amount > 0,
        "included_default": True,
    }


def _dist_to_item(dist: dict) -> dict:
    """Map a distribution document to a scanner item."""
    amount = float(dist.get("amount") or 0)
    beneficiary = dist.get("beneficiary_name", "")
    label = f"Distribution to {beneficiary}" if beneficiary else "Distribution"
    return {
        "item_id": _item_id("distribution_records", dist.get("distribution_id", ""), "distribution"),
        "type": "distribution",
        "label": label,
        "amount": amount,
        "date": dist.get("date", ""),
        "provenance": "Distributions",
        "source_collection": "distribution_records",
        "source_ref": dist.get("distribution_id", ""),
        "material": amount > 0,
        "included_default": True,
    }


def _schedule_a_added_item(item: dict) -> dict:
    """Map a Schedule A item (addition via date_conveyed) to a scanner item."""
    amount = float(item.get("approximate_value") or 0)
    label = f"Asset added: {item.get('description', 'Asset')}"
    return {
        "item_id": _item_id("schedule_a_items", item.get("item_id", ""), "asset_addition"),
        "type": "asset_addition",
        "label": label,
        "amount": amount if amount > 0 else None,
        "date": item.get("date_conveyed", ""),
        "provenance": "Schedule A",
        "source_collection": "schedule_a_items",
        "source_ref": item.get("item_id", ""),
        "material": True,
        "included_default": True,
    }


def _schedule_a_disposition_item(item: dict) -> dict:
    """Map a Schedule A item disposition to a scanner item."""
    amount = float(item.get("disposition_value") or item.get("approximate_value") or 0)
    label = f"Asset disposition: {item.get('description', 'Asset')}"
    return {
        "item_id": _item_id("schedule_a_items", item.get("item_id", ""), "asset_disposition"),
        "type": "asset_disposition",
        "label": label,
        "amount": amount if amount > 0 else None,
        "date": item.get("disposition_date", ""),
        "provenance": "Schedule A",
        "source_collection": "schedule_a_items",
        "source_ref": item.get("item_id", ""),
        "material": True,
        "included_default": True,
    }


def _minutes_to_item(minutes: dict) -> dict:
    """Map an event minutes record to a scanner item."""
    mtype = minutes.get("minutes_type", "meeting")
    label = f"Event minutes: {mtype.replace('_', ' ').title()}"
    return {
        "item_id": _item_id("minutes_records", minutes.get("minutes_id", ""), "event_minutes"),
        "type": "event_minutes",
        "label": label,
        "amount": None,
        "date": minutes.get("meeting_date", ""),
        "provenance": f"Event Minutes {minutes.get('meeting_date', '')[:10]}",
        "source_collection": "minutes_records",
        "source_ref": minutes.get("minutes_id", ""),
        "material": True,
        "included_default": True,
    }


# ─── Route ────────────────────────────────────────────────────────────────────

@router.get("/quarterly-scan/{trust_id}")
async def get_quarterly_scan(
    trust_id: str,
    year: int = Query(..., ge=2000, le=2100),
    quarter: int = Query(..., ge=1, le=4),
    user: dict = Depends(get_current_user),
):
    """Return a digest of trust activity for a given quarter.

    Items are grouped by fiduciary-duty-aligned taxonomy and include provenance.
    Dedupulation: schedule_a_item.minutes_ref → a minutes record with meeting_date
    in the window suppresses the minutes record (the Schedule A item is canonical).
    """
    user = await require_org_grant(trust_id, min_level=GrantLevel.viewer, user=user)
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust and user.get("org_grant"):
        trust = await db.trusts.find_one({"trust_id": trust_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    q_start, q_end = _quarter_bounds(year, quarter)
    today = _today_str()
    period_closed = today > q_end

    # ── Parallel queries ──────────────────────────────────────────────────────
    # NOTE: To avoid a collection scan on date fields, the following indexes
    # are recommended (documented here; runtime works without them):
    #   db.transactions.create_index([("trust_id", 1), ("date", 1)])
    #   db.distribution_records.create_index([("trust_id", 1), ("date", 1)])
    #   db.schedule_a_items.create_index([("trust_id", 1), ("date_conveyed", 1)])
    #   db.schedule_a_items.create_index([("trust_id", 1), ("disposition_date", 1)])
    #   db.minutes_records.create_index([("trust_id", 1), ("meeting_date", 1)])
    #   db.governance_tasks.create_index([("trust_id", 1), ("task_type", 1)])

    items_query = {"trust_id": trust_id}
    if not user.get("org_grant"):
        items_query["user_id"] = user["user_id"]

    txns = await db.transactions.find(items_query, {"_id": 0}).to_list(length=None)
    dists = await db.distribution_records.find(items_query, {"_id": 0}).to_list(length=None)
    schedule_items = await db.schedule_a_items.find(items_query, {"_id": 0}).to_list(length=None)
    minutes_records = await db.minutes_records.find(items_query, {"_id": 0}).to_list(length=None)

    tasks_query = {"trust_id": trust_id, "task_type": "quarterly_review"}
    if not user.get("org_grant"):
        tasks_query["user_id"] = user["user_id"]
    tasks = await db.governance_tasks.find(tasks_query, {"_id": 0}).to_list(length=None)

    # ── Build item pool ─────────────────────────────────────────────────────
    raw_items: list[dict] = []
    deduped: list[str] = []

    # Transactions
    for txn in txns:
        if _date_in_window(txn.get("date"), q_start, q_end):
            raw_items.append(_txn_to_item(txn))

    # Distributions
    for dist in dists:
        if _date_in_window(dist.get("date"), q_start, q_end):
            raw_items.append(_dist_to_item(dist))

    # Schedule A items (additions via date_conveyed)
    minutes_ref_map: dict[str, str] = {}
    for item in schedule_items:
        in_window = False
        if _date_in_window(item.get("date_conveyed"), q_start, q_end):
            raw_items.append(_schedule_a_added_item(item))
            in_window = True
        if _date_in_window(item.get("disposition_date"), q_start, q_end):
            raw_items.append(_schedule_a_disposition_item(item))
            in_window = True
        # Dedup suppression is window-scoped (2026-12-07 review fix): only an
        # item THAT HAPPENED this quarter suppresses its linked minutes record.
        # Collecting refs from all trust items let a PRIOR-quarter asset's
        # minutes_ref suppress a current-quarter minutes record (false dedup).
        if in_window:
            mref = item.get("minutes_ref")
            if mref:
                minutes_ref_map[mref] = item.get("item_id", "")

    # Minutes records — dedup via minutes_ref
    for minutes in minutes_records:
        if _date_in_window(minutes.get("meeting_date"), q_start, q_end):
            m_id = minutes.get("minutes_id", "")
            if m_id in minutes_ref_map:
                deduped.append(m_id)
                continue
            raw_items.append(_minutes_to_item(minutes))

    # ── Group items ─────────────────────────────────────────────────────────
    groups: list[dict] = []
    for gkey in _GROUP_LABELS:
        group_items = [it for it in raw_items if it.get("group") == gkey]
        # Fallback assignment for items that don't have explicit group
        if not group_items:
            pass
        groups.append({
            "group": gkey,
            "label": _GROUP_LABELS[gkey],
            "items": [],
        })

    # Re-assign groups based on type
    type_to_group = {
        "income": "financial_activity",
        "expense": "financial_activity",
        "transaction": "financial_activity",
        "distribution": "financial_activity",
        "asset_addition": "assets_safeguarding",
        "asset_disposition": "assets_safeguarding",
        "event_minutes": "structural_documentation",
    }
    for it in raw_items:
        gkey = type_to_group.get(it["type"], "structural_documentation")
        it["group"] = gkey

    # Rebuild groups with items
    groups = []
    for gkey in _GROUP_LABELS:
        group_items = [it for it in raw_items if it.get("group") == gkey]
        groups.append({
            "group": gkey,
            "label": _GROUP_LABELS[gkey],
            "items": group_items,
        })

    # ── Summary scalars ─────────────────────────────────────────────────────
    total_income = sum(
        float(it.get("amount") or 0) for it in raw_items
        if it["type"] == "income"
    )
    total_expenses = sum(
        float(it.get("amount") or 0) for it in raw_items
        if it["type"] == "expense"
    )
    total_distributions = sum(
        float(it.get("amount") or 0) for it in raw_items
        if it["type"] == "distribution"
    )
    asset_count = len([it for it in raw_items if it["type"] in ("asset_addition", "asset_disposition")])

    # ── Overdue quarters ────────────────────────────────────────────────────
    open_overdue_quarters: list[dict] = []
    today_str = _today_str()
    for task in tasks:
        if task.get("completed_at"):
            continue
        due = (task.get("due_date") or "")[:10]
        if not due:
            continue
        # Infer target quarter from due_date minus 90 days (task created ~90 days before due)
        try:
            due_dt = datetime.strptime(due, "%Y-%m-%d")
            inferred = due_dt - __import__("datetime").timedelta(days=90)
            t_year = inferred.year
            t_month = inferred.month
            t_quarter = (t_month - 1) // 3 + 1
            target_end = _quarter_end(t_year, t_quarter)
            # Only include if the target quarter has already passed
            if target_end < today_str:
                open_overdue_quarters.append({
                    "year": t_year,
                    "quarter": t_quarter,
                    "task_id": task.get("task_id", ""),
                })
        except Exception:
            pass

    # ── Quiet quarter ───────────────────────────────────────────────────────
    quiet_quarter = len([it for it in raw_items if it.get("included_default", True)]) == 0

    return {
        "trust_id": trust_id,
        "year": year,
        "quarter": quarter,
        "period": {
            "start": q_start,
            "end": q_end,
            "closed": period_closed,
        },
        "open_overdue_quarters": open_overdue_quarters,
        "groups": groups,
        "summary": {
            "total_income": total_income,
            "total_expenses": total_expenses,
            "total_distributions": total_distributions,
            "asset_count": asset_count,
        },
        "quiet_quarter": quiet_quarter,
        "deduped": deduped,
    }
