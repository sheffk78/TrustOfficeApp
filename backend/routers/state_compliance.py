# State Compliance router — seed data + per-trust compliance tracking
from fastapi import APIRouter, HTTPException, Depends
from datetime import datetime, timezone, timedelta
from typing import List, Optional
import uuid

from database import db
from dependencies import get_current_user, require_write_access

router = APIRouter(tags=["state_compliance"])

# ==================== SEED DATA: State Compliance Rules ====================
STATE_COMPLIANCE_SEED = [
    {"state_code": "AK", "state_name": "Alaska", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
    {"state_code": "AL", "state_name": "Alabama", "utc_adopted": "full", "utc_adoption_year": 2006, "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
    {"state_code": "AR", "state_name": "Arkansas", "utc_adopted": "full", "utc_adoption_year": 2005, "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "AZ", "state_name": "Arizona", "utc_adopted": "full", "utc_adoption_date": "2008-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": False},
    {"state_code": "CA", "state_name": "California", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "CO", "state_name": "Colorado", "utc_adopted": "full", "utc_adoption_date": "2019-05-02", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
    {"state_code": "CT", "state_name": "Connecticut", "utc_adopted": "full", "utc_adoption_date": "2020-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "DE", "state_name": "Delaware", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "FL", "state_name": "Florida", "utc_adopted": "full", "utc_adoption_year": 2006, "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "GA", "state_name": "Georgia", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
    {"state_code": "HI", "state_name": "Hawaii", "utc_adopted": "full", "utc_adoption_date": "2022-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "IA", "state_name": "Iowa", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
    {"state_code": "ID", "state_name": "Idaho", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 30, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "IL", "state_name": "Illinois", "utc_adopted": "full", "utc_adoption_date": "2020-01-01", "notice_required": True, "notice_timing_days": 30, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "IN", "state_name": "Indiana", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
    {"state_code": "KS", "state_name": "Kansas", "utc_adopted": "full", "utc_adoption_date": "2002-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "KY", "state_name": "Kentucky", "utc_adopted": "full", "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "LA", "state_name": "Louisiana", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 30, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "MA", "state_name": "Massachusetts", "utc_adopted": "full", "utc_adoption_date": "2012-01-01", "notice_required": True, "notice_timing_days": 30, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "MD", "state_name": "Maryland", "utc_adopted": "full", "utc_adoption_date": "2014-01-01", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "ME", "state_name": "Maine", "utc_adopted": "full", "utc_adoption_date": "2007-01-01", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "MI", "state_name": "Michigan", "utc_adopted": "full", "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "MN", "state_name": "Minnesota", "utc_adopted": "full", "utc_adoption_date": "2019-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "MO", "state_name": "Missouri", "utc_adopted": "full", "utc_adoption_year": 2004, "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": False},
    {"state_code": "MS", "state_name": "Mississippi", "utc_adopted": "full", "utc_adoption_year": 2014, "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": False},
    {"state_code": "MT", "state_name": "Montana", "utc_adopted": "full", "utc_adoption_date": "2013-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "NC", "state_name": "North Carolina", "utc_adopted": "full", "utc_adoption_year": 2005, "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "ND", "state_name": "North Dakota", "utc_adopted": "partial", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": False},
    {"state_code": "NE", "state_name": "Nebraska", "utc_adopted": "full", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "NH", "state_name": "New Hampshire", "utc_adopted": "full", "utc_adoption_date": "2007-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "NJ", "state_name": "New Jersey", "utc_adopted": "full", "utc_adoption_date": "2016-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "NM", "state_name": "New Mexico", "utc_adopted": "full", "utc_adoption_date": "2007-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "NV", "state_name": "Nevada", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "NY", "state_name": "New York", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "OH", "state_name": "Ohio", "utc_adopted": "full", "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "OK", "state_name": "Oklahoma", "utc_adopted": "full", "utc_adoption_date": "2025-11-01", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "OR", "state_name": "Oregon", "utc_adopted": "full", "utc_adoption_date": "2007-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "PA", "state_name": "Pennsylvania", "utc_adopted": "full", "utc_adoption_date": "2005-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "RI", "state_name": "Rhode Island", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "SC", "state_name": "South Carolina", "utc_adopted": "full", "utc_adoption_year": 2005, "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "SD", "state_name": "South Dakota", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "TN", "state_name": "Tennessee", "utc_adopted": "full", "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "TX", "state_name": "Texas", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "UT", "state_name": "Utah", "utc_adopted": "full", "utc_adoption_year": 2004, "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "VA", "state_name": "Virginia", "utc_adopted": "full", "utc_adoption_date": "2007-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "VT", "state_name": "Vermont", "utc_adopted": "full", "utc_adoption_date": "2007-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "WA", "state_name": "Washington", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
    {"state_code": "WI", "state_name": "Wisconsin", "utc_adopted": "full", "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "WV", "state_name": "West Virginia", "utc_adopted": "full", "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    {"state_code": "WY", "state_name": "Wyoming", "utc_adopted": "full", "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
]

# ─── State action clause seed ────────────────────────────────────────────────
# Per-state, per-action clause rows consumed by minutes generation
# (services/state_compliance_clauses.py). Rows WITHOUT reviewed_by are
# placeholders: minutes render a neutral confirmation line, never freeform law.
# reviewed_by is set ONLY after a qualified attorney reviews the language.
# Priority states (Don Foster: CA/TX/DE + 10 most common trust jurisdictions) x
# four launch actions (9/25): loan_authorization, distribution_to_beneficiaries,
# acceptance_of_property, trustee_compensation.
STATE_ACTION_CLAUSE_SEED = []


def _build_action_clause_seed() -> list:
    """Generate placeholder rows for the priority states + launch actions.

    Deliberately minimal: a row exists so the engine can distinguish 'state
    known, clause pending attorney review' from 'state unknown'. No legal
    language is asserted until an attorney reviews it (reviewed_by set).
    """
    from services.state_compliance_clauses import PRIORITY_STATES, SUPPORTED_ACTIONS
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = []
    for sc in PRIORITY_STATES:
        for action in sorted(SUPPORTED_ACTIONS):
            rows.append({
                "_id": f"{sc}:{action}",
                "state_code": sc,
                "action": action,
                "clause_text": None,
                "source_citation": None,
                "reviewed_by": None,
                "reviewed_at": None,
                "status": "pending_review",
                "notes": f"Placeholder for {sc} {action} — awaiting attorney-reviewed language.",
                "created_at": now,
            })
    return rows


@router.post("/state-compliance/seed")
async def seed_state_compliance(user: dict = Depends(get_current_user), upsert_missing: bool = False):
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    if upsert_missing:
        # Idempotent upsert: insert only profiles whose _id (state_code) is absent
        inserted = 0
        for s in STATE_COMPLIANCE_SEED:
            doc = {"_id": s["state_code"], **s}
            result = await db.state_compliance_profiles.update_one(
                {"_id": s["state_code"]},
                {"$setOnInsert": doc},
                upsert=True,
            )
            if result.upserted_id is not None:
                inserted += 1
        return {"message": "Upserted missing states", "inserted": inserted}
    existing = await db.state_compliance_profiles.count_documents({})
    if existing > 0:
        return {"message": "Already seeded", "count": existing}
    docs = [{"_id": s["state_code"], **s} for s in STATE_COMPLIANCE_SEED]
    await db.state_compliance_profiles.insert_many(docs)
    return {"message": "Seeded", "count": len(docs)}


@router.post("/state-compliance/seed-clauses")
async def seed_state_action_clauses(user: dict = Depends(get_current_user), upsert_missing: bool = False):
    """Seed placeholder clause rows (state x action). Idempotent.

    Rows carry NO legal language and reviewed_by=None until an attorney review
    sets them. Minutes generation treats missing/unreviewed rows identically:
    neutral confirmation line only.
    """
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    rows = _build_action_clause_seed()
    if upsert_missing:
        inserted = 0
        for row in rows:
            result = await db.state_action_clauses.update_one(
                {"_id": row["_id"]},
                {"$setOnInsert": row},
                upsert=True,
            )
            if result.upserted_id is not None:
                inserted += 1
        return {"message": "Upserted missing clause rows", "inserted": inserted}
    existing = await db.state_action_clauses.count_documents({})
    if existing > 0:
        return {"message": "Already seeded", "count": existing}
    await db.state_action_clauses.insert_many(rows)
    return {"message": "Seeded", "count": len(rows)}


@router.patch("/state-compliance/clauses/{state_code}/{action}")
async def review_state_action_clause(
    state_code: str,
    action: str,
    clause_text: str | None = None,
    source_citation: str | None = None,
    reviewed_by: str | None = None,
    user: dict = Depends(get_current_user),
):
    """Record attorney-reviewed clause language for a state/action pair.

    Only rows with reviewed_by set are rendered by minutes generation; the
    reviewed language becomes the state-specific confirmation in minutes PDFs.
    """
    if not user.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin access required")
    if not clause_text or not reviewed_by:
        raise HTTPException(status_code=422, detail="clause_text and reviewed_by are required")
    _id = f"{state_code.upper()}:{action}"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    result = await db.state_action_clauses.update_one(
        {"_id": _id},
        {"$set": {
            "clause_text": clause_text,
            "source_citation": source_citation,
            "reviewed_by": reviewed_by,
            "reviewed_at": now,
            "status": "reviewed",
        }},
        upsert=True,
    )
    return {"message": "Clause recorded", "matched": result.matched_count, "id": _id}


@router.get("/state-compliance/profiles")
async def list_state_profiles(user: dict = Depends(get_current_user)):
    docs = await db.state_compliance_profiles.find({}, {"_id": 0}).to_list(60)
    return {"states": docs, "count": len(docs)}


@router.get("/state-compliance/profiles/{state_code}")
async def get_state_profile(state_code: str, user: dict = Depends(get_current_user)):
    doc = await db.state_compliance_profiles.find_one(
        {"_id": state_code.upper()}, {"_id": 0}
    )
    if not doc:
        raise HTTPException(status_code=404, detail="State not found")
    return doc


@router.get("/trusts/{trust_id}/state-compliance")
async def get_trust_state_compliance(trust_id: str, user: dict = Depends(get_current_user)):
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    state_code = trust.get("state_code")
    if not state_code:
        return {
            "trust_id": trust_id,
            "state_code": None,
            "message": "No state set for this trust. Update trust profile in Settings.",
            "profile": None,
            "compliance": None,
        }

    profile = await db.state_compliance_profiles.find_one(
        {"_id": state_code.upper()}, {"_id": 0}
    )
    compliance = await db.trust_state_compliance.find_one(
        {"trust_id": trust_id, "state_code": state_code.upper()}, {"_id": 0}
    )

    if not compliance:
        now = datetime.now(timezone.utc).isoformat()
        _new = {
            "compliance_id": f"sc_{uuid.uuid4().hex[:10]}",
            "trust_id": trust_id,
            "state_code": state_code.upper(),
            "notice_last_sent": None,
            "notice_next_due": None,
            "accounting_last_sent": None,
            "accounting_next_due": None,
            "compliance_items": {},
            "compliance_score": 100,
            "alert_active": False,
            "alert_reason": None,
            "documents_log": [],
            "created_at": now,
            "updated_at": now,
        }
        # Upsert, not insert: two concurrent GETs (or a GET racing the document
        # logger) both used to see no record and both insert, producing two rows
        # for one trust+state. Every deadline read then depended on which row
        # MongoDB returned first, and a generated document could be visible in
        # one row's documents_log and invisible in the other. $setOnInsert makes
        # the second writer a no-op. Backed by a unique index on
        # (trust_id, state_code) created at startup.
        await db.trust_state_compliance.update_one(
            {"trust_id": trust_id, "state_code": state_code.upper()},
            {"$setOnInsert": _new},
            upsert=True,
        )
        compliance = await db.trust_state_compliance.find_one(
            {"trust_id": trust_id, "state_code": state_code.upper()}, {"_id": 0}
        )

    return {
        "trust_id": trust_id,
        "state_code": state_code.upper(),
        "state_name": profile.get("state_name") if profile else None,
        "profile": profile,
        "compliance": compliance,
    }


@router.patch("/trusts/{trust_id}/state-compliance")
async def update_trust_state_compliance(
    trust_id: str, update: dict, user: dict = Depends(require_write_access)
):
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    update_data = {k: v for k, v in update.items() if v is not None}
    # Explicit deadline resets: {field: "null"} clears a stored value
    # (plain JSON null is indistinguishable from "field absent" upstream, so
    # this sentinel exists so callers can restore/clear a deadline).
    for key in ("notice_last_sent", "notice_next_due", "accounting_last_sent", "accounting_next_due"):
        if update.get(key) == "null":
            update_data[key] = None
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()

    state_code = trust.get("state_code", "").upper()

    # Compute next_due dates when last_sent is set
    if "notice_last_sent" in update_data and update_data["notice_last_sent"]:
        profile = await db.state_compliance_profiles.find_one(
            {"_id": state_code}, {"_id": 0}
        )
        timing_days = profile.get("notice_timing_days", 365) if profile else 365
        sent_date = datetime.fromisoformat(update_data["notice_last_sent"].replace("Z", "+00:00"))
        update_data["notice_next_due"] = (sent_date + timedelta(days=timing_days)).date().isoformat()

    if "accounting_last_sent" in update_data and update_data["accounting_last_sent"]:
        profile = await db.state_compliance_profiles.find_one(
            {"_id": state_code}, {"_id": 0}
        )
        freq = (profile.get("accounting_frequency", "annual") if profile else "annual")
        freq_days = {"annual": 365, "quarterly": 90, "monthly": 30}.get(freq, 365)
        sent_date = datetime.fromisoformat(update_data["accounting_last_sent"].replace("Z", "+00:00"))
        update_data["accounting_next_due"] = (sent_date + timedelta(days=freq_days)).date().isoformat()

    # Recompute compliance_score
    score = 100
    now = datetime.now(timezone.utc)

    # Deduct 15 per overdue deadline
    for field in ("notice_next_due", "accounting_next_due"):
        due_val = update_data.get(field)
        if due_val and not due_val.startswith("null"):
            try:
                due_date = datetime.fromisoformat(due_val).replace(tzinfo=timezone.utc)
                if due_date < now:
                    score -= 15
            except (ValueError, TypeError):
                pass

    # Deduct per-state requirement points for unsatisfied requirements
    compliance_doc = await db.trust_state_compliance.find_one(
        {"trust_id": trust_id, "state_code": state_code}, {"_id": 0}
    )
    profile = await db.state_compliance_profiles.find_one(
        {"_id": state_code}, {"_id": 0}
    )
    if profile and compliance_doc:
        reqs = compliance_doc.get("requirements", [])
        for req in reqs:
            if not req.get("satisfied"):
                score -= req.get("points", 0)

    score = max(0, score)
    update_data["compliance_score"] = score

    await db.trust_state_compliance.update_one(
        {"trust_id": trust_id, "state_code": state_code},
        {"$set": update_data},
        upsert=True,
    )

    updated = await db.trust_state_compliance.find_one({
        "trust_id": trust_id, "state_code": state_code
    }, {"_id": 0})
    return updated


async def log_compliance_document(
    trust_id: str,
    user_id: str,
    doc_id: str,
    kind: str,
    method: str = "",
    notes: str = "",
) -> Optional[dict]:
    """Append a generated notice/accounting document to the trust's delivery log.

    Called automatically by the generation endpoints (minutes notice +
    beneficiary-report accounting) so every generated document starts tracking
    through Generated -> Sent -> Delivered. No-op when the trust has no state
    or no compliance record (unseeded state / legacy trusts).
    """
    if kind not in ("notice", "accounting"):
        return None
    state_code = None
    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user_id}, {"_id": 0, "state_code": 1}
    )
    if trust:
        state_code = (trust.get("state_code") or "").upper() or None
    if not state_code:
        return None

    now = datetime.now(timezone.utc).isoformat()
    entry = {
        "doc_id": doc_id,
        "kind": kind,
        "generated_at": now,
        "method": method,
        "sent_at": None,
        "delivered_at": None,
        "tracking_ref": "",
        "notes": notes,
        "updated_at": now,
    }
    # An UNSEEDED state stays a no-op: with no profile TrustOffice tracks no
    # compliance obligations for that jurisdiction, and inventing a record for it
    # would be the same error in the opposite direction.
    profile = await db.state_compliance_profiles.find_one({"_id": state_code}, {"_id": 0})
    if not profile:
        return None
    # A trust that has never opened the compliance page has no record yet. This
    # used to return None and silently drop the log entry — unnoticed, because the
    # generation path created the record as a side effect of writing a
    # notice_last_sent that claimed a notice had been sent. With that false write
    # gone, the log has to be able to stand alone.
    #
    # One upsert, not find-then-insert: the find/insert pair let two concurrent
    # calls both see no record and both insert, so one document landed in a row
    # nothing read. $setOnInsert creates the row with the entry already in
    # documents_log and $push appends it in the same atomic write, so a racing
    # caller appends rather than creating a second row. The unique index on
    # (trust_id, state_code) is what makes this a guarantee rather than a hope.
    await db.trust_state_compliance.update_one(
        {"trust_id": trust_id, "state_code": state_code},
        {
            "$setOnInsert": {
                "trust_id": trust_id,
                "state_code": state_code,
                "state_name": profile.get("state_name"),
                "notice_last_sent": None,
                "notice_next_due": None,
                "accounting_last_sent": None,
                "accounting_next_due": None,
                "compliance_items": {},
                "compliance_score": 100,
                "alert_active": False,
                "alert_reason": None,
                # documents_log is created by $push below. Naming it here as well
                # is a conflict in one update ("would create a conflict at
                # 'documents_log'"), and $push creates the array when absent.
                "created_at": now,
            },
            "$set": {"updated_at": now},
            "$push": {"documents_log": entry},
        },
        upsert=True,
    )
    return entry
    await db.trust_state_compliance.update_one(
        {"trust_id": trust_id, "state_code": state_code},
        {
            "$push": {"documents_log": entry},
            "$set": {"updated_at": now},
        },
    )
    return entry


@router.patch("/trusts/{trust_id}/state-compliance/documents-log")
async def update_documents_log(
    trust_id: str,
    update: dict,
    user: dict = Depends(require_write_access),
):
    """Append or update a document entry in the compliance documents log.

    Expects {doc_id, kind, ...} fields. Validates ownership and
    returns the updated documents_log list.
    """
    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0}
    )
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    state_code = trust.get("state_code", "").upper()
    if not state_code:
        raise HTTPException(status_code=400, detail="Trust has no state_code set")

    doc_id = update.get("doc_id")
    if not doc_id:
        raise HTTPException(status_code=400, detail="doc_id is required")

    compliance = await db.trust_state_compliance.find_one(
        {"trust_id": trust_id, "state_code": state_code}, {"_id": 0}
    )
    if not compliance:
        raise HTTPException(status_code=404, detail="Compliance record not found")

    documents_log = compliance.get("documents_log", [])
    now = datetime.now(timezone.utc).isoformat()

    action = update.get("action", "upsert")
    if action == "upsert":
        # Replace or append the document entry
        existing_idx = None
        for i, entry in enumerate(documents_log):
            if entry.get("doc_id") == doc_id:
                existing_idx = i
                break
        entry = {
            "doc_id": doc_id,
            "kind": update.get("kind", ""),
            "generated_at": update.get("generated_at", now),
            "method": update.get("method", ""),
            "sent_at": update.get("sent_at"),
            "delivered_at": update.get("delivered_at"),
            "tracking_ref": update.get("tracking_ref", ""),
            "notes": update.get("notes", ""),
            "updated_at": now,
        }
        if existing_idx is not None:
            documents_log[existing_idx].update(entry)
        else:
            documents_log.append(entry)
    elif action == "mark_sent":
        _sent_kind = None
        for entry in documents_log:
            if entry.get("doc_id") == doc_id:
                entry["sent_at"] = update.get("sent_at", now)
                entry["updated_at"] = now
                _sent_kind = entry.get("kind")
                break
        # The trustee's actual act is what moves the deadline. Generating the
        # document no longer writes notice_last_sent/accounting_last_sent
        # (2026-12-30), so this is now the only place those advance — otherwise
        # the delivery log would show "Sent" while the deadline row above it still
        # read "Not scheduled", which is the mirror of the old lie.
        if _sent_kind in ("notice", "accounting"):
            try:
                _trust = await db.trusts.find_one(
                    {"trust_id": trust_id}, {"_id": 0, "trust_id": 1, "state_code": 1}
                )
                _sent_at_raw = update.get("sent_at", now)
                _sent_dt = None
                if isinstance(_sent_at_raw, str):
                    try:
                        _sent_dt = datetime.fromisoformat(_sent_at_raw.replace("Z", "+00:00"))
                    except ValueError:
                        _sent_dt = None
                elif isinstance(_sent_at_raw, datetime):
                    _sent_dt = _sent_at_raw
                if _trust:
                    from routers.minutes import record_compliance_act as _record_act
                    await _record_act(_trust, _sent_kind, _sent_dt)
            except Exception:  # noqa: BLE001
                logging.getLogger(__name__).warning(
                    "state-compliance act record failed for trust %s kind %s",
                    trust_id, _sent_kind, exc_info=True,
                )
    elif action == "mark_delivered":
        for entry in documents_log:
            if entry.get("doc_id") == doc_id:
                entry["delivered_at"] = update.get("delivered_at", now)
                entry["updated_at"] = now
                break

    await db.trust_state_compliance.update_one(
        {"trust_id": trust_id, "state_code": state_code},
        {"$set": {"documents_log": documents_log, "updated_at": now}},
    )

    updated = await db.trust_state_compliance.find_one(
        {"trust_id": trust_id, "state_code": state_code}, {"_id": 0}
    )
    return {"documents_log": updated.get("documents_log", [])}


@router.get("/trusts/{trust_id}/state-compliance/requirements")
async def get_trust_requirements(trust_id: str, user: dict = Depends(get_current_user)):
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    state_code = trust.get("state_code")
    if not state_code:
        raise HTTPException(status_code=400, detail="Trust has no state_code set")

    profile = await db.state_compliance_profiles.find_one(
        {"_id": state_code.upper()}, {"_id": 0}
    )
    if not profile:
        return {"trust_id": trust_id, "state_code": state_code.upper(), "requirements": [], "coverage": "uncovered"}

    requirements = []

    if profile.get("utc_adopted") == "no":
        requirements.append({
            "category": "utc_gap",
            "title": f"{profile['state_name']} has not adopted the Uniform Trust Code",
            "description": "Legacy common-law rules apply. Trustee removal may require court action. Review trust instrument for specific language.",
            "action": "Review trust instrument Article on trustee removal",
            "severity": "medium",
            "points": 10,
        })
    elif profile.get("utc_adopted") == "partial":
        requirements.append({
            "category": "utc_partial",
            "title": f"{profile['state_name']} partially adopted the UTC",
            "description": "Some UTC provisions adopted but not all. Verify which UTC sections apply to your trust.",
            "action": "Verify UTC adoption scope with estate attorney",
            "severity": "low",
            "points": 5,
        })

    if profile.get("notice_required"):
        requirements.append({
            "category": "notice",
            "title": f"{profile['state_name']} requires periodic notice to beneficiaries",
            "description": f"Beneficiaries must receive notice within {profile.get('notice_timing_days', 'N/A')} days of trust events.",
            "action": f"Schedule notice every {profile.get('notice_timing_days', 'N/A')} days",
            "severity": "high",
            "points": 15,
        })

    freq = profile.get("accounting_frequency", "annual")
    requirements.append({
        "category": "accounting",
        "title": f"{profile['state_name']} requires {freq} accounting to beneficiaries",
        "description": f"You must provide a financial accounting {freq}.",
        "action": f"Set {freq} reminder for beneficiary accounting",
        "severity": "high",
        "points": 15,
    })

    if not profile.get("spendthrift_default", True):
        requirements.append({
            "category": "spendthrift",
            "title": f"{profile['state_name']} does NOT have automatic spendthrift protection",
            "description": "Explicit spendthrift clause required in trust instrument for creditor protection.",
            "action": "Verify trust instrument includes spendthrift clause",
            "severity": "medium",
            "points": 10,
        })

    return {"trust_id": trust_id, "state_code": state_code.upper(), "requirements": requirements, "coverage": "covered"}
