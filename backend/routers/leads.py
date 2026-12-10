"""
Leads Router — Lead Management for Marketing Entry Points
Captures leads from Trustee 101 enrollment, checklist downloads, and any other
marketing form. Tracks them through: new → engaged → warm → converted → lost.
"""
import csv
import io
import re
import os
import uuid
import json
import hmac
import hashlib
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from fastapi import APIRouter, HTTPException, Depends, Query, Request
from fastapi.responses import StreamingResponse, PlainTextResponse
from pydantic import BaseModel, EmailStr

from database import db
from routers.admin import require_admin
from routers.auth import get_current_user
from discord_service import notify_new_lead, notify_lead_stage_change
from email_service import email_service
from routers.notifications import create_notification
from routers.analytics import record_lead_capture
import httpx

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/leads", tags=["leads"])


# ==================== LEADS-SCOPE AUTH ====================

async def require_leads_or_admin(user: dict = Depends(get_current_user)) -> dict:
    """
    Dependency for the leads CRM area: full admins OR leads-scoped users
    (is_leads_user). Grants access ONLY to lead endpoints — customer,
    revenue, and system-admin endpoints keep require_admin.
    """
    user_doc = await db.users.find_one(
        {"user_id": user["user_id"]},
        {"_id": 0, "is_admin": 1, "is_leads_user": 1, "email": 1}
    )

    if not user_doc:
        raise HTTPException(status_code=403, detail="User not found")

    is_admin = user_doc.get("is_admin", False)
    is_leads = user_doc.get("is_leads_user", False)

    # Bootstrap admin by email
    if user_doc.get("email", "").lower() == "contact@trustoffice.app":
        is_admin = True

    if not is_admin and not is_leads:
        raise HTTPException(status_code=403, detail="Leads access required")

    return user

# ==================== LEAD STAGES ====================

LEAD_STAGES = [
    "new",         # Just entered their email on a marketing forms
    "engaged",     # Watched 1+ lessons / interacted with content
    "warm",        # Been around a while but hasn't engaged yet
    "registered",  # Email matched a created account (lead -> user linkage)
    "converted",   # Subscribed to TrustOffice
    "lost",        # Went cold or unsubscribed
    "do_not_call", # Opted out of calls (AI-call opt-out) — never re-call
]

STAGE_LABELS = {
    "new": "New",
    "engaged": "Engaged",
    "warm": "Warm",
    "registered": "Registered",
    "converted": "Converted",
    "lost": "Lost",
    "do_not_call": "Do Not Call",
}

# Valid lead sources — any marketing form that captures emails
LEAD_SOURCES = [
    "trustee-101-landing-page",
    "trustee-90-day-checklist",
    "commingling-checklist",
    "blog-subscribe",
    "blog-article-pdf",
    "webinar-signup",
    "booked-call",
    "liability-protection-kit",
    "homepage-trustee-101",
    "commingling-explained",
    "distribution-guide",
    "new-trustee-guide",
    "trust-software-guide",
    "admin-checklist",
    "document-distributions",
    "fiduciary-duty-guide",
    "minutes-template",
    "private-trustee-guide",
    "resources-subscribe",
    "pricing-lead",
    "features-lead",
    "how-it-works-lead",
    "about-lead",
    "faq-lead",
    "for-professionals",
    "advisors",
    "get-started",
    "governance-offer",
    "trust-formalities-guide",
    "trust-governance-system",
    "manual",
    "direct",
    "facebook-lead-ad",
]

# ==================== SCHEMAS ====================


class LeadCapture(BaseModel):
    """
    Schema for capturing a lead from any marketing form.
    This is the primary entry point — called when someone enters their email.
    """
    name: str
    email: EmailStr
    phone: Optional[str] = None
    source: str = "trustee-101-landing-page"
    utm_source: Optional[str] = None
    utm_campaign: Optional[str] = None
    utm_medium: Optional[str] = None
    referrer: Optional[str] = None  # document.referrer from the browser


class MarketingActivityIn(BaseModel):
    """
    Schema for logging a marketing-site interaction against the matching lead
    (video watch, PDF download, lesson open). Public endpoint keyed by email.
    """
    email: EmailStr
    action_type: str
    detail: Optional[str] = None


def _normalize_phone(value: Optional[str]) -> Optional[str]:
    """Keep optional lead phone values safe and usable for callbacks."""
    if not value:
        return None
    phone = value.strip()
    if not phone or len(phone) > 32 or not re.fullmatch(r"[0-9+().\-\s]+", phone):
        return None
    return phone


class LeadUpdate(BaseModel):
    """Schema for updating a lead's stage or notes."""
    stage: Optional[str] = None
    notes: Optional[str] = None
    next_action: Optional[str] = None
    call_outcome: Optional[str] = None  # 'show' | 'no_show' | None (pending)


class LeadNote(BaseModel):
    """Schema for adding a note to a lead."""
    content: str
    action_type: str = "manual"  # manual, email, call, system


class BulkStageUpdate(BaseModel):
    """Schema for bulk stage change."""
    lead_ids: List[str]
    stage: str


class BulkNoteAdd(BaseModel):
    """Schema for bulk note addition."""
    lead_ids: List[str]
    content: str
    action_type: str = "manual"


# ==================== DATE HELPERS ====================


