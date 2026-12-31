"""Needs-Attention router.

GET  /api/attention?trust_id=...
POST /api/attention/dismiss  {check_id, trust_id}
"""
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends, Query
from pydantic import BaseModel, Field

from dependencies import require_write_access
from database import db
from attention import scan_needs_attention
from routers.auth import validate_email_format

router = APIRouter(prefix="/attention", tags=["attention"])


async def _get_active_trust(
    user_id: str,
    trust_id: Optional[str] = None,
    *,
    raise_on_explicit_missing: bool = False,
    write_path: bool = False,
):
    """Mirror of routers.chat._get_active_trust for trust-scoped endpoints.

    ``write_path=True`` is for callers that store something against the resolved
    trust (e.g. POST /attention/dismiss upserts a dismissal record). There the
    newest-created fallback is a misfile rather than a convenience, so it is
    restricted to the unambiguous single-trust case and raises 400 otherwise.
    """
    trust = None
    explicit = bool(trust_id)
    if explicit:
        trust = await db.trusts.find_one(
            {"trust_id": trust_id, "user_id": user_id},
            {"_id": 0, "trust_id": 1, "name": 1},
        )
        if not trust and raise_on_explicit_missing:
            raise HTTPException(status_code=403, detail="Trust not found in your account.")
    if not trust:
        # Fallback kept for parity with chat (_get_active_trust): attention
        # items are advisory badges, not money or documents, so answering is
        # better than failing. This default is deliberate — GET /attention and
        # the change-brief / digest reads resolve the newest trust on purpose.
        # Callers that WRITE pass write_path=True and must name their trust.
        if write_path:
            owned = await db.trusts.find(
                {"user_id": user_id}, {"_id": 0, "trust_id": 1}
            ).to_list(2)
            if len(owned) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="trust_id is required: this account has more than one trust.",
                )
        trust = await db.trusts.find_one(
            {"user_id": user_id},
            {"_id": 0, "trust_id": 1, "name": 1},
            sort=[("created_at", -1)],
        )
    if not trust:
        return None, "No trust found"
    return trust.get("trust_id"), trust.get("name", "Trust")


class DismissAttentionRequest(BaseModel):
    check_id: str = Field(..., max_length=120)
    trust_id: Optional[str] = Field(None, max_length=64)


@router.get("")
async def get_attention(
    trust_id: Optional[str] = Query(None),
    user: dict = Depends(require_write_access),
):
    user_id = user["user_id"]
    resolved_trust_id, _trust_name = await _get_active_trust(
        user_id, trust_id, raise_on_explicit_missing=True
    )
    if not resolved_trust_id:
        raise HTTPException(status_code=404, detail="No trust found.")

    findings = await scan_needs_attention(resolved_trust_id, user_id)
    return {"findings": findings, "checked_at": datetime.now(timezone.utc).isoformat()}


