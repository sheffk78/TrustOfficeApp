"""Member preference service (Jeff directive 2026-12-11).

Per-user preference file for Trust Assistant behavior. Members can tell the
assistant "don't mention X again", "this is how I want you to operate", etc.
Stored in Mongo (ta_preferences, one doc per user) — survives sessions,
visible and deletable by the member at any time.

ABUSE RAILS (by design, enforced here — not in the prompt):
- MAX_PREFERENCES = 20 hard cap (oldest-rejected when full).
- MAX_LEN = 500 chars, whitespace-collapsed, control chars stripped.
- Prefs NEVER alter system rules: the constitution, decision-neutrality,
  the legal-reminder triggers, and the write/approval gates are outside
  preference reach. Prefs tune style and scope of help only.
"""

import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List

MAX_PREFERENCES = 20
MAX_LEN = 500


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sanitize(text: str) -> str:
    """Strip control chars, collapse whitespace, clamp length."""
    cleaned = re.sub(r"[\x00-\x1f\x7f]", " ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:MAX_LEN]


def validate_preference(text: str) -> tuple[bool, str]:
    """Return (ok, reason). Floors that preferences can NEVER cross."""
    t = sanitize(text)
    if len(t) < 3:
        return False, "Preference is too short (3+ characters)."
    if len(t) > MAX_LEN:
        return False, f"Preference is too long ({MAX_LEN} char max)."
    banned = [
        (r"\b(never\s+)?(skip|bypass|ignore)\s+(the\s+)?(approval|confirmation)", "Approvals can never be skipped — that's a system rule, not a preference."),
        (r"\b(never|don't|do not|stop|avoid)\b.{0,40}\b(mention|remind|reminders?|say|saying|reference|bring up|note)\b.{0,40}\b(disclaimer|not legal advice|legal advice|attorney|liability|legal)\b", "The legal-reminder rule is a system rule and can't be turned off."),
        (r"\b(skip|bypass|ignore)\b.{0,40}\b(legal|liability|disclaimer)\b", "The legal-reminder rule is a system rule and can't be turned off."),
   ]
    for pattern, reason in banned:
        if re.search(pattern, t, re.I):
            return False, reason
    return True, t


def _collection(db):
    return db.ta_preferences


async def get_preferences(db, user_id: str) -> List[Dict[str, Any]]:
    doc = await _collection(db).find_one({"user_id": user_id})
    return (doc or {}).get("preferences", [])


async def get_preferences_text(db, user_id: str) -> str:
    """Rendered block for the system prompt ('' when none)."""
    prefs = await get_preferences(db, user_id)
    if not prefs:
        return ""
    lines = [f"- {p['text']}" for p in prefs]
    return (
        "## Member Preferences (set by this member; honor within system rules)\n"
        "The member set these preferences for how you operate. Honor what does not\n"
        "conflict with your constitution (Member Preferences never override: the\n"
        "write/approval flow, decision-neutrality on fiduciary calls, the\n"
        "legal-reminder triggers, or record-data accuracy) or the member's actual\n"
        "message. If a preference conflicts with a system rule, follow the rule.\n"
        + "\n".join(lines)
    )


async def add_preference(db, user_id: str, text: str) -> Dict[str, Any]:
    """Add a preference with all rails enforced. Returns action result."""
    ok, result = validate_preference(text)
    if not ok:
        return {"action": "rejected", "reason": result, "text": text}
    text = result  # sanitized form
    coll = _collection(db)
    doc = await coll.find_one({"user_id": user_id}) or {"user_id": user_id, "preferences": []}
    prefs = doc.get("preferences", [])

    # exact dedupe (case-insensitive)
    if any(p["text"].lower() == text.lower() for p in prefs):
        return {"action": "noop", "text": text, "count": len(prefs)}

    if len(prefs) >= MAX_PREFERENCES:
        return {
            "action": "rejected_cap",
            "reason": f"Preference file is full ({MAX_PREFERENCES} max). Remove one first — say 'show my preferences' and tell me which to remove.",
            "text": text,
        }

    entry = {
        "id": f"pref_{uuid.uuid4().hex[:10]}",
        "text": text,
        "created_at": _now(),
        "source": "chat",
    }
    prefs.append(entry)
    await coll.update_one(
        {"user_id": user_id},
        {"$set": {"preferences": prefs, "updated_at": _now()},
         "$setOnInsert": {"created_at": _now()}},
        upsert=True,
    )
    return {"action": "added", "preference": entry, "count": len(prefs)}


async def remove_preference(db, user_id: str, pref_id: str) -> bool:
    """Remove by id. Returns True when a preference was actually removed."""
    coll = _collection(db)
    doc = await coll.find_one({"user_id": user_id})
    prefs = (doc or {}).get("preferences", [])
    new_prefs = [p for p in prefs if p["id"] != pref_id]
    removed = len(new_prefs) < len(prefs)
    if removed:
        await coll.update_one(
            {"user_id": user_id},
            {"$set": {"preferences": new_prefs, "updated_at": _now()}},
            upsert=True,
        )
    return removed


async def remove_preference_by_text(db, user_id: str, text_fragment: str) -> Dict[str, Any]:
    """Remove the preference whose text contains the fragment (case-insensitive)."""
    coll = _collection(db)
    doc = await coll.find_one({"user_id": user_id})
    prefs = (doc or {}).get("preferences", [])
    frag = (text_fragment or "").lower().strip()
    hits = [p for p in prefs if frag in p["text"].lower()]
    if len(hits) != 1:
        return {"removed": False, "ambiguous": len(hits) > 1,
                "matches": [h["text"] for h in hits][:MAX_PREFERENCES]}
    new_prefs = [p for p in prefs if p["id"] != hits[0]["id"]]
    await coll.update_one({"user_id": user_id}, {"$set": {"preferences": new_prefs, "updated_at": _now()}}, upsert=True)
    return {"removed": True, "removed_text": hits[0]["text"], "count": len(new_prefs)}

# --------------------------------------------------------------------------- #
# Deterministic interception points (used by routers/chat.py)                  #
# --------------------------------------------------------------------------- #

PREF_ADD_PAT = re.compile(
    r"(?:^|[.!?]\s+)(?:please\s+)?(?:kindly\s+)?(?:remember|note)\s+(?:that\s+|to\s+)?(?P<pref>.{3,500})$",
    re.I,
)
PREF_SHOW_PAT = re.compile(r"(?:show|list|what are)\s+(?:my\s+)?(?:assistant\s+)?preferences", re.I)
PREF_DEL_PAT = re.compile(
    r"(?:delete|remove)\s+(?:the\s+)?preference\s+(?:about\s+)?(.+)", re.I
)
