"""quarterly_review_wizard.py — guided quarterly review flow.

Wave 3 (2026-12-04): a read-only aggregation that surfaces gaps and proposes
action cards. Every number is grounded in existing data endpoints; no
fabrication.
"""
from datetime import datetime, timedelta, timezone
from typing import Any


async def build_quarterly_review(
    db,
    trust_id: str,
    user_id: str,
) -> dict[str, Any]:
    """
    Gather attention items, deadlines, recent transactions, valuation staleness,
    and propose 2-5 action cards to close gaps.
    """
    now = datetime.now(timezone.utc)
    quarter_start = now - timedelta(days=90)

    review = {
        "as_of": now.isoformat(),
        "trust_id": trust_id,
        "attention_items": [],
        "deadlines": [],
        "recent_transactions_summary": {},
        "valuation_staleness": {},
        "proposed_actions": [],
    }

    # 1. Attention items
    # 1a. Distributions awaiting solvency confirmation
    unsolved = await db.distribution_records.count_documents({
        "trust_id": trust_id,
        "user_id": user_id,
        "status": {"$in": ["review", "pending"]},
        "solvency_confirmed": {"$ne": True},
    })
    if unsolved > 0:
        review["attention_items"].append({
            "type": "unconfirmed_distributions",
            "severity": "high" if unsolved > 2 else "medium",
            "count": unsolved,
            "message": f"{unsolved} distribution(s) awaiting solvency confirmation before execution.",
            "link": "/distributions",
        })

    # 1b. Overdue tasks
    overdue_tasks = await db.governance_tasks.find({
        "trust_id": trust_id,
        "user_id": user_id,
        "status": {"$in": ["open", "in_progress"]},
        "due_date": {"$lt": now.strftime("%Y-%m-%d")},
    }, {"_id": 0, "task_id": 1, "title": 1, "due_date": 1}).to_list(None)
    if overdue_tasks:
        review["attention_items"].append({
            "type": "overdue_tasks",
            "severity": "high" if len(overdue_tasks) > 3 else "medium",
            "count": len(overdue_tasks),
            "message": f"{len(overdue_tasks)} task(s) overdue.",
            "tasks": [{"task_id": t["task_id"], "title": t.get("title", ""), "due_date": t.get("due_date", "")} for t in overdue_tasks[:5]],
            "link": "/tasks",
        })

    # 1c. Unfinalized minutes from approved distributions
    dists_no_minutes = await db.distribution_records.find({
        "trust_id": trust_id,
        "user_id": user_id,
        "status": "executed",
    }, {"_id": 0, "distribution_id": 1, "beneficiary_name": 1, "date": 1}).to_list(None)
    # Check which ones lack minutes
    missing_minutes = []
    for d in dists_no_minutes:
        has_min = await db.minutes_records.find_one({
            "trust_id": trust_id,
            "user_id": user_id,
            "distribution_id": d["distribution_id"],
        }, {"_id": 0, "minutes_id": 1})
        if not has_min:
            missing_minutes.append(d)
    if missing_minutes:
        review["attention_items"].append({
            "type": "missing_distribution_minutes",
            "severity": "medium",
            "count": len(missing_minutes),
            "message": f"{len(missing_minutes)} executed distribution(s) lack minutes.",
            "link": "/minutes",
        })

    # 2. Deadlines — upcoming quarter-end filings (approximated)
    quarter_end_months = [3, 6, 9, 12]
    current_month = now.month
    next_q_end = next((m for m in quarter_end_months if m > current_month), 3)
    next_q_end_year = now.year if next_q_end > current_month else now.year + 1
    # Approximate deadline: 45 days after quarter end
    q_end_date = datetime(next_q_end_year, next_q_end, 1, tzinfo=timezone.utc) - timedelta(days=1)
    filing_deadline = q_end_date + timedelta(days=45)
    days_until = (filing_deadline - now).days
    review["deadlines"].append({
        "type": "quarterly_filing",
        "description": "Estimated quarterly trustee report filing",
        "due_date": filing_deadline.strftime("%Y-%m-%d"),
        "days_remaining": days_until,
        "urgent": days_until < 14,
    })

    # 3. Recent transactions summary (last 90 days)
    recent_txns = await db.transactions.find({
        "trust_id": trust_id,
        "user_id": user_id,
        "date": {"$gte": quarter_start.strftime("%Y-%m-%d")},
    }, {"_id": 0, "amount": 1, "direction": 1, "category": 1}).to_list(None)
    inflows = sum(float(t["amount"]) for t in recent_txns if str(t.get("direction", "")).lower() == "in")
    outflows = sum(float(t["amount"]) for t in recent_txns if str(t.get("direction", "")).lower() == "out")
    review["recent_transactions_summary"] = {
        "period_days": 90,
        "transaction_count": len(recent_txns),
        "total_inflows": round(inflows, 2),
        "total_outflows": round(outflows, 2),
        "net_change": round(inflows - outflows, 2),
    }

    # 4. Valuation staleness — Schedule A items older than 1 year
    one_year_ago = (now - timedelta(days=365)).strftime("%Y-%m-%d")
    stale_assets = await db.schedule_a_items.count_documents({
        "trust_id": trust_id,
        "user_id": user_id,
        "status": {"$ne": "deleted"},
        "$or": [
            {"valuation_date": {"$lt": one_year_ago}},
            {"date_conveyed": {"$lt": one_year_ago}, "valuation_date": None},
        ],
    })
    review["valuation_staleness"] = {
        "stale_asset_count": stale_assets,
        "threshold_days": 365,
        "message": f"{stale_assets} asset(s) have not been revalued in over a year." if stale_assets else "All assets appear up to date.",
    }

    # 5. Proposed action cards (2-5)
    proposed: list[dict[str, Any]] = []

    # 5a. If stale assets, propose an asset update
    if stale_assets > 0:
        proposed.append({
            "card_type": "asset_update_preview",
            "reason": "valuation_staleness",
            "title": "Revalue stale Schedule A assets",
            "description": f"{stale_assets} asset(s) need updated valuations for accurate reporting.",
        })

    # 5b. If missing minutes, propose distribution_minutes entries
    if missing_minutes:
        for d in missing_minutes[:2]:
            proposed.append({
                "card_type": "distribution_minutes_preview",
                "reason": "missing_distribution_minutes",
                "title": f"Minutes for distribution to {d.get('beneficiary_name', 'Unknown')}",
                "data": {
                    "distribution_id": d["distribution_id"],
                    "meeting_date": d.get("date", now.strftime("%Y-%m-%d")),
                },
            })

    # 5c. If unconfirmed distributions, propose a task to confirm solvency
    if unsolved > 0:
        proposed.append({
            "card_type": "task_preview",
            "reason": "unconfirmed_distributions",
            "title": "Confirm solvency for pending distributions",
            "data": {
                "task_type": "trustee_duty",
                "title": "Confirm solvency for pending distributions",
                "description": f"{unsolved} distribution(s) require solvency confirmation before execution.",
                "due_date": (now + timedelta(days=7)).strftime("%Y-%m-%d"),
                "priority": "high",
            },
        })

    # 5d. If overdue tasks, propose task creation for catch-up (though
    # in practice the trustee should just act on the existing tasks)
    if overdue_tasks:
        proposed.append({
            "card_type": "task_preview",
            "reason": "overdue_tasks",
            "title": "Review and close overdue tasks",
            "data": {
                "task_type": "trustee_duty",
                "title": "Quarterly catch-up: review overdue tasks",
                "description": f"{len(overdue_tasks)} task(s) are past due and need action.",
                "due_date": (now + timedelta(days=14)).strftime("%Y-%m-%d"),
                "priority": "high" if len(overdue_tasks) > 3 else "medium",
            },
        })

    # Cap at 5
    review["proposed_actions"] = proposed[:5]
    review["proposed_action_count"] = len(review["proposed_actions"])

    return review
