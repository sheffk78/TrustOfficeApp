"""Deadline Inbox (G4) — single prioritized list of upcoming deadlines.

Aggregates deadlines, tax-calendar items, governance tasks, and attention items
with dates.  Ranked by urgency (overdue > due within 7 days > due within 30).
"""
from datetime import date as DateType, datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from database import db


def _today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _parse_date(value) -> Optional[DateType]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except (ValueError, TypeError):
        try:
            return __import__("datetime").date.fromisoformat(str(value)[:10])
        except (ValueError, TypeError):
            return None


def _days_remaining(due_date) -> Optional[int]:
    due = _parse_date(due_date)
    if due is None:
        return None
    return (due - datetime.now(timezone.utc).date()).days


def _urgency_sort_key(item: dict) -> tuple:
    """Sort key: overdue first, then by days remaining, then priority."""
    dr = item.get("days_remaining")
    if dr is None:
        dr = 9999
    # Overdue items (negative) sort before near-term (0-7) before later
    is_overdue = dr < 0
    priority_score = {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(
        (item.get("priority") or "").lower(), 4
    )
    return (0 if is_overdue else 1, dr, priority_score)


async def _deadlines(user_id: str, trust_id: Optional[str], days: int = 60) -> List[dict]:
    today = datetime.now(timezone.utc).date()
    end = (today + timedelta(days=days)).isoformat()
    filt: Dict[str, Any] = {
        "user_id": user_id,
        "status": {"$nin": ["completed", "waived"]},
        "due_date": {"$gte": today.isoformat(), "$lte": end},
    }
    if trust_id:
        filt["trust_id"] = trust_id
    docs = await db.deadlines.find(filt, {"_id": 0}).sort("due_date", 1).to_list(200)
    return [
        {
            "type": "deadline",
            "title": d.get("title", "Unnamed"),
            "due_date": d.get("due_date"),
            "days_remaining": _days_remaining(d.get("due_date")),
            "priority": d.get("priority", "medium"),
            "trust_id": d.get("trust_id"),
            "category": d.get("category", ""),
            "source": "deadline",
        }
        for d in docs
    ]


async def _governance_tasks(user_id: str, trust_id: Optional[str], days: int = 60) -> List[dict]:
    today = datetime.now(timezone.utc).date()
    end = (today + timedelta(days=days)).isoformat()
    filt: Dict[str, Any] = {
        "user_id": user_id,
        "completed_at": None,
        "due_date": {"$gte": today.isoformat(), "$lte": end},
    }
    if trust_id:
        filt["trust_id"] = trust_id
    docs = await db.governance_tasks.find(filt, {"_id": 0}).sort("due_date", 1).to_list(200)
    return [
        {
            "type": "task",
            "title": d.get("task_type", "Task"),
            "due_date": d.get("due_date"),
            "days_remaining": _days_remaining(d.get("due_date")),
            "priority": d.get("priority", "medium"),
            "trust_id": d.get("trust_id"),
            "category": d.get("category", ""),
            "source": "governance_task",
        }
        for d in docs
    ]


async def _overdue_items(user_id: str, trust_id: Optional[str]) -> List[dict]:
    today = datetime.now(timezone.utc).date().isoformat()
    filt_deadline: Dict[str, Any] = {
        "user_id": user_id,
        "status": {"$nin": ["completed", "waived"]},
        "due_date": {"$lt": today},
    }
    filt_task: Dict[str, Any] = {
        "user_id": user_id,
        "completed_at": None,
        "due_date": {"$lt": today},
    }
    if trust_id:
        filt_deadline["trust_id"] = trust_id
        filt_task["trust_id"] = trust_id

    ddocs = await db.deadlines.find(filt_deadline, {"_id": 0}).sort("due_date", 1).to_list(100)
    tdocs = await db.governance_tasks.find(filt_task, {"_id": 0}).sort("due_date", 1).to_list(100)

    out = []
    for d in ddocs:
        out.append({
            "type": "deadline",
            "title": d.get("title", "Unnamed"),
            "due_date": d.get("due_date"),
            "days_remaining": _days_remaining(d.get("due_date")),
            "priority": d.get("priority", "medium"),
            "trust_id": d.get("trust_id"),
            "category": d.get("category", ""),
            "source": "deadline",
        })
    for d in tdocs:
        out.append({
            "type": "task",
            "title": d.get("task_type", "Task"),
            "due_date": d.get("due_date"),
            "days_remaining": _days_remaining(d.get("due_date")),
            "priority": d.get("priority", "medium"),
            "trust_id": d.get("trust_id"),
            "category": d.get("category", ""),
            "source": "governance_task",
        })
    return out


def _format_item(item: dict) -> str:
    dr = item.get("days_remaining")
    if dr is None:
        urgency = "date unknown"
    elif dr < 0:
        urgency = f"**{abs(dr)} days overdue**"
    elif dr == 0:
        urgency = "**due today**"
    elif dr <= 7:
        urgency = f"**{dr} days remaining**"
    else:
        urgency = f"{dr} days remaining"
    prio = item.get("priority", "medium")
    cat = item.get("category", "")
    cat_str = f" [{cat}]" if cat else ""
    return f"• **{item['title']}**{cat_str} — {urgency} (priority: {prio})"


async def build_deadline_inbox(
    user_id: str,
    trust_id: Optional[str] = None,
    days: int = 60,
) -> tuple[str, str, Optional[str]]:
    """Build a prioritized deadline inbox.

    Returns (answer_text, citation_note, unknown_note).
    """
    upcoming = await _deadlines(user_id, trust_id, days)
    tasks = await _governance_tasks(user_id, trust_id, days)
    overdue = await _overdue_items(user_id, trust_id)

    all_items = overdue + upcoming + tasks
    all_items.sort(key=_urgency_sort_key)

    lines = ["## Deadline Inbox"]
    if trust_id:
        lines.append("Upcoming deadlines and tasks for this trust.")
    else:
        lines.append("Upcoming deadlines and tasks across all trusts.")

    if not all_items:
        lines.append("\nNo deadlines or tasks on file in the next {} days.".format(days))
        lines.append("\n—\n*This list reflects only what is recorded in TrustOffice.*")
        return "\n".join(lines), "No deadlines or tasks found.", None

    if overdue:
        lines.append(f"\n**Overdue ({len(overdue)}):**")
        for item in overdue:
            lines.append(_format_item(item))

    near = [i for i in all_items if i.get("days_remaining") is not None and 0 <= i["days_remaining"] <= 7]
    later = [i for i in all_items if i.get("days_remaining") is None or i["days_remaining"] > 7]

    if near:
        lines.append(f"\n**Due within 7 days ({len(near)}):**")
        for item in near:
            lines.append(_format_item(item))

    if later:
        lines.append(f"\n**Due later ({len(later)}):**")
        for item in later[:20]:
            lines.append(_format_item(item))

    lines.append("\n—\n*This list reflects only what is recorded in TrustOffice. Missing items may need to be added manually.*")

    answer = "\n".join(lines)
    citation = (
        f"Deadline inbox drawn from deadlines ({len(upcoming)}), governance_tasks ({len(tasks)}), "
        f"overdue items ({len(overdue)})."
    )
    return answer, citation, None
