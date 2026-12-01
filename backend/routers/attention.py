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

router = APIRouter(prefix="/attention", tags=["attention"])


async def _get_active_trust(user_id: str, trust_id: Optional[str] = None, *, raise_on_explicit_missing: bool = False):
    """Mirror of routers.chat._get_active_trust for trust-scoped endpoints."""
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
        user_id, request.trust_id, raise_on_explicit_missing=True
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
