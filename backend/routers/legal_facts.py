"""Legal Fact Gate router.

Provides suggestion/confirmation/rejection endpoints for trust-legal-fact values
that arrive from external sources (WingPoint packets, TDI extraction) or manual entry.

Council binding: suggestions NEVER propagate downstream until confirmed by a user.
"""
from fastapi import APIRouter, HTTPException, Depends, Request
from pydantic import BaseModel
from datetime import datetime, timezone, timedelta
from typing import Optional
import uuid
import logging

from database import db
from dependencies import get_current_user, require_write_access
from utils.audit import log_audit_event

logger = logging.getLogger(__name__)
router = APIRouter(tags=["legal_facts"])

# ---- CRITICAL FIELDS for minutes gate ----
CRITICAL_FIELDS = {"formation_date", "ein", "trust_type", "tax_status", "state"}

# ---- Helpers ----

async def _upsert_suggestion(
    trust_id: str,
    user_id: str,
    field_key: str,
    suggested_value: Optional[str],
    source_type: str,
    confidence: float,
    source_metadata: Optional[dict] = None,
) -> dict:
    """Upsert a suggestion row. If an existing suggestion exists, overwrite it."""
    now = datetime.now(timezone.utc).isoformat()
    existing = await db.trust_legal_facts.find_one(
        {"trust_id": trust_id, "field_key": field_key},
        {"_id": 0}
    )
    if existing:
        # Only update if existing is suggested; if confirmed/rejected, preserve it
        if existing["status"] == "suggested":
            await db.trust_legal_facts.update_one(
                {"fact_id": existing["fact_id"]},
                {"$set": {
                    "suggested_value": suggested_value,
                    "source_type": source_type,
                    "confidence": confidence,
                    "source_metadata": source_metadata or {},
                    "updated_at": now,
                }}
            )
            existing.update({
                "suggested_value": suggested_value,
                "source_type": source_type,
                "confidence": confidence,
                "source_metadata": source_metadata or {},
                "updated_at": now,
            })
            return existing
        return existing

    fact_id = f"lfact_{uuid.uuid4().hex[:12]}"
    doc = {
        "fact_id": fact_id,
        "trust_id": trust_id,
        "user_id": user_id,
        "field_key": field_key,
        "suggested_value": suggested_value,
        "confirmed_value": None,
        "source_type": source_type,
        "confidence": confidence,
        "status": "suggested",
        "source_metadata": source_metadata or {},
        "created_at": now,
        "updated_at": now,
        "confirmed_at": None,
        "confirmed_by": None,
        "rejected_at": None,
        "rejected_by": None,
    }
    await db.trust_legal_facts.insert_one(doc)
    return doc


async def _auto_confirm_suggestion(
    trust_id: str,
    user_id: str,
    field_key: str,
    suggested_value: Optional[str],
    source_type: str,
    confidence: float,
    source_metadata: Optional[dict] = None,
) -> dict:
    """Auto-confirm a suggestion if threshold and recency criteria are met."""
    now = datetime.now(timezone.utc)
    # Criteria: confidence >= 0.95, packet < 90 days old, never confirmed before for this field
    if confidence < 0.95:
        return await _upsert_suggestion(trust_id, user_id, field_key, suggested_value, source_type, confidence, source_metadata)

    packet_ts = None
    if source_metadata and source_metadata.get("packet_timestamp"):
        try:
            packet_ts = datetime.fromisoformat(str(source_metadata["packet_timestamp"]).replace("Z", "+00:00"))
        except (ValueError, TypeError):
            packet_ts = None

    if packet_ts is None or (now - packet_ts) > timedelta(days=90):
        return await _upsert_suggestion(trust_id, user_id, field_key, suggested_value, source_type, confidence, source_metadata)

    # Check if this field was ever confirmed
    existing_confirmed = await db.trust_legal_facts.find_one(
        {"trust_id": trust_id, "field_key": field_key, "status": "confirmed"},
        {"_id": 0}
    )
    if existing_confirmed:
        return await _upsert_suggestion(trust_id, user_id, field_key, suggested_value, source_type, confidence, source_metadata)

    # Auto-confirm
    fact_id = f"lfact_{uuid.uuid4().hex[:12]}"
    now_iso = now.isoformat()
    doc = {
        "fact_id": fact_id,
        "trust_id": trust_id,
        "user_id": user_id,
        "field_key": field_key,
        "suggested_value": suggested_value,
        "confirmed_value": suggested_value,
        "source_type": source_type,
        "confidence": confidence,
        "status": "confirmed",
        "source_metadata": source_metadata or {},
        "created_at": now_iso,
        "updated_at": now_iso,
        "confirmed_at": now_iso,
        "confirmed_by": None,
        "rejected_at": None,
        "rejected_by": None,
    }
    await db.trust_legal_facts.insert_one(doc)
    await _write_audit(trust_id, user_id, "legal_fact_auto_confirmed", {
        "field_key": field_key,
        "value": suggested_value,
        "confidence": confidence,
    })
    return doc


