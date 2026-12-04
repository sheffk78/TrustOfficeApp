"""
Action Execution Ledger — idempotency + verification + replay protection.

Every approved chat action is recorded in action_executions with:
- execution_id (UUID v4)
- idempotency_key (stable hash of scope + action + canonical payload)
- status: pending | completed | failed
- payload_hash (sha256 of canonical JSON payload)
- verification_result (read-back / outcome envelope)
- timestamps

confirm_action() checks the ledger before _execute_approved_action(); a
matching completed row short-circuits to the stored result, preventing
double-approve/double-write. A failed row enables Edit/Retry on the FE.

Idempotency key is stable across:
  (conversation_id, assistant_message_id, action_type, canonical payload hash)
message_index is NEVER used because messages can shift on edit/delete.
"""
import hashlib
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from database import db

logger = logging.getLogger(__name__)


def _get_dupe_key_error_class():
    """Return the DuplicateKeyError class if motor/pymongo is available."""
    try:
        from pymongo.errors import DuplicateKeyError
        return DuplicateKeyError
    except Exception:  # pragma: no cover - defensive import path
        return None


DUPLICATE_KEY_ERROR = _get_dupe_key_error_class()


def _is_transient_error(e: Exception) -> bool:
    """REV3 P0.4: network timeouts / pool churn are retryable; logic errors are not."""
    msg = str(e).lower()
    markers = (
        "timeout", "timed out", "connection refused", "connection reset",
        "server selection", "not primary", "shutdown", "pool", "stream ended",
    )
    return any(m in msg for m in markers)