def _parse_iso_date(value) -> Optional[datetime]:
    """
    Safely parse a date value that could be a datetime, ISO string, or None.
    The existing codebase stores dates as ISO strings (.isoformat()) in MongoDB.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            if value.endswith('Z'):
                value = value[:-1] + '+00:00'
            return datetime.fromisoformat(value)
        except (ValueError, TypeError):
            return None
    return None


def _days_since(value) -> Optional[int]:
    """Calculate days since a date value (datetime, ISO string, or None)."""
    dt = _parse_iso_date(value)
    if dt is None:
        return None
    return (datetime.now(timezone.utc) - dt).days


# ==================== HELPERS ====================


SOURCE_QUALITY = {
    "booked-call": 10,
    "webinar-signup": 8,
    "facebook-lead-ad": 7,
    "liability-protection-kit": 6,
    "trustee-101-landing-page": 5,
    "homepage-trustee-101": 5,
    "governance-offer": 5,
    "trustee-90-day-checklist": 4,
    "commingling-checklist": 4,
    "commingling-explained": 4,
    "distribution-guide": 4,
    "new-trustee-guide": 4,
    "trust-software-guide": 4,
    "admin-checklist": 4,
    "document-distributions": 4,
    "fiduciary-duty-guide": 4,
    "minutes-template": 4,
    "private-trustee-guide": 4,
    "trust-formalities-guide": 4,
    "trust-governance-system": 4,
    "for-professionals": 4,
    "advisors": 4,
    "get-started": 3,
    "resources-subscribe": 3,
    "pricing-lead": 3,
    "features-lead": 3,
    "how-it-works-lead": 3,
    "about-lead": 2,
    "faq-lead": 2,
    "blog-subscribe": 2,
    "blog-article-pdf": 2,
    "direct": 1,
    "manual": 0,
}


def _login_frequency_score(days_since_login: Optional[int]) -> int:
    """Score login frequency (30 points max)."""
    if days_since_login is None:
        return 0
    if days_since_login <= 1:
        return 30
    if days_since_login <= 3:
        return 20
    if days_since_login <= 7:
        return 10
    if days_since_login <= 14:
        return 5
    return 0


def _recency_score(days_since: Optional[int]) -> int:
    """Score capture recency (20 points max — fresh leads score higher)."""
    if days_since is None:
        return 0
    if days_since <= 7:
        return 20
    if days_since <= 30:
        return 15
    if days_since <= 60:
        return 10
    return 5


def calculate_lead_score(lead: dict) -> int:
    """
    Calculate a lead score (0-100) based on:
    - Course progress (40%)
    - Login frequency (30%)
    - Days since capture (20%)
    - Source quality (10%)
    """
    score = 0

    # Course progress (40 points max)
    lessons_watched = lead.get("lessons_watched", 0)
    total_lessons = 9
    score += int((lessons_watched / total_lessons) * 40)

    # Login frequency (30 points max)
    score += _login_frequency_score(_days_since(lead.get("last_login")))

    # Days since capture (20 points max)
    score += _recency_score(_days_since(lead.get("created_at")))

    # Booked a call (15 points — strong intent signal)
    if lead.get("booked_call"):
        score += 15

    # Source quality (10 points max)
    score += SOURCE_QUALITY.get(lead.get("source", ""), 1)

    return min(score, 100)


def get_score_breakdown(lead: dict) -> dict:
    """
    Return a detailed breakdown of how the lead score is calculated.
    """
    lessons_watched = lead.get("lessons_watched", 0)
    total_lessons = 9
    course_score = int((lessons_watched / total_lessons) * 40)

    login_score = _login_frequency_score(_days_since(lead.get("last_login")))
    recency_score = _recency_score(_days_since(lead.get("created_at")))
    booked_call_score = 15 if lead.get("booked_call") else 0

    source = lead.get("source", "")
    source_score = SOURCE_QUALITY.get(source, 1)

    return {
        "course_progress": {"score": course_score, "max": 40, "detail": f"{lessons_watched}/{total_lessons} lessons"},
        "login_frequency": {"score": login_score, "max": 30, "detail": f"Last login: {_days_since(lead.get('last_login'))} days ago" if lead.get('last_login') else "Never logged in"},
        "recency": {"score": recency_score, "max": 20, "detail": f"Captured {_days_since(lead.get('created_at'))} days ago" if lead.get('created_at') else "Unknown"},
        "booked_call": {"score": booked_call_score, "max": 15, "detail": "Booked a discovery call" if lead.get("booked_call") else "No call booked"},
        "source_quality": {"score": source_score, "max": 10, "detail": f"Source: {source}"},
    }


def determine_lead_stage(lead: dict) -> str:
    """
    Auto-determine the correct stage for a lead based on their data.
    Respects manual_stage_override flag.
    """
    if lead.get("manual_stage_override"):
        return lead.get("stage", "new")

    status = lead.get("subscription_status")
    lessons_watched = lead.get("lessons_watched", 0)
    days_since = _days_since(lead.get("created_at")) or 0

    # Converted: subscribed to TrustOffice
    if status == "active":
        return "converted"

    # Lost: went cold (30+ days with no engagement)
    if days_since > 30 and lessons_watched == 0:
        return "lost"

    # Engaged: watched 1+ lessons
    if lessons_watched > 0:
        return "engaged"

    # Warm: been around a while but hasn't engaged
    if days_since > 7:
        return "warm"

    # Default: new
    return "new"


def get_next_action(lead: dict) -> str:
    """Auto-calculate the recommended next action for a lead.

    A booked discovery call always takes priority — the Next Action column
    shows the scheduled date/time so the user can see who is booked and when
    at a glance. Falls through to stage-based guidance only when no call is booked.
    """
    if lead.get("booked_call") and lead.get("booked_call_at"):
        try:
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td
            booking_dt = _dt.fromisoformat(lead["booked_call_at"].replace("Z", "+00:00"))
            mt_time = booking_dt.astimezone(_tz(_td(hours=-6)))
            mt_str = mt_time.strftime("%b %d, %I:%M %p MT").replace(" 0", " ")
            return f"Booked: {mt_str}"
        except Exception:
            return "Prepare for upcoming discovery call"

    stage = lead.get("stage", "new")
    lessons_watched = lead.get("lessons_watched", 0)
    days_since = _days_since(lead.get("created_at")) or 0

    if stage == "new" and days_since > 3 and lessons_watched == 0:
        return "Trigger re-engagement email — hasn't started course"
    elif stage == "engaged" and lessons_watched >= 3:
        return "Send subscription pitch — high engagement"
    elif stage == "warm":
        return "Send value email with subscription CTA"
    elif stage == "converted":
        return "No action needed — successfully converted"
    elif stage == "lost":
        return "Consider win-back offer or sunset"
    else:
        return "Monitor — no action needed"


def _resource_word(source: Optional[str]) -> Optional[str]:
    """Map a lead capture source to a short noun describing the resource interacted with."""
    if not source:
        return None
    s = source.lower()
    if "101" in s or "trustee-101" in s:
        return "101"
    if "webinar" in s:
        return "webinar"
    if any(k in s for k in ("pdf", "kit", "guide", "template", "checklist")):
        return "PDF"
    if any(k in s for k in ("blog", "article", "subscribe")):
        return "blog"
    if "booked-call" in s or s == "call":
        return "call"
    if "facebook" in s or "fb" in s:
        return "facebook"
    return None


def _enrich_lead(lead: dict) -> dict:
    """Recalculate stage, score, next_action, and stage_label on a lead dict."""
    lead["stage"] = determine_lead_stage(lead)
    lead["score"] = calculate_lead_score(lead)
    lead["next_action"] = get_next_action(lead)
    lead["stage_label"] = STAGE_LABELS.get(lead["stage"], lead["stage"])
    lead["resource_word"] = _resource_word(lead.get("origin_source") or lead.get("source"))
    return lead


# ==================== PUBLIC ENDPOINT ====================

# This endpoint is intentionally NOT behind admin auth.
# It's called from marketing forms (Trustee 101, checklists, etc.)
# to capture leads before they become customers.


@router.post("/capture", include_in_schema=False)
async def capture_lead(lead: LeadCapture):
    """
    Capture a lead from any marketing form.
    Public endpoint — no auth required. Called when someone enters their email
    on the Trustee 101 landing page, checklist downloads, blog subscribe, etc.

    Idempotent: if a lead already exists for this email, it updates the
    existing record rather than creating a duplicate.
    """
    email = lead.email.strip().lower()
    name = lead.name.strip()
    source = lead.source or "trustee-101-landing-page"
    phone = _normalize_phone(lead.phone)

    # Check if lead already exists by email
    existing = await db.leads.find_one({"email": email})
    if existing:
        logger.info(f"Lead already exists for {email} — updating source")
        # Preserve the lead's immutable origin: don't overwrite `source` after the
        # first touch. Backfill origin_source for legacy leads that predate the field.
        origin = existing.get("origin_source") or existing.get("source") or source
        await db.leads.update_one(
            {"email": email},
            {"$set": {
                "name": name,
                **( {"source": source} if not existing.get("source") else {} ),
                "origin_source": origin,
                **( {"phone": phone} if phone else {} ),
                "utm_source": lead.utm_source,
                "utm_campaign": lead.utm_campaign,
                "utm_medium": lead.utm_medium,
                "referrer": lead.referrer,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }}
        )
        # Record returning lead capture analytics event
        try:
            await record_lead_capture(
                lead_id=existing["lead_id"],
                source=source,
                utm_source=lead.utm_source,
                utm_campaign=lead.utm_campaign,
                utm_medium=lead.utm_medium,
                referrer=lead.referrer,
                is_returning=True,
            )
        except Exception as e:
            logger.warning(f"Failed to record lead capture analytics for {existing['lead_id']}: {e}")

        return {
            "success": True,
            "lead_id": existing["lead_id"],
            "is_returning": True,
        }

    now = datetime.now(timezone.utc)
    lead_id = f"lead_{uuid.uuid4().hex[:12]}"

    lead_doc = {
        "lead_id": lead_id,
        "email": email,
        "name": name,
        "source": source,
        "origin_source": source,
        "phone": phone,
        "lead_type": "email_capture",
        "utm_source": lead.utm_source,
        "utm_campaign": lead.utm_campaign,
        "utm_medium": lead.utm_medium,
        "referrer": lead.referrer,
        "stage": "new",
        "manual_stage_override": False,
        "nurture_step_sent": 0,  # explicit 0 = nothing sent yet; drip catches missing/null too
        "lessons_watched": 0,
        "subscription_status": None,
        "last_login": None,
        "notes": "",
        "next_action": "Monitor — no action needed",
        "score": 50,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }

    await db.leads.insert_one(lead_doc)
    await _log_activity(lead_id, "created", f"Lead captured via {source}")

    # Send Discord notification (phone leads ping Kenneth — he calls them ASAP;
    # the FB-lead path does the same in _send_facebook_discord_notification)
    await notify_new_lead(
        name=name,
        email=email,
        source=source,
        lead_stage="new",
        phone=phone,
        ping_on_phone=True,
    )

    # Exactly one welcome on capture (item 6 dedupe): MailerCloud step-1 is the
    # canonical welcome; Postmark lead_welcome is a fallback only when MC fails.
    await _welcome_with_dedupe(db, email, name, lead_id)

    logger.info(f"Lead captured: {lead_id} — {email} via {source}")

    # Create in-app notification
    await create_notification(
        type="new_lead",
        title=f"New lead: {name}",
        body=f"Source: {source} · Score: 50",
        lead_id=lead_id,
        lead_email=email,
        lead_name=name,
    )

    # Record lead capture analytics event with UTM attribution
    try:
        await record_lead_capture(
            lead_id=lead_id,
            source=source,
            utm_source=lead.utm_source,
            utm_campaign=lead.utm_campaign,
            utm_medium=lead.utm_medium,
            referrer=lead.referrer,
            is_returning=False,
        )
    except Exception as e:
        logger.warning(f"Failed to record lead capture analytics for {lead_id}: {e}")

    return {
        "success": True,
        "lead_id": lead_id,
        "is_returning": False,
    }


@router.post("/activity", include_in_schema=False)
async def log_marketing_activity(body: MarketingActivityIn):
    """
    Public endpoint — logs a marketing-site interaction (video watch, PDF
    download, lesson open) against a lead matched by email. No-op if no lead
    exists yet (the capture request creates the lead).
    """
    email = body.email.strip().lower()
    lead = await db.leads.find_one({"email": email})
    if not lead:
        return {"success": False, "reason": "no_matching_lead"}

    # Capture here also implies marketing engagement — nudge the lead toward engaged.
    lessons_watched = lead.get("lessons_watched", 0)
    if body.action_type.startswith("video_") and body.action_type != "video_open":
        await db.leads.update_one(
            {"lead_id": lead["lead_id"]},
            {"$set": {"lessons_watched": max(lessons_watched, 1)}}
        )

    await _log_activity(
        lead["lead_id"],
        body.action_type,
        body.detail or body.action_type.replace("_", " "),
    )
    return {"success": True, "lead_id": lead["lead_id"]}


async def _match_customer_account(email: str) -> Optional[Dict[str, Any]]:
    """Return {user_id, status} when the email already owns an account.

    2026-12-10 Kenneth data-hygiene directive: "you should know when someone
    books if they're a customer or not." Checks the app users collection first
    (registered or paying), then the subscriptions collection by email
    (checkout-first accounts that never made a login). Never raises — a lookup
    problem must not fail the booking webhook.
    """
    try:
        user = await db.users.find_one(
            {"email": email}, {"_id": 0, "user_id": 1, "email": 1}
        )
        if user:
            sub = await db.subscriptions.find_one(
                {"user_id": user.get("user_id")}, {"_id": 0, "status": 1}
            )
            status = "active" if (sub or {}).get("status") == "active" else "registered"
            return {"user_id": user.get("user_id"), "status": status}
        sub = await db.subscriptions.find_one(
            {"email": email, "status": "active"}, {"_id": 0, "user_id": 1, "email": 1}
        )
        if sub:
            return {"user_id": sub.get("user_id"), "status": "active"}
    except Exception as e:
        logger.warning(f"_match_customer_account({email}) failed: {e}")
    return None


@router.post("/booking-webhook")
async def booking_webhook(request: Request):
    """Canonical webhook endpoint for booking-app lead pushes."""
    return await _booking_webhook_handler(request)


async def _booking_webhook_handler(request: Request):
    """
    Webhook endpoint for booking-system notifications from the
    per-brand booking app (booking-trustoffice).

    Booking-time push (booking_confirmed absent/False): captures the lead with
    source="booking-trustoffice-direct" and booked_call=true.
    Confirmed push (booking_confirmed=true): bumps the lead score (+15, the
    same weight calculate_lead_score already gives booked_call) and logs the
    confirmation as an activity. Idempotent on (email, start).
    """
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    # Booking app sends different payload shapes depending on version
    # Common fields: name, email, event_type, starts_at, timezone
    name = (
        body.get("name")
        or body.get("customer", {}).get("name")
        or "Unknown"
    )
    email = (
        body.get("email")
        or body.get("customer", {}).get("email")
        or ""
    )
    if not email:
        logger.warning("Booking webhook received without email — skipping")
        return {"success": False, "error": "No email provided"}

    email = email.strip().lower()
    booked_at = body.get("starts_at") or body.get("start_time") or body.get("start") or datetime.now(timezone.utc).isoformat()
    booking_confirmed = bool(body.get("booking_confirmed"))
    event_id = body.get("event_id")
    event_type = body.get("event_type") or "governance-consultation"
    phone_in = body.get("phone")
    notes_in = body.get("notes")

    # click→book attribution (2026-12-03 booking-funnel audit): booking pushes
    # may carry the lead_id stamped onto the nurture book-a-call link
    # (?lead=<lead_id>&utm_...) plus the utm_* params. Prefer lead_id matching
    # over email (the two can diverge), and store what arrives on the lead so
    # Jeff can see which nurture link produced the booking.
    attr_lead_id = str(body.get("lead_id") or body.get("lead") or "").strip()[:80]
    attr_utm = {
        k: str(body.get(k) or "").strip()[:80]
        for k in ("utm_source", "utm_medium", "utm_campaign")
        if body.get(k)
    }
    attribution = {**({"lead_id": attr_lead_id} if attr_lead_id else {}), **attr_utm}

    # Check if lead already exists (lead_id first — explicit attribution beats
    # the email guess), fall back to email match.
    existing = None
    if attr_lead_id:
        existing = await db.leads.find_one({"lead_id": attr_lead_id})
    if not existing:
        existing = await db.leads.find_one({"email": email})
    if existing:
        update_fields = {
            "name": name,
            "booked_call": True,
            "booked_call_at": booked_at,
            "meeting_date": booked_at,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        if booking_confirmed:
            # Kenneth directive 2026-09-09: confirm click = lead-score bump
            update_fields["booking_confirmed"] = True
            update_fields["booking_confirmed_at"] = datetime.now(timezone.utc).isoformat()
            try:
                update_fields["score"] = min(100, int(existing.get("score") or 0) + 15)
            except (TypeError, ValueError):
                update_fields["score"] = 70
        if phone_in:
            update_fields["phone"] = str(phone_in)[:40]
        # 2026-12-10 Kenneth directive: the per-booking Meet link rides the
        # lead_push from the booking app so the day-before / 1-hour reminder
        # emails can offer a real join link instead of the booking-page
        # fallback. Empty (Meet creation failed) never overwrites a good value.
        meet_in = str(body.get("meet_link") or "").strip()
        if meet_in:
            update_fields["meeting_url"] = meet_in[:500]
        if attribution:
            update_fields["booking_attribution"] = {
                **attribution, "captured_at": datetime.now(timezone.utc).isoformat()
            }
        # 2026-12-10 Kenneth data-hygiene directive: a returning booker who is
        # already a customer/staff account must be flagged on the lead — no
        # duplicate contact entries, stage stays put for converted leads.
        customer = await _match_customer_account(email)
        if customer:
            update_fields["customer_status"] = customer["status"]
            update_fields["customer_user_id"] = customer["user_id"]
            if existing.get("stage") not in ("converted",):
                update_fields["stage"] = "customer_booked"
                update_fields["manual_stage_override"] = False
        await db.leads.update_one({"lead_id": existing["lead_id"]}, {"$set": update_fields})
        lead_id = existing["lead_id"]
        attr_note = (
            " — attribution: " + ", ".join(f"{k}={v}" for k, v in attribution.items())
            if attribution else ""
        )
        cust_note = f" — KNOWN {customer['status'].upper()} account ({customer['user_id']})" if customer else ""
        action = (
            f"Booking confirmed by visitor (email click) for {booked_at} — lead score bumped"
            if booking_confirmed
            else f"Booked a TrustOffice Governance Consultation at {booked_at}"
        ) + attr_note + cust_note
        await _log_activity(lead_id, "booked_call", action)
        logger.info(f"Lead {lead_id} booked call (confirmed={booking_confirmed}) — {email}")
        return {"success": True, "lead_id": lead_id, "is_returning": True}

    # Create new lead
    now = datetime.now(timezone.utc)
    lead_id = f"lead_{uuid.uuid4().hex[:12]}"

    lead_doc = {
        "lead_id": lead_id,
        "email": email,
        "name": name,
        "source": "booking-trustoffice-direct",
        "lead_type": "booking",
        "stage": "booked",
        "manual_stage_override": False,
        "booked_call": True,
        "booked_call_at": booked_at,
        "meeting_date": booked_at,
        "booking_confirmed": booking_confirmed,
        "event_id": event_id,
        "event_type": event_type,
        "nurture_step_sent": 12,  # booked-call leads skip the nurture drip entirely
        "lessons_watched": 0,
        "subscription_status": None,
        "last_login": None,
        "notes": (str(notes_in)[:500] if notes_in else ""),
        "next_action": "Prepare for upcoming governance consultation",
        "score": 70,  # High score — booked a call is strong intent
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    # 2026-12-10: per-booking Meet link → reminder emails join button.
    if body.get("meet_link"):
        lead_doc["meeting_url"] = str(body["meet_link"]).strip()[:500]
    # 2026-12-10 data-hygiene directive: stamp customer status at creation too
    # (booking-app-only customers never pass through capture_lead).
    customer = await _match_customer_account(email)
    if customer:
        lead_doc["customer_status"] = customer["status"]
        lead_doc["customer_user_id"] = customer["user_id"]
        lead_doc["stage"] = "customer_booked"
    if attribution:
        lead_doc["booking_attribution"] = {**attribution, "captured_at": now.isoformat()}
    if phone_in:
        lead_doc["phone"] = str(phone_in)[:40]

    await db.leads.insert_one(lead_doc)
    await _log_activity(
        lead_id, "created",
        f"Lead captured via booking app ({event_type}) at {booked_at}"
        + (" — confirmed by visitor" if booking_confirmed else ""),
    )
    await _log_activity(
        lead_id, "booked_call",
        f"Booked a TrustOffice Governance Consultation at {booked_at}"
        + (" — confirmed by visitor, score bumped" if booking_confirmed else "")
        + (
            " — attribution: " + ", ".join(f"{k}={v}" for k, v in attribution.items())
            if attribution else ""
        ),
    )

    await notify_new_lead(
        name=name,
        email=email,
        source="booked-call",
        lead_stage=lead_doc.get("stage", "new"),
        notes=lead_doc.get("notes") or None,
    )

    # Add to MailerCloud leads list
    try:
        from mailercloud_service import add_to_lead_list
        mc_add = await add_to_lead_list(email, name)
        if mc_add.get("success"):
            await db.leads.update_one(
                {"lead_id": lead_id},
                {"$set": {"mailercloud_list_added_at": now.isoformat()}},
            )
        else:
            logger.warning(f"MailerCloud add failed for {email}: {mc_add.get('error')}")
    except Exception as e:
        logger.warning(f"MailerCloud add failed for {email}: {e}")

    logger.info(f"Lead created from booking app: {lead_id} — {email}")
    
    # Create in-app notification
    await create_notification(
        type="booked_call",
        title=f"Discovery call booked: {name}",
        body=f"Booked a TrustOffice Discovery Call",
        lead_id=lead_id,
        lead_email=email,
        lead_name=name,
        priority="high",
    )

    return {"success": True, "lead_id": lead_id, "is_returning": False}


# Legacy backward-compat alias (booking-trustoffice app still posts here)
@router.post("/tidycal-webhook", include_in_schema=False)
async def tidycal_webhook(request: Request):
    """Backward-compat alias for /booking-webhook."""
    return await _booking_webhook_handler(request)


# ==================== FACEBOOK LEAD ADS WEBHOOK ====================

# Verify token for Facebook webhook subscription verification.
# Set via Railway env var FB_WEBHOOK_VERIFY_TOKEN.
# Facebook sends this during the initial webhook setup to confirm ownership.
FB_WEBHOOK_VERIFY_TOKEN = os.environ.get("FB_WEBHOOK_VERIFY_TOKEN", "")
FB_PAGE_ACCESS_TOKEN = os.environ.get("FB_PAGE_ACCESS_TOKEN", "")
FB_APP_ID = os.environ.get("FB_APP_ID", "")
FB_APP_SECRET = os.environ.get("FB_APP_SECRET", "")


@router.get("/facebook-webhook", include_in_schema=False)
async def facebook_webhook_verify(
    request: Request,
    hub_mode: Optional[str] = Query(None, alias="hub.mode"),
    hub_verify_token: Optional[str] = Query(None, alias="hub.verify_token"),
    hub_challenge: Optional[str] = Query(None, alias="hub.challenge"),
):
    """
    Facebook webhook verification endpoint.
    Facebook sends a GET request with hub.mode=subscribe, hub.verify_token=<your token>,
    and hub.challenge=<a string>. We verify the token and return the challenge.
    This is called once during webhook setup in the Meta Developer dashboard.
    """
    if hub_mode == "subscribe" and hub_verify_token == FB_WEBHOOK_VERIFY_TOKEN:
        logger.info("Facebook webhook verification successful")
        return PlainTextResponse(hub_challenge)
    else:
        logger.warning(
            f"Facebook webhook verification failed — mode={hub_mode}, "
            f"token_match={hub_verify_token == FB_WEBHOOK_VERIFY_TOKEN}"
        )
        raise HTTPException(status_code=403, detail="Webhook verification failed")


def _parse_facebook_field_data(field_data: list) -> dict:
    """Extract name, email, phone, city, job_title, situation, looking_for_system from Facebook form data."""
    name = email = phone = city = job_title = situation = looking_for_system = ""
    custom_answers = {}

    for field in field_data:
        field_name = field.get("name", "").lower()
        values = field.get("values", [])
        value = values[0] if values else ""

        if field_name in ("full_name", "name", "first_name"):
            name = value
        elif field_name in ("email", "work_email", "personal_email"):
            email = value
        elif field_name in ("phone_number", "phone", "mobile"):
            phone = value
        elif field_name == "city":
            city = value
        elif field_name in ("job_title", "title", "position"):
            job_title = value
        elif "situation" in field_name or "best_describes" in field_name:
            situation = value.replace("_", " ")
        elif "looking" in field_name and "system" in field_name:
            looking_for_system = value
        else:
            custom_answers[field.get("name", field_name)] = value

    return {
        "name": name, "email": email, "phone": phone, "city": city,
        "job_title": job_title, "situation": situation,
        "looking_for_system": looking_for_system, "custom_answers": custom_answers,
    }


async def _find_existing_facebook_lead(leadgen_id: str, email: str) -> Optional[dict]:
    """Find an existing lead by leadgen_id (primary) or email (fallback)."""
    existing = await db.leads.find_one({"facebook_leadgen_id": leadgen_id})
    if not existing and email and not email.endswith("@no-email.local"):
        existing = await db.leads.find_one({"email": email})
    return existing


async def _update_facebook_lead(existing: dict, parsed: dict, leadgen_id: str, form_id: str, page_id: str):
    """Update an existing lead with Facebook form data."""
    email = existing.get("email", "")
    now_iso = datetime.now(timezone.utc).isoformat()
    await db.leads.update_one(
        {"email": email},
        {"$set": {
            "name": parsed["name"] or existing.get("name", "Unknown"),
            "source": "facebook-lead-ad",
            "phone": parsed["phone"] or existing.get("phone"),
            "city": parsed["city"] or existing.get("city"),
            "job_title": parsed["job_title"] or existing.get("job_title"),
            "situation": parsed["situation"] or existing.get("situation"),
            "looking_for_system": parsed["looking_for_system"] or existing.get("looking_for_system"),
            "custom_form_answers": parsed["custom_answers"] if parsed["custom_answers"] else existing.get("custom_form_answers", {}),
            "facebook_leadgen_id": leadgen_id,
            "facebook_form_id": form_id,
            "facebook_page_id": page_id,
            "updated_at": now_iso,
        }}
    )
    lead_id = existing["lead_id"]
    await _log_activity(lead_id, "facebook_lead", f"Lead form submitted via Facebook Ad (leadgen_id: {leadgen_id})")
    logger.info(f"Facebook lead updated: {lead_id} — {email}")
    return lead_id


async def _create_facebook_lead(parsed: dict, leadgen_id: str, form_id: str, page_id: str):
    """Create a new lead from Facebook Lead Ad data. Returns the lead_id."""
    name = parsed["name"]
    email = parsed["email"]
    now = datetime.now(timezone.utc)
    lead_id = f"lead_{uuid.uuid4().hex[:12]}"

    lead_doc = {
        "lead_id": lead_id,
        "email": email,
        "name": name,
        "source": "facebook-lead-ad",
        "lead_type": "email_capture",
        "phone": parsed["phone"],
        "city": parsed["city"],
        "job_title": parsed["job_title"],
        "situation": parsed["situation"],
        "looking_for_system": parsed["looking_for_system"],
        "custom_form_answers": parsed["custom_answers"],
        "facebook_leadgen_id": leadgen_id,
        "facebook_form_id": form_id,
        "facebook_page_id": page_id,
        "utm_source": "facebook",
        "utm_medium": "paid-social",
        "utm_campaign": f"meta-lead-ad-{form_id}" if form_id else "meta-lead-ad",
        "stage": "new",
        "manual_stage_override": False,
        "booked_call": False,
        "nurture_step_sent": 0,  # explicit 0 = nothing sent yet; drip catches missing/null too
        "lessons_watched": 0,
        "subscription_status": None,
        "last_login": None,
        "notes": "",
        "next_action": "Call the lead, then send booking link",
        "score": 70,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }

    await db.leads.insert_one(lead_doc)
    await _log_activity(lead_id, "created", f"Lead captured via Facebook Lead Ad (form: {form_id})")
    await _log_activity(lead_id, "facebook_lead", f"Lead form submitted via Facebook Ad (leadgen_id: {leadgen_id})")

    # Send Discord notification
    await _send_facebook_discord_notification(parsed, name, email)
    await create_notification(
        type="new_lead", title=f"New Facebook lead: {name}",
        body=f"Source: Facebook Lead Ad · Phone: {parsed['phone'] or 'N/A'}",
        lead_id=lead_id, lead_email=email, lead_name=name,
    )

    # Exactly one welcome on capture (item 6 dedupe): MailerCloud step-1 is the
    # canonical welcome; Postmark lead_welcome is a fallback only when MC fails.
    if email and not email.endswith("@no-email.local"):
        await _welcome_with_dedupe(db, email, name, lead_id)

    logger.info(f"Facebook lead captured: {lead_id} — {name} — {email}")
    return lead_id


async def _send_facebook_discord_notification(parsed: dict, name: str, email: str):
    """Send Discord notification for a new Facebook lead."""
    try:
        discord_fields = [
            {"name": "Name", "value": name or "Not provided", "inline": True},
            {"name": "Email", "value": email, "inline": True},
            {"name": "Source", "value": "Facebook Lead Ad", "inline": True},
        ]
        if parsed["phone"]:
            discord_fields.append({"name": "Phone", "value": parsed["phone"], "inline": True})
        if parsed["job_title"]:
            discord_fields.append({"name": "Title", "value": parsed["job_title"], "inline": True})
        if parsed["situation"]:
            discord_fields.append({"name": "Situation", "value": parsed["situation"], "inline": False})
        if parsed["looking_for_system"]:
            discord_fields.append({"name": "Looking for system?", "value": parsed["looking_for_system"], "inline": True})

        from discord_service import send_discord_message, DISCORD_LEADS_WEBHOOK_URL, NAVY
        if DISCORD_LEADS_WEBHOOK_URL:
            BOOKING_LINK = "https://trustoffice.app/book-a-call/"
            # Kenneth calls phone leads immediately — ping him directly when a
            # lead has a phone number so the notification actually interrupts.
            # Booking link inline so the invite to book is one click away.
            if parsed["phone"]:
                from phone_sanity import is_calling_quality
                if is_calling_quality(parsed["phone"]):
                    content = (
                        f"<@1479298864539373702> **📞 Call now** — {name} · "
                        f"{parsed['phone']} · {email}\n"
                        f"After the call, send them here to lock a time: {BOOKING_LINK}"
                    )
                else:
                    # Junk-looking number: surface without interrupting Kenneth
                    # (2026-10-26 Rhonda lesson — sequential submission).
                    content = (
                        f"**NEW FACEBOOK LEAD** — {name} · {parsed['phone']} · {email}\n"
                        f"⚠️ Submitted phone failed sanity check (possible typo/fake) — verify before calling. Booking link: {BOOKING_LINK}"
                    )
            else:
                content = (
                    f"**NEW FACEBOOK LEAD** — {name} | no phone | {email}\n"
                    f"Booking link to send them: {BOOKING_LINK}"
                )
            await send_discord_message(
                webhook_url=DISCORD_LEADS_WEBHOOK_URL,
                content=content,
                embeds=[{
                    "title": f"New Facebook Lead: {name}",
                    "color": NAVY,
                    "fields": discord_fields,
                    "footer": {"text": "TrustOffice Lead Management — Call them now!"},
                    "timestamp": datetime.now(timezone.utc).isoformat()
                }]
            )
    except Exception as e:
        logger.warning(f"Failed to send Discord notification for Facebook lead: {e}")


async def _welcome_with_dedupe(db, email: str, name: str, lead_id: str):
    """Send exactly ONE welcome email on lead capture (item 6 dedupe).

    MailerCloud step-1 is the canonical welcome (12-email nurture sequence,
    per the funnel contract: capture -> MailerCloud Leads list -> 90-day drip).
    The Postmark lead_welcome is a FALLBACK used only when the MailerCloud
    step-1 send fails, so a lead never receives both. This replaces the old
    behavior where both a Postmark welcome and a MailerCloud step-1 fired on
    every capture (double welcome). Documented choice: MailerCloud step-1 wins
    when both would succeed same-run.
    """
    mc_step1_ok = False
    try:
        from mailercloud_service import add_to_lead_list, send_nurture_email_via_mailercloud
        # Add to MailerCloud leads list for nurture campaign
        mc_list = await add_to_lead_list(email, name)
        if mc_list.get("success"):
            # Stamp list membership so the drip's list-sync heal (2026-12-03
            # nurture audit) knows this lead is on fySyKH and won't re-add it.
            await db.leads.update_one(
                {"lead_id": lead_id},
                {"$set": {"mailercloud_list_added_at": datetime.now(timezone.utc).isoformat()}},
            )
        else:
            logger.warning(f"MailerCloud add failed for {email}: {mc_list.get('error')}")
        # Send nurture email 1 (the welcome) via MailerCloud
        nurture_result = await send_nurture_email_via_mailercloud(
            email, name, step=1, lead_id=lead_id
        )
        if nurture_result.get("success"):
            mc_step1_ok = True
            await db.leads.update_one(
                {"lead_id": lead_id},
                {"$set": {
                    "nurture_step_sent": 1,
                    "nurture_step1_sent_at": datetime.now(timezone.utc).isoformat(),
                }}
            )
            await _log_activity(lead_id, "email", "Sent nurture email 1/12 via MailerCloud (welcome)")
        else:
            logger.warning(f"MailerCloud nurture email 1 failed for {email}: {nurture_result.get('error')}")
    except Exception as e:
        logger.warning(f"MailerCloud nurture email 1 failed for {email}: {e}")

    # Postmark welcome ONLY as fallback when MailerCloud step-1 did not succeed.
    # 2026-12-03 nurture audit: when the fallback delivers, stamp step 1 as
    # handled (nurture_step_sent=1 + the step-1 sequence anchor). Without the
    # stamp the drip's step-0 catch-up re-sent MailerCloud step-1 up to 6h
    # later and the lead received TWO welcomes — violating the "never receives
    # both" contract above. With the stamp the sequence resumes at step 2
    # (anchor + 3 days); the Postmark welcome carries the course + booking
    # links, so no content is lost. If the fallback ALSO fails, nothing is
    # stamped and the drip catch-up retries MailerCloud step-1 — the lead
    # still ends up with exactly one welcome.
    if not mc_step1_ok:
        fallback_ok = await _send_lead_welcome_email(email, name, lead_id)
        if fallback_ok:
            await db.leads.update_one(
                {"lead_id": lead_id},
                {"$set": {
                    "nurture_step_sent": 1,
                    "nurture_step1_sent_at": datetime.now(timezone.utc).isoformat(),
                    "welcome_channel": "postmark_fallback",
                }}
            )


async def _send_lead_welcome_email(email: str, name: str, lead_id: str) -> bool:
    """Send welcome email with book-a-call CTA. Returns True when delivered.

    Postmark fallback for a failed MailerCloud step-1 send — the caller stamps
    step-1 handled on True so the drip never double-welcomes the lead.
    """
    try:
        course_url = f"{email_service.app_url}/trustee-101"
        booking_url = "https://trustoffice.app/book-a-call/"
        await email_service.send_lead_welcome(
            to_email=email, name=name, course_url=course_url, booking_url=booking_url
        )
        await _log_activity(
            lead_id, "email",
            "Sent welcome email with book-a-call link (Postmark fallback — "
            "MailerCloud step-1 failed; nurture sequence resumes at step 2)",
        )
        return True
    except Exception as e:
        logger.warning(f"Failed to send welcome email to {email}: {e}")
        return False


async def _process_facebook_entry(entry: dict, results: list):
    """Process a single entry from the Facebook webhook payload."""
    page_id = entry.get("id")
    changes = entry.get("changes", [])

    for change in changes:
        if change.get("field") != "leadgen":
            continue

        leadgen_data = change.get("value", {})
        leadgen_id = leadgen_data.get("leadgen_id")
        form_id = leadgen_data.get("form_id")

        if not leadgen_id:
            logger.warning("Facebook webhook: leadgen_id missing from payload")
            continue

        if not FB_PAGE_ACCESS_TOKEN:
            logger.error("FB_PAGE_ACCESS_TOKEN not set — cannot fetch lead data from Facebook")
            results.append({"leadgen_id": leadgen_id, "success": False, "error": "No page access token"})
            continue

        # Fetch the actual lead data from Facebook Graph API
        lead_data = await _fetch_facebook_lead_data(leadgen_id, FB_PAGE_ACCESS_TOKEN)
        if not lead_data:
            logger.error(f"Failed to fetch lead data for leadgen_id={leadgen_id}")
            results.append({"leadgen_id": leadgen_id, "success": False, "error": "Graph API fetch failed"})
            continue

        # Extract name and email from the form data
        parsed = _parse_facebook_field_data(lead_data.get("field_data", []))
        name = parsed["name"] or lead_data.get("name", "Unknown")
        email = parsed["email"]

        if not email:
            logger.warning(f"Facebook lead {leadgen_id} has no email — storing with leadgen_id only")
            email = f"fb_lead_{leadgen_id}@no-email.local"

        email = email.strip().lower()
        parsed["email"] = email
        parsed["name"] = name

        # Check if lead already exists
        existing = await _find_existing_facebook_lead(leadgen_id, email)
        if existing:
            lead_id = await _update_facebook_lead(existing, parsed, leadgen_id, form_id, page_id)
            results.append({"leadgen_id": leadgen_id, "lead_id": lead_id, "success": True, "is_returning": True})
        else:
            lead_id = await _create_facebook_lead(parsed, leadgen_id, form_id, page_id)
            results.append({"leadgen_id": leadgen_id, "lead_id": lead_id, "success": True, "is_returning": False})


@router.post("/facebook-webhook", include_in_schema=False)
async def facebook_webhook_handler(request: Request):
    """
    Facebook Lead Ads webhook endpoint.
    Called by Facebook in real-time when someone submits a lead form on your ad.

    Flow:
    1. Facebook sends a webhook event with leadgen_id
    2. We fetch the actual form data from Facebook's Graph API using the Page Access Token
    3. We create/update a lead in the CRM with source="facebook-lead-ad"
    4. Discord notification + welcome email fire automatically

    No auth required — Facebook signs the payload with X-Hub-Signature-256.
    We verify the signature using the App Secret for security.
    """
    try:
        body = await request.body()
        payload = json.loads(body)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body")

    # Verify X-Hub-Signature-256 header for security
    if FB_APP_SECRET:
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not _verify_facebook_signature(body, signature, FB_APP_SECRET):
            sig_hdr = request.headers.get("X-Hub-Signature-256", "")
            logger.warning(
                f"Facebook webhook signature verification failed "
                f"(sig_hdr_present={bool(sig_hdr)} sig_hdr_len={len(sig_hdr)} "
                f"body_len={len(body)})"
            )
            raise HTTPException(status_code=403, detail="Signature verification failed")

    if payload.get("object") != "page":
        logger.info(f"Facebook webhook received non-page object: {payload.get('object')}")
        return {"success": True, "message": "Ignored non-page object"}

    entries = payload.get("entry", [])
    results = []

    for entry in entries:
        await _process_facebook_entry(entry, results)

    return {"success": True, "processed": len(results), "results": results}


def _verify_facebook_signature(payload: bytes, signature: str, app_secret: str) -> bool:
    """
    Verify the X-Hub-Signature-256 header sent by Facebook.
    Facebook computes HMAC-SHA256 of the request body using the App Secret
    and sends it as 'sha256=<hex_digest>'.
    """
    if not signature or not signature.startswith("sha256="):
        return False
    expected = signature.split("=", 1)[1]
    computed = hmac.new(
        app_secret.encode("utf-8"),
        payload,
        hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, computed)


async def _fetch_facebook_lead_data(leadgen_id: str, access_token: str) -> Optional[dict]:
    """
    Fetch lead data from Facebook Graph API.
    Endpoint: GET /{leadgen_id}?fields=field_data
    Note: do NOT request the "name" field — Graph API rejects it on /{leadgen_id}
    ("(#100) Tried accessing nonexisting field (name)"), which fails the whole fetch.
    Name comes from the form's full_name field instead (handled by _parse_facebook_field_data).
    """
    url = f"https://graph.facebook.com/v18.0/{leadgen_id}"
    params = {
        "fields": "field_data",
        "access_token": access_token,
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            return resp.json()
    except httpx.HTTPStatusError as e:
        logger.error(f"Facebook Graph API error for leadgen_id={leadgen_id}: {e.response.status_code} {e.response.text[:200]}")
        return None
    except Exception as e:
        logger.error(f"Failed to fetch Facebook lead data for {leadgen_id}: {e}")
        return None


@router.get("/analytics")
async def get_lead_analytics(
    admin: dict = Depends(require_leads_or_admin)
):
    """Get lead analytics: funnel, conversion by source, time-to-convert, trend."""
    now = datetime.now(timezone.utc)

    # 1. Funnel counts
    funnel = {}
    for s in LEAD_STAGES:
        funnel[s] = await db.leads.count_documents({"stage": s})
    total = await db.leads.count_documents({})
    funnel["all"] = total

    # 2. Conversion rate by source
    pipeline = [
        {"$group": {
            "_id": "$source",
            "total": {"$sum": 1},
            "converted": {"$sum": {"$cond": [{"$eq": ["$stage", "converted"]}, 1, 0]}},
        }},
        {"$sort": {"total": -1}},
    ]
    source_stats_raw = await db.leads.aggregate(pipeline).to_list(50)
    source_stats = []
    for s in source_stats_raw:
        source_stats.append({
            "source": s["_id"] or "unknown",
            "total": s["total"],
            "converted": s["converted"],
            "conversion_rate": round(s["converted"] / s["total"] * 100, 1) if s["total"] > 0 else 0,
        })

    # 3. Time-to-convert (median days from capture to conversion)
    converted_leads = await db.leads.find(
        {"stage": "converted", "created_at": {"$ne": None}},
        {"_id": 0, "created_at": 1, "updated_at": 1}
    ).to_list(1000)

    conversion_times = []
    for lead in converted_leads:
        created = _parse_iso_date(lead.get("created_at"))
        updated = _parse_iso_date(lead.get("updated_at"))
        if created and updated:
            days = (updated - created).days
            if days >= 0:
                conversion_times.append(days)

    avg_time_to_convert = round(sum(conversion_times) / len(conversion_times), 1) if conversion_times else None
    median_time_to_convert = sorted(conversion_times)[len(conversion_times) // 2] if conversion_times else None

    # 4. Trend (leads per day for last 30 days)
    thirty_days_ago = (now - timedelta(days=30)).isoformat()
    trend_pipeline = [
        {"$match": {"created_at": {"$gte": thirty_days_ago}}},
        {"$group": {
            "_id": {"$substr": ["$created_at", 0, 10]},
            "count": {"$sum": 1},
        }},
        {"$sort": {"_id": 1}},
    ]
    trend_raw = await db.leads.aggregate(trend_pipeline).to_list(30)
    trend = [{"date": t["_id"], "count": t["count"]} for t in trend_raw]

    # 5. Stage velocity (avg days in each stage)
    # We estimate from activity logs — count stage_change activities per lead
    velocity = {}
    for s in LEAD_STAGES:
        velocity[s] = await db.leads.count_documents({"stage": s})

    return {
        "funnel": funnel,
        "source_stats": source_stats,
        "avg_time_to_convert_days": avg_time_to_convert,
        "median_time_to_convert_days": median_time_to_convert,
        "total_converted": len(conversion_times),
        "trend": trend,
        "total_leads": total,
    }


# ==================== EXPORT ENDPOINT ====================


@router.get("/export")
async def export_leads_csv(
    stage: Optional[str] = Query(None, description="Filter by stage"),
    source: Optional[str] = Query(None, description="Filter by source"),
    admin: dict = Depends(require_leads_or_admin)
):
    """Export leads as CSV."""
    query = {}
    if stage and stage != "all":
        if stage not in LEAD_STAGES:
            raise HTTPException(status_code=400, detail=f"Invalid stage: {stage}")
        query["stage"] = stage
    if source:
        query["source"] = source

    leads = await db.leads.find(query, {"_id": 0}).sort("created_at", -1).to_list(5000)

    # Enrich all leads
    for lead in leads:
        _enrich_lead(lead)

    # Build CSV
    output = io.StringIO()
    writer = csv.writer(output)

    headers = [
        "Lead ID", "Name", "Email", "Stage", "Score", "Source", "Origin Source",
        "UTM Source", "UTM Campaign", "UTM Medium", "Referrer",
        "Lessons Watched", "Booked Call", "Subscription Status",
        "Created At", "Updated At", "Next Action", "Notes"
    ]
    writer.writerow(headers)

    for lead in leads:
        writer.writerow([
            lead.get("lead_id", ""),
            lead.get("name", ""),
            lead.get("email", ""),
            lead.get("stage", ""),
            lead.get("score", 0),
            lead.get("source", ""),
            lead.get("origin_source", "") or lead.get("source", ""),
            lead.get("utm_source", ""),
            lead.get("utm_campaign", ""),
            lead.get("utm_medium", ""),
            lead.get("referrer", ""),
            lead.get("lessons_watched", 0),
            "Yes" if lead.get("booked_call") else "No",
            lead.get("subscription_status", ""),
            lead.get("created_at", ""),
            lead.get("updated_at", ""),
            lead.get("next_action", ""),
            lead.get("notes", ""),
        ])

    output.seek(0)
    filename = f"trustoffice-leads-{datetime.now().strftime('%Y-%m-%d')}.csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ==================== BULK ACTION ENDPOINTS ====================


@router.post("/bulk/stage")
async def bulk_update_stage(
    update: BulkStageUpdate,
    admin: dict = Depends(require_leads_or_admin)
):
    """Bulk update stage for multiple leads."""
    if update.stage not in LEAD_STAGES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid stage. Must be one of: {', '.join(LEAD_STAGES)}"
        )

    now = datetime.now(timezone.utc)
    result = await db.leads.update_many(
        {"lead_id": {"$in": update.lead_ids}},
        {"$set": {
            "stage": update.stage,
            "manual_stage_override": True,
            "updated_at": now.isoformat(),
        }}
    )

    # Log activities
    for lead_id in update.lead_ids:
        await _log_activity(lead_id, "stage_change", f"Bulk stage change to {update.stage}")

    logger.info(f"Bulk stage update: {result.modified_count} leads changed to {update.stage}")
    return {"success": True, "modified_count": result.modified_count}


@router.post("/bulk/notes")
async def bulk_add_notes(
    note: BulkNoteAdd,
    admin: dict = Depends(require_leads_or_admin)
):
    """Bulk add notes to multiple leads."""
    for lead_id in note.lead_ids:
        await _log_activity(lead_id, note.action_type, note.content)

    logger.info(f"Bulk note added to {len(note.lead_ids)} leads")
    return {"success": True, "affected_count": len(note.lead_ids)}


@router.post("/bulk/export")
async def bulk_export_csv(
    lead_ids: List[str],
    admin: dict = Depends(require_leads_or_admin)
):
    """Export selected leads as CSV."""
    leads = await db.leads.find(
        {"lead_id": {"$in": lead_ids}},
        {"_id": 0}
    ).to_list(len(lead_ids))

    for lead in leads:
        _enrich_lead(lead)

    output = io.StringIO()
    writer = csv.writer(output)

    headers = [
        "Lead ID", "Name", "Email", "Stage", "Score", "Source", "Origin Source",
        "UTM Source", "UTM Campaign", "UTM Medium", "Referrer",
        "Lessons Watched", "Booked Call", "Subscription Status",
        "Created At", "Updated At", "Next Action", "Notes"
    ]
    writer.writerow(headers)

    for lead in leads:
        writer.writerow([
            lead.get("lead_id", ""),
            lead.get("name", ""),
            lead.get("email", ""),
            lead.get("stage", ""),
            lead.get("score", 0),
            lead.get("source", ""),
            lead.get("origin_source", "") or lead.get("source", ""),
            lead.get("utm_source", ""),
            lead.get("utm_campaign", ""),
            lead.get("utm_medium", ""),
            lead.get("referrer", ""),
            lead.get("lessons_watched", 0),
            "Yes" if lead.get("booked_call") else "No",
            lead.get("subscription_status", ""),
            lead.get("created_at", ""),
            lead.get("updated_at", ""),
            lead.get("next_action", ""),
            lead.get("notes", ""),
        ])

    output.seek(0)
    filename = f"trustoffice-selected-leads-{datetime.now().strftime('%Y-%m-%d')}.csv"

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ==================== ADMIN ENDPOINTS ====================


@router.get("")
async def list_leads(
    stage: Optional[str] = Query(None, description="Filter by stage"),
    source: Optional[str] = Query(None, description="Filter by source (e.g. trustee-101-landing-page)"),
    lead_type: Optional[str] = Query(None, description="Filter by type: email_capture, paid_subscriber"),
    search: Optional[str] = Query(None, description="Search by name or email"),
    booked_call: Optional[bool] = Query(None, description="Filter leads who booked a discovery call"),
    sort_by: str = Query("created_at", description="Sort field"),
    sort_order: str = Query("desc", description="Sort order: asc or desc"),
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    admin: dict = Depends(require_leads_or_admin)
):
    """List all leads with filtering, search, and pagination."""
    query = {}

    if stage and stage != "all":
        if stage not in LEAD_STAGES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid stage. Must be one of: {', '.join(LEAD_STAGES)}"
            )
        query["stage"] = stage

    if source:
        query["source"] = source

    if lead_type:
        query["lead_type"] = lead_type

    if booked_call is not None:
        query["booked_call"] = booked_call

    if search:
        escaped = re.escape(search)
        digits = re.sub(r"\D", "", search)
        ors = [
            {"email": {"$regex": escaped, "$options": "i"}},
            {"name": {"$regex": escaped, "$options": "i"}},
        ]
        # Phone search: match raw value + stripped-digit form so "(812) 801-5542"
        # finds "8128015542" and "812801" finds "+1812...". Stored phones may be
        # masked (+184****4495) or plain (8128015542) — both are string matches.
        if len(digits) >= 4:
            ors.append({"phone": {"$regex": digits}})
        query["$or"] = ors

    total = await db.leads.count_documents(query)
    sort_dir = -1 if sort_order == "desc" else 1
    skip = (page - 1) * limit
    leads = await db.leads.find(query, {"_id": 0}).sort(sort_by, sort_dir).skip(skip).limit(limit).to_list(limit)

    for lead in leads:
        _enrich_lead(lead)

    stage_counts = {}
    for s in LEAD_STAGES:
        stage_counts[s] = await db.leads.count_documents({"stage": s})
    stage_counts["all"] = total
    stage_counts["booked_call"] = await db.leads.count_documents({"booked_call": True})

    return {
        "leads": leads,
        "total": total,
        "page": page,
        "limit": limit,
        "stages": stage_counts,
    }


@router.get("/{lead_id}")
async def get_lead(
    lead_id: str,
    admin: dict = Depends(require_leads_or_admin)
):
    """Get detailed lead information with score breakdown."""
    lead = await db.leads.find_one({"lead_id": lead_id}, {"_id": 0})
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    _enrich_lead(lead)
    lead["score_breakdown"] = get_score_breakdown(lead)

    activities = await db.lead_activities.find(
        {"lead_id": lead_id},
        {"_id": 0}
    ).sort("created_at", -1).limit(50).to_list(50)
    lead["activities"] = activities

    return lead


@router.patch("/{lead_id}")
async def update_lead(
    lead_id: str,
    update: LeadUpdate,
    admin: dict = Depends(require_leads_or_admin)
):
    """Update a lead's stage, notes, or next action."""
    lead = await db.leads.find_one({"lead_id": lead_id})
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    update_data = {}
    old_stage = lead.get("stage")
    call_was = lead.get("call_outcome")

    if update.stage:
        if update.stage not in LEAD_STAGES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid stage. Must be one of: {', '.join(LEAD_STAGES)}"
            )
        update_data["stage"] = update.stage
        update_data["manual_stage_override"] = True

    if update.notes is not None:
        update_data["notes"] = update.notes

    if update.next_action is not None:
        update_data["next_action"] = update.next_action

    if update.call_outcome is not None:
        if update.call_outcome not in ("show", "no_show"):
            raise HTTPException(
                status_code=400,
                detail=f"Invalid call_outcome. Must be 'show' or 'no_show'."
            )
        update_data["call_outcome"] = update.call_outcome

    if update_data:
        update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        await db.leads.update_one(
            {"lead_id": lead_id},
            {"$set": update_data}
        )

        if update.call_outcome is not None and update.call_outcome != call_was:
            await _log_activity(
                lead_id, "call_outcome",
                f"Discovery call marked: {update.call_outcome.replace('_', ' ')}"
            )

        if update.stage and update.stage != old_stage:
            await _log_activity(
                lead_id, "stage_change",
                f"Stage changed from {old_stage} to {update.stage} (manual)"
            )
            await notify_lead_stage_change(
                name=lead.get("name", ""),
                email=lead.get("email", ""),
                old_stage=old_stage or "unknown",
                new_stage=update.stage,
                details=update.notes
            )
            # Create in-app notification for stage change
            await create_notification(
                type="lead_stage_change",
                title=f"Lead stage changed: {lead.get('name', '')}",
                body=f"{old_stage} → {update.stage}",
                lead_id=lead_id,
                lead_email=lead.get("email"),
                lead_name=lead.get("name"),
            )

        if update.notes:
            await _log_activity(lead_id, "note_added", update.notes)

    return {"success": True, "lead_id": lead_id}