async def _write_audit(trust_id: str, user_id: str, action: str, details: dict):
    """Append to trust_audit_log if it exists, else audit_logs."""
    now = datetime.now(timezone.utc).isoformat()
    audit_doc = {
        "audit_id": f"audit_{uuid.uuid4().hex[:12]}",
        "trust_id": trust_id,
        "user_id": user_id,
        "action": action,
        "details": details,
        "timestamp": now,
    }
    try:
        await db.trust_audit_log.insert_one(audit_doc)
    except Exception:
        try:
            await db.audit_logs.insert_one(audit_doc)
        except Exception:
            pass  # best-effort


# ---- Endpoints ----

@router.get("/trusts/{trust_id}/legal-facts")
async def list_legal_facts(
    trust_id: str,
    user: dict = Depends(get_current_user),
):
    """List all legal facts for a trust with their current status."""
    # Verify trust belongs to user
    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user["user_id"]},
        {"_id": 0, "trust_id": 1}
    )
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    cursor = db.trust_legal_facts.find(
        {"trust_id": trust_id},
        {"_id": 0}
    ).sort([("field_key", 1), ("created_at", -1)])
    facts = await cursor.to_list(length=500)
    return {
        "trust_id": trust_id,
        "facts": facts,
    }


@router.post("/trusts/{trust_id}/legal-facts/{field_key}/confirm")
async def confirm_legal_fact(
    trust_id: str,
    field_key: str,
    req: dict,  # accept raw dict for optional confirmed_value
    user: dict = Depends(require_write_access),
):
    """Confirm a suggested legal fact. Sets confirmed_value and status=confirmed."""
    # Verify trust belongs to user (composite scoping)
    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    # Find the most recent suggestion for this field
    fact = await db.trust_legal_facts.find_one(
        {"trust_id": trust_id, "field_key": field_key},
        {"_id": 0},
        sort=[("created_at", -1)]
    )
    if not fact:
        raise HTTPException(status_code=404, detail="No suggestion found for this field")

    now = datetime.now(timezone.utc).isoformat()
    confirmed_value = req.get("confirmed_value", fact.get("suggested_value"))
    update = {
        "$set": {
            "status": "confirmed",
            "confirmed_value": confirmed_value,
            "confirmed_at": now,
            "confirmed_by": user["user_id"],
            "updated_at": now,
        }
    }
    await db.trust_legal_facts.update_one({"fact_id": fact["fact_id"]}, update)
    fact.update(update["$set"])

    await _write_audit(trust_id, user["user_id"], "legal_fact_confirmed", {
        "field_key": field_key,
        "confirmed_value": confirmed_value,
        "fact_id": fact["fact_id"],
    })
    return fact


@router.post("/trusts/{trust_id}/legal-facts/{field_key}/reject")
async def reject_legal_fact(
    trust_id: str,
    field_key: str,
    user: dict = Depends(require_write_access),
):
    """Reject a suggested legal fact. Sets status=rejected."""
    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    fact = await db.trust_legal_facts.find_one(
        {"trust_id": trust_id, "field_key": field_key},
        {"_id": 0},
        sort=[("created_at", -1)]
    )
    if not fact:
        raise HTTPException(status_code=404, detail="No suggestion found for this field")

    now = datetime.now(timezone.utc).isoformat()
    update = {
        "$set": {
            "status": "rejected",
            "rejected_at": now,
            "rejected_by": user["user_id"],
            "updated_at": now,
        }
    }
    await db.trust_legal_facts.update_one({"fact_id": fact["fact_id"]}, update)
    fact.update(update["$set"])

    await _write_audit(trust_id, user["user_id"], "legal_fact_rejected", {
        "field_key": field_key,
        "fact_id": fact["fact_id"],
    })
    return fact


# ---- Public helper for ingestion paths ----

async def ingest_legal_fact_suggestion(
    trust_id: str,
    user_id: str,
    field_key: str,
    suggested_value: Optional[str],
    source_type: str,
    confidence: float,
    source_metadata: Optional[dict] = None,
):
    """Called by external.py and trust_doc_analyzer.py to record suggestions."""
    return await _upsert_suggestion(trust_id, user_id, field_key, suggested_value, source_type, confidence, source_metadata)


async def auto_confirm_legal_fact(
    trust_id: str,
    user_id: str,
    field_key: str,
    suggested_value: Optional[str],
    source_type: str,
    confidence: float,
    source_metadata: Optional[dict] = None,
):
    """Called by WingPoint packet ingest with auto-confirm threshold logic."""
    return await _auto_confirm_suggestion(trust_id, user_id, field_key, suggested_value, source_type, confidence, source_metadata)


async def check_critical_legal_facts(trust_id: str):
    critical = {"formation_date", "ein", "trust_type", "tax_status", "state"}
    cursor = db.trust_legal_facts.find(
        {"trust_id": trust_id, "field_key": {"$in": list(critical)}, "status": "suggested"},
        {"_id": 0, "field_key": 1}
    )
    rows = await cursor.to_list(length=50)
    return sorted({r["field_key"] for r in rows})