@router.post("/dismiss")
async def dismiss_attention(
    request: DismissAttentionRequest,
    user: dict = Depends(require_write_access),
):
    user_id = user["user_id"]
    resolved_trust_id, _trust_name = await _get_active_trust(
        user_id, request.trust_id, raise_on_explicit_missing=True, write_path=True
    )
    if not resolved_trust_id:
        raise HTTPException(status_code=404, detail="No trust found.")

    dismissed_until = datetime.now(timezone.utc) + timedelta(days=30)
    await db.attention_dismissals.update_one(
        {
            "user_id": user_id,
            "trust_id": resolved_trust_id,
            "check_id": request.check_id,
        },
        {
            "$set": {
                "user_id": user_id,
                "trust_id": resolved_trust_id,
                "check_id": request.check_id,
                "dismissed_until": dismissed_until.isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        },
        upsert=True,
    )
    return {
        "check_id": request.check_id,
        "trust_id": resolved_trust_id,
        "dismissed_until": dismissed_until.isoformat(),
    }


@router.get("/trusts/{trust_id}/change-brief")
async def get_change_brief(
    trust_id: str,
    user: dict = Depends(require_write_access),
):
    """Return a change brief for a trust."""
    resolved_trust_id, _trust_name = await _get_active_trust(
        user["user_id"], trust_id, raise_on_explicit_missing=True
    )
    if not resolved_trust_id:
        raise HTTPException(status_code=404, detail="No trust found.")
    from change_brief import build_change_brief
    answer, citation, unknown = await build_change_brief(resolved_trust_id, user["user_id"])
    return {
        "trust_id": resolved_trust_id,
        "content": answer,
        "citation_note": citation,
        "unknown_note": unknown,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


@router.get("/trusts/{trust_id}/weekly-digest")
async def get_weekly_digest(
    trust_id: str,
    user: dict = Depends(require_write_access),
):
    """Return a weekly digest for a trust."""
    resolved_trust_id, _trust_name = await _get_active_trust(
        user["user_id"], trust_id, raise_on_explicit_missing=True
    )
    if not resolved_trust_id:
        raise HTTPException(status_code=404, detail="No trust found.")
    from weekly_digest import build_weekly_digest
    answer, citation, unknown, suggested_actions = await build_weekly_digest(resolved_trust_id, user["user_id"])
    return {
        "trust_id": resolved_trust_id,
        "content": answer,
        "citation_note": citation,
        "unknown_note": unknown,
        "suggested_actions": suggested_actions or [],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


class EmailDigestRequest(BaseModel):
    confirmed: bool = False
    email_address: Optional[str] = None


@router.post("/trusts/{trust_id}/weekly-digest/email")
async def send_weekly_digest_email(
    trust_id: str,
    request: EmailDigestRequest,
    user: dict = Depends(require_write_access),
):
    """Email weekly digest stub — requires explicit confirmation and records to ledger."""
    from weekly_digest import build_email_digest_payload
    from action_execution_ledger import record_execution_pending, record_execution_outcome, compute_idempotency_key

    user_id = user["user_id"]
    resolved_trust_id, _trust_name = await _get_active_trust(
        user_id, trust_id, raise_on_explicit_missing=True
    )
    if not resolved_trust_id:
        raise HTTPException(status_code=404, detail="No trust found.")

    payload = await build_email_digest_payload(resolved_trust_id, user_id)

    action_type = "weekly_digest_email"
    idempotency_key = compute_idempotency_key(
        conversation_id=f"digest_email_{resolved_trust_id}",
        assistant_message_id=None,
        action_type=action_type,
        payload={"trust_id": resolved_trust_id, "email_address": request.email_address},
    )

    if not request.confirmed:
        return {
            "status": "awaiting_confirmation",
            "message": "Please confirm to send the weekly digest email.",
            "payload_preview": payload,
            "idempotency_key": idempotency_key,
            "requires_confirmation": True,
        }

    # ── Gap A: validate email_address before recording ──
    if request.email_address is not None:
        if not validate_email_format(request.email_address):
            raise HTTPException(status_code=422, detail="Invalid email address format.")
        allowed_emails = [user.get("email", "")]
        if request.email_address.lower().strip() not in [e.lower().strip() for e in allowed_emails]:
            raise HTTPException(
                status_code=403,
                detail="Email address not authorized. Only your registered account email is permitted.",
            )

    execution_id = await record_execution_pending(
        conversation_id=f"digest_email_{resolved_trust_id}",
        assistant_message_id=None,
        action_type=action_type,
        payload={"trust_id": resolved_trust_id, "email_address": request.email_address},
        trust_id=resolved_trust_id,
        user_id=user_id,
    )
    # Compute idempotency key for outcome recording
    idempotency_key = compute_idempotency_key(
        conversation_id=f"digest_email_{resolved_trust_id}",
        assistant_message_id=None,
        action_type=action_type,
        payload={"trust_id": resolved_trust_id, "email_address": request.email_address},
    )
    await record_execution_outcome(
        idempotency_key=idempotency_key,
        success=True,
        verification_result={
            "stub": True,
            "message": "Email delivery is out of scope for this wave. Digest generated but not sent.",
            "trust_id": resolved_trust_id,
            "email_address": request.email_address,
        },
    )
    return {
        "status": "completed",
        "message": "Weekly digest email recorded to ledger. (Email sending is out of scope — stub only.)",
        "ledger_recorded": True,
        "execution_id": execution_id,
    }
