"""Member preference-file API (Jeff 2026-12-11).

Per-user operating preferences for Trust Assistant. Hard rails:
- 20-item cap, 500-char sanitized text (services/user_preferences.py)
- Banned patterns (approval-bypass, reminder-suppression) rejected server-side
- Member can list/delete everything they created — full transparency
"""
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field

from database import db
from dependencies import get_current_user
from services.user_preferences import (
    add_preference, get_preferences, remove_preference, MAX_PREFERENCES,
)

logger = logging.getLogger(__name__)

# P3 hardening (council 2026-12-11): naive per-user POST rate limit.
# Single-process backend — in-memory is correct here; revisit when horizontally scaled.
from time import monotonic

_RATE_WINDOW_S = 60.0
_RATE_MAX_POSTS = 10
_post_times: Dict[str, List[float]] = {}


def _rate_ok(user_id: str) -> bool:
    now = monotonic()
    window = [t for t in _post_times.get(user_id, []) if now - t < _RATE_WINDOW_S]
    if len(window) >= _RATE_MAX_POSTS:
        _post_times[user_id] = window
        return False
    window.append(now)
    _post_times[user_id] = window
    return True

router = APIRouter(prefix="/assistant-preferences", tags=["assistant_preferences"])


class PreferenceCreate(BaseModel):
    text: str = Field(..., min_length=3, max_length=500, description="Preference in the member's own words")


class PreferenceDelete(BaseModel):
    pref_id: str = Field(..., min_length=3)


class PreferenceListResponse(BaseModel):
    preferences: List[Dict[str, Any]]
    count: int
    max: int = MAX_PREFERENCES


class PreferenceActionResponse(BaseModel):
    ok: bool
    action: str
    reason: Optional[str] = None
    count: Optional[int] = None


@router.get("", response_model=PreferenceListResponse)
async def list_preferences(user: dict = Depends(get_current_user)):
    prefs = await get_preferences(db, user["user_id"])
    return PreferenceListResponse(preferences=prefs, count=len(prefs))


@router.post("", response_model=PreferenceActionResponse)
async def create_preference(body: PreferenceCreate, user: dict = Depends(get_current_user)):
    if not _rate_ok(user["user_id"]):
        raise HTTPException(status_code=429, detail="Too many preference updates — try again in a minute.")
    res = await add_preference(db, user["user_id"], body.text)
    if res["action"] == "added":
        return PreferenceActionResponse(ok=True, action="added", count=res["count"])
    status = 409 if res["action"] in ("rejected_cap", "noop") else 422
    if status == 409:
        return PreferenceActionResponse(ok=False, action=res["action"], reason=res.get("reason"))
    raise HTTPException(status_code=status, detail=res.get("reason", "Preference rejected."))


@router.delete("/{pref_id}", response_model=PreferenceActionResponse)
async def delete_preference(pref_id: str, user: dict = Depends(get_current_user)):
    removed = await remove_preference(db, user["user_id"], pref_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Preference not found.")
    prefs = await get_preferences(db, user["user_id"])
    return PreferenceActionResponse(ok=True, action="removed", count=len(prefs))