def canonical_json(value: Any) -> str:
    """Deterministic JSON for hashing: sorted keys, no whitespace."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def compute_payload_hash(action_type: str, payload: dict) -> str:
    """SHA-256 of the canonical (action_type, payload) tuple."""
    canonical = canonical_json({"action_type": action_type, "payload": payload})
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_idempotency_key(
    conversation_id: str,
    assistant_message_id: Optional[str],
    action_type: str,
    payload: dict,
) -> str:
    """
    Stable idempotency key.

    Inputs:
      - conversation_id  (required)
      - assistant_message_id (stable message id if available; fallback to empty)
      - action_type        (card type / endpoint type)
      - payload            (the canonical action data dict)

    Never uses message_index.
    """
    payload_hash = compute_payload_hash(action_type, payload)
    parts = [str(conversation_id), str(assistant_message_id or ""), str(action_type), payload_hash]
    joined = "|".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


async def get_ledger_record(idempotency_key: str) -> Optional[dict]:
    """Read a ledger row by idempotency key."""
    return await db.action_executions.find_one({"idempotency_key": idempotency_key})


async def record_execution_pending(
    conversation_id: str,
    assistant_message_id: Optional[str],
    action_type: str,
    payload: dict,
    trust_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> str:
    """
    Insert a pending ledger row before attempting execution.
    Returns the idempotency_key. If a pending row already exists, returns its key
    without overwriting (prevents concurrent duplicate attempts racing).
    """
    payload_hash = compute_payload_hash(action_type, payload)
    idempotency_key = compute_idempotency_key(
        conversation_id, assistant_message_id, action_type, payload
    )
    now = datetime.now(timezone.utc)
    # REV3 P0.4 (review x3): a transient Mongo blip must not convert into a
    # user-visible failed approval mid-flight — 2 retries with backoff, then
    # the original raise+alarm path.
    attempts = 0
    while True:
        attempts += 1
        try:
            await db.action_executions.insert_one({
                "execution_id": uuid.uuid4().hex,
                "idempotency_key": idempotency_key,
                "conversation_id": conversation_id,
                "assistant_message_id": assistant_message_id,
                "trust_id": trust_id,
                "user_id": user_id,
                "action_type": action_type,
                "payload_hash": payload_hash,
                "status": "pending",
                "verification_result": None,
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
            })
            break
        except Exception as e:
            # Duplicate key race: another process already inserted pending row.
            # This is the documented race tolerance; any other error is an alarm.
            if DUPLICATE_KEY_ERROR is not None and isinstance(e, DUPLICATE_KEY_ERROR):
                logger.info(
                    "Ledger pending insert duplicate race for %s — reusing existing row",
                    idempotency_key,
                )
                break
            if attempts < 3 and _is_transient_error(e):
                wait_s = 0.2 * attempts
                logger.warning(
                    "Ledger pending insert transient failure (attempt %d/3) for %s: %s — retrying in %.1fs",
                    attempts, idempotency_key, e, wait_s,
                )
                import asyncio as _asyncio
                await _asyncio.sleep(wait_s)
                continue
            else:
                logger.exception(
                    "Ledger pending insert FAILED for %s (conversation=%s action_type=%s): %s",
                    idempotency_key,
                    conversation_id,
                    action_type,
                    e,
                )
                try:
                    from error_alerting import report_error
                    asyncio = __import__("asyncio")
                    if asyncio.iscoroutine(report_error):
                        await report_error(
                            source="server",
                            error_type="ledger_pending_insert_failure",
                            error_message=str(e),
                            user_id=None,
                            extra_context={
                                "idempotency_key": idempotency_key,
                                "conversation_id": conversation_id,
                                "action_type": action_type,
                            },
                            alert=True,
                            severity="critical",
                        )
                    else:
                        asyncio.create_task(
                            report_error(
                                source="server",
                                error_type="ledger_pending_insert_failure",
                                error_message=str(e),
                                user_id=None,
                                extra_context={
                                    "idempotency_key": idempotency_key,
                                    "conversation_id": conversation_id,
                                    "action_type": action_type,
                                },
                                alert=True,
                                severity="critical",
                            )
                        )
                except Exception:
                    logger.exception("Ledger pending insert error alerting also failed")
                raise
    return idempotency_key


async def record_execution_outcome(
    idempotency_key: str,
    success: bool,
    verification_result: Optional[dict],
) -> None:
    """
    Upsert ledger row with final outcome. ``verification_result`` is the
    execution envelope after read-back verification.
    """
    now = datetime.now(timezone.utc)
    status = "completed" if success else "failed"
    await db.action_executions.update_one(
        {"idempotency_key": idempotency_key},
        {"$set": {
            "status": status,
            "verification_result": verification_result,
            "updated_at": now.isoformat(),
        }}
    )


async def find_execution_for_claim(
    conversation_id: str,
    action_type: str,
    payload: dict,
) -> Optional[dict]:
    """
    Look up a completed ledger row matching this exact action payload.
    Used by the capability guard to validate plain-text completion claims.
    """
    payload_hash = compute_payload_hash(action_type, payload)
    return await db.action_executions.find_one({
        "conversation_id": conversation_id,
        "action_type": action_type,
        "payload_hash": payload_hash,
        "status": "completed",
    })


async def get_recent_executions(trust_id: str, user_id: str, limit: int = 20) -> list:
    """
    Return the most recent action_executions rows for a trust
    belonging to the given user.
    Ordered by updated_at descending (newest first).
    """
    cursor = db.action_executions.find(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0},
    ).sort("updated_at", -1).limit(limit)
    return await cursor.to_list(length=limit)


def build_dry_run_envelope(
    action_name: str,
    action_type: str,
    payload: dict,
    would_succeed: bool,
    expected_record_id: Optional[str],
    validation_errors: list,
    side_effects: list,
    diff: list,
    irreversible: bool,
    extra: Optional[dict] = None,
) -> dict:
    """
    Standard dry-run result envelope. Extra keys are allowed for
    action-specific preview data but must not shadow the contract keys.
    """
    envelope = {
        "would_succeed": bool(would_succeed),
        "expected_record_id": expected_record_id,
        "validation_errors": list(validation_errors),
        "side_effects": list(side_effects),
        "diff": list(diff),
        "irreversible": bool(irreversible),
        "action_name": action_name,
        "action_type": action_type,
    }
    if extra:
        for k, v in extra.items():
            envelope.setdefault(k, v)
    return envelope