@router.post("/{lead_id}/course-progress")
async def set_lead_course_progress(
    lead_id: str,
    body: dict,
    admin: dict = Depends(require_leads_or_admin)
):
    """Set a lead's course progress. Auto-advances stage from new → engaged."""
    lead = await db.leads.find_one({"lead_id": lead_id})
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    lessons_watched = body.get("lessons_watched", 0)
    email = lead.get("email")
    if email:
        await update_lead_course_progress(email, lessons_watched)
    else:
        # Fallback: update directly
        await db.leads.update_one(
            {"lead_id": lead_id},
            {"$set": {
                "lessons_watched": lessons_watched,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }}
        )

    return {"success": True, "lead_id": lead_id, "lessons_watched": lessons_watched}


@router.post("/{lead_id}/notes")
async def add_lead_note(
    lead_id: str,
    note: LeadNote,
    admin: dict = Depends(require_leads_or_admin)
):
    """Add a note to a lead's activity log."""
    lead = await db.leads.find_one({"lead_id": lead_id})
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    await _log_activity(lead_id, note.action_type, note.content)
    return {"success": True, "lead_id": lead_id}


# ==================== INTERNAL HELPERS ====================


async def _log_activity(lead_id: str, action_type: str, content: str):
    """Log an activity entry for a lead.

    created_at is stored as a BSON Date (item 5) so time-range queries work
    consistently. Legacy docs with an ISO string created_at are tolerated via
    the _as_dt read-compat helper used by the pipeline monitor/backfill.
    """
    await db.lead_activities.insert_one({
        "activity_id": f"act_{uuid.uuid4().hex[:12]}",
        "lead_id": lead_id,
        "action_type": action_type,
        "content": content,
        "created_at": datetime.now(timezone.utc),
    })


