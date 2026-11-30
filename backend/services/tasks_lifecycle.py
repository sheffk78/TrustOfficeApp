"""Governance task lifecycle helpers — single source of truth for completion.

2026-11-30 TrustOffice Health-Score Phase 1 (lifecycle correctness).

Rule: a governance prompt/task is COMPLETE if either:
  - completed_at is not null, OR
  - status == "completed"

A literal string status of "None" (the str(None) corruption) is treated as
complete only when completed_at is set; otherwise it stays active (so we can
fix it rather than silently hiding a broken row).
"""
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


# Reason codes used in shadow replay, N/A feedback, and mismatch logging.
REASON_COMPLETED_AT = "completed_at_set"
REASON_STATUS_COMPLETED = "status_completed"
REASON_CORRUPTED_NONE = "corrupted_status_none"
REASON_ACTIVE = "active"


def _coerce_status(value: Any) -> Optional[str]:
    """Return status as a clean string or None when missing/null."""
    if value is None:
        return None
    if isinstance(value, str):
        v = value.strip()
        if v == "":
            return None
        return v
    # Non-string status values are unexpected; normalize to string.
    return str(value).strip()


def is_task_complete(task: Dict[str, Any]) -> bool:
    """Return True when a task should be treated as completed."""
    if not isinstance(task, dict):
        return False

    completed_at = task.get("completed_at")
    if completed_at is not None and str(completed_at).strip().lower() not in ("", "none"):
        return True

    status = _coerce_status(task.get("status"))
    if status == "completed":
        return True

    return False


def is_task_active(task: Dict[str, Any]) -> bool:
    """Return True when a task should surface as an active prompt."""
    return not is_task_complete(task)


def task_completion_reason(task: Dict[str, Any]) -> str:
    """Return a stable reason code explaining why a task is complete/suppressed."""
    if not isinstance(task, dict):
        return REASON_ACTIVE

    completed_at = task.get("completed_at")
    has_completed_at = completed_at is not None and str(completed_at).strip().lower() not in ("", "none")
    status = _coerce_status(task.get("status"))

    if has_completed_at and status == "None":
        return REASON_CORRUPTED_NONE
    if has_completed_at:
        return REASON_COMPLETED_AT
    if status == "completed":
        return REASON_STATUS_COMPLETED
    return REASON_ACTIVE


def active_governance_query() -> Dict[str, Any]:
    """Mongo query that selects tasks that are NOT complete.

    Completion = completed_at != null OR status == "completed".
    Tasks with the literal corrupted status "None" but no completed_at remain
    active so they stay visible and can be repaired.
    """
    return {
        "$nor": [
            {"completed_at": {"$ne": None}},
            {"status": "completed"},
        ]
    }


def filter_active_tasks(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Filter a list of governance task dicts to only active prompts."""
    return [t for t in tasks if is_task_active(t)]


def validate_status_write(value: Any) -> Optional[str]:
    """Validate a value before writing it to a task's `status` field.

    Rejects the str(None) corruption outright. Returns the cleaned string or
    None. Raises ValueError for the literal "None" string.
    """
    status = _coerce_status(value)
    if status == "None":
        raise ValueError(
            "Refusing to write literal string 'None' to governance task status. "
            "Use 'completed', 'pending', 'upcoming', 'overdue', or omit the field."
        )
    return status


async def log_false_suppression(task: Dict[str, Any], source: str, extra: Optional[Dict[str, Any]] = None) -> None:
    """Log when a completed task is filtered out of an active-prompt surface.

    Writes both a structured log line and a lightweight audit row in
    governance_lifecycle_mismatches so we can measure how often completed
    prompts are suppressed across surfaces.
    """
    if not isinstance(task, dict):
        return

    reason = task_completion_reason(task)
    if reason == REASON_ACTIVE:
        return

    trust_id = task.get("trust_id")
    task_id = task.get("task_id")
    task_type = task.get("task_type")
    completed_at = task.get("completed_at")
    status = _coerce_status(task.get("status"))

    logger.info(
        "governance_task_suppressed: source=%s reason=%s task_id=%s trust_id=%s task_type=%s "
        "completed_at=%s status=%s",
        source, reason, task_id, trust_id, task_type, completed_at, status
    )

    # Audit row with TTL-friendly created_at for future trend queries.
    from database import db
    try:
        await db.governance_lifecycle_mismatches.insert_one({
            "task_id": task_id,
            "trust_id": trust_id,
            "user_id": task.get("user_id"),
            "task_type": task_type,
            "reason": reason,
            "source": source,
            "completed_at": completed_at,
            "status": status,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
    except Exception as e:
        logger.warning("Failed to write governance_lifecycle_mismatches audit row: %s", e)


async def log_completion_mismatch(task: Dict[str, Any], source: str) -> None:
    """Log when the two completion signals disagree (status vs completed_at).

    This is the "mismatch counter" instrumentation: a task whose status says
    completed but completed_at is null, or whose completed_at is set but status
    is not completed/None, is a lifecycle inconsistency worth tracking.
    """
    if not isinstance(task, dict):
        return

    completed_at = task.get("completed_at")
    has_completed_at = completed_at is not None and str(completed_at).strip().lower() not in ("", "none")
    status = _coerce_status(task.get("status"))

    mismatch = False
    if status == "completed" and not has_completed_at:
        mismatch = True
    elif has_completed_at and status not in (None, "completed", "None"):
        mismatch = True

    if not mismatch:
        return

    task_id = task.get("task_id")
    trust_id = task.get("trust_id")
    logger.info(
        "governance_task_completion_mismatch: source=%s task_id=%s trust_id=%s "
        "task_type=%s status=%s completed_at=%s",
        source, task_id, trust_id, task.get("task_type"), status, completed_at
    )

    from database import db
    try:
        await db.governance_lifecycle_mismatches.insert_one({
            "task_id": task_id,
            "trust_id": trust_id,
            "user_id": task.get("user_id"),
            "task_type": task.get("task_type"),
            "reason": "completion_mismatch",
            "source": source,
            "completed_at": completed_at,
            "status": status,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
    except Exception as e:
        logger.warning("Failed to write completion mismatch audit row: %s", e)