async def stamp_lead_registered(email: str, user_id: str) -> bool:
    """
    Attribution stamp #1 (Lead -> Registered).

    When a new account is provisioned (checkout-first, _provision_guest_account
    in routers/subscriptions.py), link any matching lead to that user and mark
    it as `registered`. Match is by email OR by an existing user_id on the lead
    doc. The lead's `user_id` field is the canonical join key going forward.

    Backward-compatible: never raises. If matching fails, logs a warning and
    returns False so the caller's signup/provisioning flow is unaffected.
    """
    if not email and not user_id:
        return False
    try:
        query = {"$or": [{"email": email}, {"user_id": user_id}]} if (email and user_id) else (
            {"email": email} if email else {"user_id": user_id}
        )
        lead = await db.leads.find_one(query)
        if not lead:
            return False

        now = datetime.now(timezone.utc)
        old_stage = lead.get("stage")
        await db.leads.update_one(
            {"lead_id": lead["lead_id"]},
            {"$set": {
                "user_id": user_id,
                "registered_at": now.isoformat(),
                "stage": "registered",
                "manual_stage_override": False,
                "updated_at": now.isoformat(),
            }},
        )
        if old_stage != "registered":
            await _log_activity(
                lead["lead_id"], "registered",
                f"Lead linked to new account {user_id} (registered) — email {email}",
            )
            await notify_lead_stage_change(
                name=lead.get("name", ""),
                email=email,
                old_stage=old_stage or "unknown",
                new_stage="registered",
                details=f"Account created (user_id {user_id})",
            )
        logger.info(f"Lead {lead['lead_id']} stamped registered -> {user_id} ({email})")
        return True
    except Exception as e:
        logger.warning(f"stamp_lead_registered failed for email={email} user_id={user_id}: {e}")
        return False


async def mark_lead_as_subscribed(email: str, user_id: str):
    """
    Mark an existing lead as having subscribed to TrustOffice.
    Called from the Stripe webhook when a lead completes checkout.
    This is the bridge between the lead CRM and the subscription system.

    Attribution stamp #2 (Lead -> Subscriber). Matches by email OR user_id and
    stamps converted_at + stage='converted'. Never raises — on any failure it
    logs a warning so the webhook's subscription flow continues unaffected.
    """
    if not email and not user_id:
        return
    try:
        query = {"$or": [{"email": email}, {"user_id": user_id}]} if (email and user_id) else (
            {"email": email} if email else {"user_id": user_id}
        )
        lead = await db.leads.find_one(query)
        if not lead:
            logger.info(f"No lead found for email={email} user_id={user_id} — subscribed without a lead first")
            return

        old_stage = lead.get("stage")
        now = datetime.now(timezone.utc)

        await db.leads.update_one(
            {"lead_id": lead["lead_id"]},
            {"$set": {
                "lead_type": "paid_subscriber",
                "subscription_status": "active",
                "user_id": user_id,
                "converted_at": now.isoformat(),
                "stage": "converted",
                "manual_stage_override": False,
                "updated_at": now.isoformat(),
            }}
        )

        if old_stage != "converted":
            await _log_activity(
                lead["lead_id"], "converted",
                f"Lead converted to subscriber (user_id {user_id}) — linked from {old_stage}"
            )
        await notify_lead_stage_change(
            name=lead.get("name", ""),
            email=email,
            old_stage=old_stage or "unknown",
            new_stage="converted",
            details="Subscribed to TrustOffice"
        )
        # Create in-app notification for conversion
        await create_notification(
            type="lead_converted",
            title=f"Lead converted: {lead.get('name', '')}",
            body=f"Subscribed to TrustOffice (was: {old_stage})",
            lead_id=lead["lead_id"],
            lead_email=email,
            lead_name=lead.get("name", ""),
        )

        # Bridge the converted lead into the customer-memory layer so the admin
        # Conversations view can show who converted and where they came from.
        try:
            from services.contact_memory_service import upsert_contact_from_lead
            await upsert_contact_from_lead(
                email=email,
                name=lead.get("name"),
                lead=lead,
                user_id=user_id,
            )
            logger.info(f"Lead {lead['lead_id']} linked to a contact record ({email})")
        except Exception as e:
            logger.warning(
                f"Failed to link lead {lead['lead_id']} to a contact record: {e}"
            )

        logger.info(f"Lead {lead['lead_id']} marked as subscribed — {email}")
    except Exception as e:
        logger.warning(f"mark_lead_as_subscribed failed for email={email} user_id={user_id}: {e}")


async def update_lead_course_progress(email: str, lessons_watched: int):
    """
    Update a lead's course progress and auto-advance stage.
    Called from the course progress tracking endpoint.
    Does NOT override manual stage overrides.
    """
    lead = await db.leads.find_one({"email": email})
    if not lead:
        return

    if lead.get("manual_stage_override"):
        await db.leads.update_one(
            {"email": email},
            {"$set": {
                "lessons_watched": lessons_watched,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }}
        )
        return

    old_stage = lead.get("stage")
    update = {
        "lessons_watched": lessons_watched,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    # Auto-advance: new → engaged when they watch their first lesson
    if lessons_watched > 0 and old_stage == "new":
        update["stage"] = "engaged"

    await db.leads.update_one(
        {"email": email},
        {"$set": update}
    )

    if update.get("stage") and update["stage"] != old_stage:
        await _log_activity(
            lead["lead_id"],
            "stage_change",
            f"Auto-advanced from {old_stage} to {update['stage']} (watched {lessons_watched}/9 lessons)"
        )
        await notify_lead_stage_change(
            name=lead.get("name", ""),
            email=email,
            old_stage=old_stage or "unknown",
            new_stage=update["stage"],
            details=f"Watched {lessons_watched}/9 lessons"
        )
