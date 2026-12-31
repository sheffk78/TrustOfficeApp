"""
Admin API - Programmatic access for AI agents and automation tools.

Authentication: API Key via X-Admin-API-Key header
Rate Limit: 100 requests per minute
Audit: All actions logged to admin_api_audit collection

Endpoints:
- GET  /admin-api/stats/daily     - Daily statistics (new users, trials, purchases)
- GET  /admin-api/stats/summary   - Overall summary statistics
- GET  /admin-api/subscriptions/renewals - Subscription renewals / past-due / triage rows
- GET  /admin-api/users           - List users with filters
- GET  /admin-api/users/{user_id} - Get specific user details
- POST /admin-api/users/{user_id}/extend-trial      - Extend trial period
- POST /admin-api/users/{user_id}/gift-subscription - Gift subscription
- POST /admin-api/users/{user_id}/grant-stats      - Grant stats access
- POST /admin-api/subscriptions/{user_id}/fix      - Fix subscription fields
"""

from fastapi import APIRouter, HTTPException, Depends, Request, Query
from fastapi.security import APIKeyHeader
from pydantic import BaseModel
from datetime import datetime, timezone, timedelta
import re
import secrets
from typing import Optional, List
import os
import logging
import uuid
from collections import defaultdict
from collections.abc import Mapping
import time

import stripe

from database import db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin-api", tags=["admin-api"])

stripe.api_key = os.environ.get("STRIPE_SECRET_KEY")
TRUSTOFFICE_PRICE_IDS = {
    pid for pid in (
        os.environ.get("STRIPE_MONTHLY_PRICE_ID"),
        os.environ.get("STRIPE_ANNUAL_PRICE_ID"),
        os.environ.get("STRIPE_TRUSTEE_MONTHLY_PRICE_ID"),
        os.environ.get("STRIPE_TRUSTEE_ANNUAL_PRICE_ID"),
        os.environ.get("STRIPE_ESTATE_MONTHLY_PRICE_ID"),
        os.environ.get("STRIPE_ESTATE_ANNUAL_PRICE_ID"),
        os.environ.get("STRIPE_ADVISOR_MONTHLY_PRICE_ID"),
        os.environ.get("STRIPE_ADVISOR_ANNUAL_PRICE_ID"),
        os.environ.get("STRIPE_WINGPOINT_ANNUAL_PRICE_ID"),
    ) if pid  # Filter out None / empty strings
}


def _stripe_price_id(line):
    """Extract a Stripe Price ID across Stripe SDK object shapes."""
    price = getattr(line, "price", None)
    if isinstance(price, str):
        return price
    if price is not None:
        return getattr(price, "id", None)
    pricing = getattr(line, "pricing", None)
    details = getattr(pricing, "price_details", None) if pricing else None
    return getattr(details, "price", None) if details else None


def _is_trustoffice_invoice(invoice):
    """Return True only for invoices containing a configured TJB price."""
    if not any(TRUSTOFFICE_PRICE_IDS):
        logger.warning("No TrustOffice Stripe price IDs configured")
        return False
    try:
        return any(_stripe_price_id(line) in TRUSTOFFICE_PRICE_IDS
                   for line in invoice.lines.data)
    except (AttributeError, TypeError):
        return False


def _fetch_verified_revenue():
    """Return (paid_invoice_cents, invoice_count, verified_active_mrr_cents).

    Stripe is authoritative here. MongoDB contains historical transactions from
    the pre-migration account and gifted/manual subscriptions, so it cannot be
    used as the revenue source for this endpoint.
    """
    total_cents = 0
    invoice_count = 0
    mrr_cents = 0
    try:
        invoices = stripe.Invoice.list(status="paid", limit=100)
        for invoice in invoices.auto_paging_iter():
            if _is_trustoffice_invoice(invoice):
                total_cents += invoice.amount_paid or invoice.total or 0
                invoice_count += 1

        subscriptions = stripe.Subscription.list(status="active", limit=100)
        for subscription in subscriptions.auto_paging_iter():
            for item in subscription["items"]["data"]:
                # Stripe SDK objects don't support .get() — use getattr with defaults
                price = getattr(item, "price", None)
                if price is None:
                    continue
                price_id = getattr(price, "id", None)
                if not price_id or price_id not in TRUSTOFFICE_PRICE_IDS:
                    continue
                unit_amount = getattr(price, "unit_amount", 0) or 0
                recurring = getattr(price, "recurring", None)
                interval = getattr(recurring, "interval", None) if recurring else None
                interval_count = getattr(recurring, "interval_count", 1) if recurring else 1
                quantity = getattr(item, "quantity", 1) or 1
                if interval == "year":
                    mrr_cents += round(unit_amount / (12 * interval_count)) * quantity
                elif interval == "month":
                    mrr_cents += round(unit_amount / interval_count) * quantity
        return total_cents, invoice_count, mrr_cents
    except stripe.StripeError as exc:
        logger.error("Stripe revenue verification failed: %s", exc)
        return 0, 0, 0
    except Exception as exc:
        logger.error("Revenue verification unexpected error: %s", exc, exc_info=True)
        return 0, 0, 0

# API Key configuration
ADMIN_API_KEY = os.environ.get("ADMIN_API_KEY")
api_key_header = APIKeyHeader(name="X-Admin-API-Key", auto_error=False)

# Rate limiting
rate_limit_store = defaultdict(list)
RATE_LIMIT_WINDOW = 60  # 1 minute
RATE_LIMIT_MAX = 100    # 100 requests per minute


# ==================== AUTHENTICATION ====================

async def verify_api_key(request: Request, api_key: str = Depends(api_key_header)):
    """Verify the Admin API key and apply rate limiting."""
    if not ADMIN_API_KEY:
        logger.error("ADMIN_API_KEY not configured")
        raise HTTPException(status_code=500, detail="Admin API not configured")
    
    if not api_key:
        raise HTTPException(status_code=401, detail="Missing API key. Use X-Admin-API-Key header.")
    
    # Rate limit BEFORE key check (prevents brute-force + DB flooding)
    client_ip = get_client_ip(request)
    if check_rate_limit(client_ip):
        logger.warning(f"Admin API rate limit exceeded for IP: {client_ip}")
        raise HTTPException(status_code=429, detail="Rate limit exceeded. Max 100 requests per minute.")
    
    # Check the key with constant-time comparison (prevents timing attacks)
    if not secrets.compare_digest(api_key, ADMIN_API_KEY):
        # Log failed attempt
        await log_api_action(
            action="auth_failed",
            details={"reason": "invalid_api_key"},
            ip_address=client_ip
        )
        raise HTTPException(status_code=401, detail="Invalid API key")
    
    return api_key


def get_client_ip(request: Request) -> str:
    """Extract client IP from request.
    
    Security: Use the rightmost IP in X-Forwarded-For, which is set by
    the closest trusted proxy and harder to spoof than the leftmost IP.
    """
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(identifier: str) -> bool:
    """Check if rate limit exceeded. Returns True if exceeded."""
    now = time.time()
    rate_limit_store[identifier] = [t for t in rate_limit_store[identifier] if now - t < RATE_LIMIT_WINDOW]
    
    if len(rate_limit_store[identifier]) >= RATE_LIMIT_MAX:
        return True
    
    rate_limit_store[identifier].append(now)
    return False


async def log_api_action(action: str, details: dict = None, ip_address: str = None, user_id: str = None):
    """Log API action for audit trail."""
    await db.admin_api_audit.insert_one({
        "audit_id": f"api_audit_{uuid.uuid4().hex[:12]}",
        "action": action,
        "details": details or {},
        "user_id": user_id,
        "ip_address": ip_address,
        "timestamp": datetime.now(timezone.utc).isoformat()
    })


# ==================== MODELS ====================

class ExtendTrialRequest(BaseModel):
    days: int = 14  # Days to extend trial


class GiftSubscriptionRequest(BaseModel):
    plan_type: str  # "monthly", "annual", "trustee", "estate", "advisor", or "forever_free"
    reason: Optional[str] = None  # Optional reason for gifting


class UserListParams(BaseModel):
    status: Optional[str] = None  # trialing, active, expired, canceled
    created_after: Optional[str] = None  # ISO date string
    created_before: Optional[str] = None
    limit: int = 50
    skip: int = 0


class FixSubscriptionRequest(BaseModel):
    plan_type: Optional[str] = None
    stripe_subscription_id: Optional[str] = None
    stripe_customer_id: Optional[str] = None
    status: Optional[str] = None
    current_period_end: Optional[str] = None


# ==================== USER ACCESS GUARD ====================

async def check_admin_access_locked(user_id: str):
    """Check if a user has admin_access_locked enabled in their preferences.
    Raises HTTPException(403) if the user has locked admin access.
    """
    locked_pref = await db.user_preferences.find_one(
        {"user_id": user_id},
        {"_id": 0, "admin_access_locked": 1}
    )
    if locked_pref and locked_pref.get("admin_access_locked") is True:
        raise HTTPException(
            status_code=403,
            detail="This user has locked admin access to their account. They must disable the lock in Settings before admin access is granted."
        )


# ==================== STATS ENDPOINTS ====================

@router.get("/stats/daily")
async def get_daily_stats(
    request: Request,
    date: Optional[str] = Query(None, description="Date in YYYY-MM-DD format. Defaults to today."),
    api_key: str = Depends(verify_api_key)
):
    """
    Get daily statistics for a specific date.
    
    Returns:
    - new_users: Users who registered on this date
    - new_trials: Users who started trials on this date
    - new_purchases: Users who purchased on this date
    - trial_conversions: Trials that converted to paid on this date
    """
    # Parse date or use today
    if date:
        try:
            target_date = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    else:
        target_date = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    
    next_date = target_date + timedelta(days=1)
    
    # Query for new users
    new_users = await db.users.count_documents({
        "created_at": {
            "$gte": target_date.isoformat(),
            "$lt": next_date.isoformat()
        }
    })
    
    # Query for new users (alternative: check if created_at is a string or datetime)
    # Some records might have different formats, so let's be flexible
    new_users_alt = await db.users.count_documents({
        "$expr": {
            "$and": [
                {"$gte": [{"$substr": ["$created_at", 0, 10]}, target_date.strftime("%Y-%m-%d")]},
                {"$lt": [{"$substr": ["$created_at", 0, 10]}, next_date.strftime("%Y-%m-%d")]}
            ]
        }
    })
    new_users = max(new_users, new_users_alt)
    
    # Query for new trials (users whose trial started on this date)
    new_trials = await db.subscriptions.count_documents({
        "status": "trialing",
        "$expr": {
            "$and": [
                {"$gte": [{"$substr": ["$trial_start", 0, 10]}, target_date.strftime("%Y-%m-%d")]},
                {"$lt": [{"$substr": ["$trial_start", 0, 10]}, next_date.strftime("%Y-%m-%d")]}
            ]
        }
    })
    
    # Query for new purchases (subscriptions that became active on this date)
    new_purchases = await db.subscriptions.count_documents({
        "status": "active",
        "$expr": {
            "$and": [
                {"$gte": [{"$substr": ["$activated_at", 0, 10]}, target_date.strftime("%Y-%m-%d")]},
                {"$lt": [{"$substr": ["$activated_at", 0, 10]}, next_date.strftime("%Y-%m-%d")]}
            ]
        }
    })
    
    # Also check payment transactions for purchases
    purchase_transactions = await db.payment_transactions.count_documents({
        "status": "succeeded",
        "$expr": {
            "$and": [
                {"$gte": [{"$substr": ["$created_at", 0, 10]}, target_date.strftime("%Y-%m-%d")]},
                {"$lt": [{"$substr": ["$created_at", 0, 10]}, next_date.strftime("%Y-%m-%d")]}
            ]
        }
    })
    
    # Log the action
    await log_api_action(
        action="get_daily_stats",
        details={"date": target_date.strftime("%Y-%m-%d")},
        ip_address=get_client_ip(request)
    )
    
    return {
        "date": target_date.strftime("%Y-%m-%d"),
        "stats": {
            "new_users": new_users,
            "new_trials": new_trials,
            "new_purchases": new_purchases,
            "purchase_transactions": purchase_transactions
        },
        "generated_at": datetime.now(timezone.utc).isoformat()
    }


@router.get("/stats/summary")
async def get_summary_stats(
    request: Request,
    api_key: str = Depends(verify_api_key)
):
    """
    Get overall summary statistics.
    
    Returns:
    - total_users: Total registered users
    - active_subscriptions: Users with active paid subscriptions
    - trialing_users: Users currently in trial
    - expired_trials: Users whose trials have expired
    - forever_free: Users with forever free access
    - monthly/annual breakdown
    """
    total_users = await db.users.count_documents({})
    
    # Subscription status breakdown
    active_subscriptions = await db.subscriptions.count_documents({"status": "active"})
    trialing = await db.subscriptions.count_documents({"status": "trialing"})
    expired = await db.subscriptions.count_documents({"status": "expired"})
    canceled = await db.subscriptions.count_documents({"status": "canceled"})
    forever_free = await db.subscriptions.count_documents({"status": "forever_free"})
    gifted = await db.subscriptions.count_documents({"gifted": True})
    
    # Plan breakdown for active subscriptions
    monthly_active = await db.subscriptions.count_documents({"status": "active", "plan_type": "monthly"})
    annual_active = await db.subscriptions.count_documents({"status": "active", "plan_type": "annual"})
    trustee_active = await db.subscriptions.count_documents({"status": "active", "plan_type": "trustee"})
    estate_active = await db.subscriptions.count_documents({"status": "active", "plan_type": "estate"})
    advisor_active = await db.subscriptions.count_documents({"status": "active", "plan_type": "advisor"})
    
    # Users who registered in the last 7 days
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
    new_users_7d = await db.users.count_documents({
        "created_at": {"$gte": week_ago}
    })
    
    # Users who registered in the last 30 days
    month_ago = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    new_users_30d = await db.users.count_documents({
        "created_at": {"$gte": month_ago}
    })
    
    # Revenue is authoritative from current-account Stripe data, not MongoDB.
    # MongoDB contains orphaned pre-migration transactions and gifted/manual subs.
    total_revenue, total_transactions, monthly_mrr = _fetch_verified_revenue()
    
    await log_api_action(
        action="get_summary_stats",
        ip_address=get_client_ip(request)
    )
    
    return {
        "users": {
            "total": total_users,
            "new_last_7_days": new_users_7d,
            "new_last_30_days": new_users_30d
        },
        "subscriptions": {
            "active": active_subscriptions,
            "trialing": trialing,
            "expired": expired,
            "canceled": canceled,
            "forever_free": forever_free,
            "gifted": gifted
        },
        "plans": {
            "monthly_active": monthly_active,
            "annual_active": annual_active,
            "trustee_active": trustee_active,
            "estate_active": estate_active,
            "advisor_active": advisor_active
        },
        "revenue": {
            "total_cents": total_revenue,
            "total_formatted": f"${total_revenue / 100:,.2f}",
            "transaction_count": total_transactions,
            "mrr_cents": monthly_mrr,
            "mrr_formatted": f"${monthly_mrr / 100:,.2f}"
        },
        "generated_at": datetime.now(timezone.utc).isoformat()
    }


# ==================== USER ENDPOINTS ====================

@router.get("/users")
async def list_users(
    request: Request,
    status: Optional[str] = Query(None, description="Filter by subscription status: trialing, active, expired, canceled, forever_free"),
    created_after: Optional[str] = Query(None, description="Filter users created after this date (YYYY-MM-DD)"),
    created_before: Optional[str] = Query(None, description="Filter users created before this date (YYYY-MM-DD)"),
    search: Optional[str] = Query(None, description="Search by email or name"),
    limit: int = Query(50, ge=1, le=100),
    skip: int = Query(0, ge=0),
    api_key: str = Depends(verify_api_key)
):
    """
    List users with optional filters.
    """
    query = {}
    
    # Build user query
    if search:
        # Escape regex metacharacters to prevent NoSQL injection / ReDoS
        escaped_search = re.escape(search)
        query["$or"] = [
            {"email": {"$regex": escaped_search, "$options": "i"}},
            {"name": {"$regex": escaped_search, "$options": "i"}}
        ]
    
    if created_after:
        query["created_at"] = {"$gte": created_after}
    
    if created_before:
        if "created_at" in query:
            query["created_at"]["$lt"] = created_before
        else:
            query["created_at"] = {"$lt": created_before}
    
    # Get users
    users = await db.users.find(query, {"_id": 0, "password_hash": 0}).sort("created_at", -1).skip(skip).limit(limit).to_list(length=limit)
    
    # If status filter, we need to join with subscriptions
    if status:
        user_ids = [u["user_id"] for u in users]
        subs = await db.subscriptions.find(
            {"user_id": {"$in": user_ids}, "status": status},
            {"_id": 0, "user_id": 1}
        ).to_list(length=len(user_ids))
        valid_user_ids = {s["user_id"] for s in subs}
        users = [u for u in users if u["user_id"] in valid_user_ids]
    
    # Enrich with subscription data
    enriched_users = []
    for user in users:
        sub = await db.subscriptions.find_one(
            {"user_id": user["user_id"]},
            {"_id": 0}
        )
        trust_count = await db.trusts.count_documents({"user_id": user["user_id"]})
        
        enriched_users.append({
            "user_id": user["user_id"],
            "email": user.get("email"),
            "name": user.get("name"),
            "created_at": user.get("created_at"),
            "is_admin": user.get("is_admin", False),
            "subscription": {
                "status": sub.get("status") if sub else "none",
                "plan": sub.get("plan") if sub else None,
                "plan_type": sub.get("plan_type") if sub else None,
                "billing_period": sub.get("billing_period") if sub else None,
                "trial_end": sub.get("trial_end") if sub else None
            } if sub else None,
            "trust_count": trust_count
        })
    
    total = await db.users.count_documents(query)
    
    await log_api_action(
        action="list_users",
        details={"status": status, "limit": limit, "skip": skip},
        ip_address=get_client_ip(request)
    )
    
    return {
        "users": enriched_users,
        "total": total,
        "limit": limit,
        "skip": skip
    }


@router.get("/users/{user_id}")
async def get_user(
    user_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key)
):
    """
    Get detailed information about a specific user.
    """
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Check if user has locked admin access
    await check_admin_access_locked(user_id)
    
    # Get subscription
    subscription = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
    
    # Get trust count
    trust_count = await db.trusts.count_documents({"user_id": user_id})
    
    # Get recent activity
    recent_minutes = await db.minutes_records.count_documents({"user_id": user_id})
    recent_distributions = await db.distribution_records.count_documents({"user_id": user_id})
    
    await log_api_action(
        action="get_user",
        details={"target_user_id": user_id},
        ip_address=get_client_ip(request)
    )
    
    return {
        "user": {
            "user_id": user["user_id"],
            "email": user.get("email"),
            "name": user.get("name"),
            "created_at": user.get("created_at"),
            "is_admin": user.get("is_admin", False)
        },
        "subscription": _enrich_subscription_display(subscription),
        "stats": {
            "trust_count": trust_count,
            "minutes_count": recent_minutes,
            "distributions_count": recent_distributions
        }
    }


def _enrich_subscription_display(subscription):
    """Add tier_display_name to a raw subscription dict for admin display."""
    if not subscription:
        return subscription
    # Make a shallow copy so we don't mutate the DB document
    sub = dict(subscription)
    tier_name_map = {
        "trustee": "Trustee",
        "estate": "Estate",
        "advisor": "Advisor",
        "monthly": "Trustee (Legacy)",
        "annual": "Trustee (Legacy)",
        "forever_free": "Forever Free",
        "free": "Free",
    }
    plan_type = sub.get("plan_type") or ""
    legacy_trust_limit = sub.get("legacy_trust_limit")
    display_name = tier_name_map.get(plan_type, plan_type or "Free")
    # Append (Legacy) for grandfathered users on any tier with legacy_trust_limit set
    if legacy_trust_limit and legacy_trust_limit > 1 and plan_type in ("trustee", "monthly", "annual"):
        if "(Legacy)" not in display_name:
            display_name = f"{display_name} (Legacy)"
    billing_period = sub.get("billing_period")
    if billing_period:
        period_label = billing_period.capitalize()
        display_name = f"{display_name} ({period_label})"
    sub["tier_display_name"] = display_name
    return sub


# ==================== ACTION ENDPOINTS ====================

@router.post("/users/{user_id}/extend-trial")
async def extend_trial(
    user_id: str,
    request: Request,
    body: ExtendTrialRequest,
    api_key: str = Depends(verify_api_key)
):
    """
    Extend a user's trial period.
    
    - days: Number of days to extend (default: 14)
    """
    if body.days < 1 or body.days > 365:
        raise HTTPException(status_code=400, detail="Days must be between 1 and 365")
    
    # Check if user has locked admin access
    await check_admin_access_locked(user_id)
    
    # Find user
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Find or create subscription
    subscription = await db.subscriptions.find_one({"user_id": user_id})
    
    if subscription:
        # Calculate new trial end
        current_end = subscription.get("trial_end")
        if current_end:
            try:
                current_end_dt = datetime.fromisoformat(current_end.replace("Z", "+00:00"))
            except (ValueError, AttributeError):
                current_end_dt = datetime.now(timezone.utc)
        else:
            current_end_dt = datetime.now(timezone.utc)
        
        # If trial already ended, extend from now
        if current_end_dt < datetime.now(timezone.utc):
            current_end_dt = datetime.now(timezone.utc)
        
        new_trial_end = current_end_dt + timedelta(days=body.days)
        
        await db.subscriptions.update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "status": "trialing",
                    "trial_end": new_trial_end.isoformat(),
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }
            }
        )
    else:
        # Create new trial subscription
        new_trial_end = datetime.now(timezone.utc) + timedelta(days=body.days)
        await db.subscriptions.insert_one({
            "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
            "user_id": user_id,
            "status": "trialing",
            "plan": None,
            "trial_start": datetime.now(timezone.utc).isoformat(),
            "trial_end": new_trial_end.isoformat(),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        })
    
    # Update user's subscription_status
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"subscription_status": "trialing"}}
    )
    
    await log_api_action(
        action="extend_trial",
        details={"target_user_id": user_id, "days": body.days, "new_trial_end": new_trial_end.isoformat()},
        user_id=user_id,
        ip_address=get_client_ip(request)
    )
    
    logger.info(f"API: Extended trial for {user['email']} by {body.days} days")
    
    return {
        "success": True,
        "message": f"Trial extended by {body.days} days",
        "user_id": user_id,
        "email": user.get("email"),
        "new_trial_end": new_trial_end.isoformat()
    }


@router.post("/users/{user_id}/gift-subscription")
async def gift_subscription(
    user_id: str,
    request: Request,
    body: GiftSubscriptionRequest,
    api_key: str = Depends(verify_api_key)
):
    """
    Gift a subscription to a user.
    
    - plan_type: "monthly", "annual", "trustee", "estate", "advisor", or "forever_free"
    - reason: Optional reason for gifting (logged for audit)
    """
    valid_plans = ["monthly", "annual", "trustee", "estate", "advisor", "forever_free"]
    if body.plan_type not in valid_plans:
        raise HTTPException(status_code=400, detail=f"Invalid plan_type. Must be one of: {', '.join(valid_plans)}")
    
    # Check if user has locked admin access
    await check_admin_access_locked(user_id)
    
    # Find user
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    now = datetime.now(timezone.utc)
    
    # Calculate subscription end based on plan
    if body.plan_type == "forever_free":
        status = "forever_free"
        current_period_end = None
        plan = "forever_free"
        # Forever free should not show the gifted banner — it's permanent, not time-limited
        subscription_data = {
            "status": status,
            "plan": plan,
            "plan_type": plan,
            "activated_at": now.isoformat(),
            "current_period_end": None,
            "updated_at": now.isoformat()
        }
    elif body.plan_type in ("trustee", "estate", "advisor"):
        status = "active"
        current_period_end = (now + timedelta(days=30)).isoformat()
        plan = body.plan_type
    elif body.plan_type == "monthly":
        status = "active"
        current_period_end = (now + timedelta(days=30)).isoformat()
        plan = "monthly"
    else:  # annual
        status = "active"
        current_period_end = (now + timedelta(days=365)).isoformat()
        plan = "annual"

    # Update or create subscription
    subscription = await db.subscriptions.find_one({"user_id": user_id})

    # Build subscription_data for non-forever_free plans (includes gifted fields)
    if body.plan_type != "forever_free":
        subscription_data = {
            "status": status,
            "plan": plan,
            "plan_type": plan,
            "activated_at": now.isoformat(),
            "current_period_end": current_period_end,
            "gift_end_date": current_period_end,
            "gifted": True,
            "gift_type": plan,
            "gift_reason": body.reason,
            "gifted_at": now.isoformat(),
            "updated_at": now.isoformat()
        }
    
    if subscription:
        await db.subscriptions.update_one(
            {"user_id": user_id},
            {"$set": subscription_data}
        )
    else:
        subscription_data.update({
            "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
            "user_id": user_id,
            "created_at": now.isoformat()
        })
        await db.subscriptions.insert_one(subscription_data)
    
    # Update user's subscription_status
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"subscription_status": status}}
    )
    
    await log_api_action(
        action="gift_subscription",
        details={
            "target_user_id": user_id,
            "plan_type": body.plan_type,
            "reason": body.reason,
            "current_period_end": current_period_end
        },
        user_id=user_id,
        ip_address=get_client_ip(request)
    )
    
    logger.info(f"API: Gifted {body.plan_type} subscription to {user['email']}")
    
    return {
        "success": True,
        "message": f"Gifted {body.plan_type} subscription",
        "user_id": user_id,
        "email": user.get("email"),
        "subscription": {
            "status": status,
            "plan": plan,
            "current_period_end": current_period_end
        }
    }


# ==================== AUDIT LOG ENDPOINT ====================

@router.get("/audit-log")
async def get_audit_log(
    request: Request,
    action: Optional[str] = Query(None, description="Filter by action type"),
    limit: int = Query(50, ge=1, le=100),
    skip: int = Query(0, ge=0),
    api_key: str = Depends(verify_api_key)
):
    """
    Get Admin API audit log.
    """
    query = {}
    if action:
        query["action"] = action
    
    logs = await db.admin_api_audit.find(
        query,
        {"_id": 0}
    ).sort("timestamp", -1).skip(skip).limit(limit).to_list(length=limit)
    
    total = await db.admin_api_audit.count_documents(query)
    
    return {
        "logs": logs,
        "total": total,
        "limit": limit,
        "skip": skip
    }


@router.post("/users/{user_id}/reset-onboarding")
async def reset_user_onboarding(
    user_id: str,
    api_key: str = Depends(verify_api_key)
):
    """
    Reset a user's onboarding checklist so it reappears on the dashboard.
    Sets checklist_dismissed to False and resets all step flags to False
    so auto-detection can re-evaluate based on actual data.
    """
    # Verify user exists
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Reset onboarding state — auto-detection will re-mark completed steps
    result = await db.user_onboarding.update_one(
        {"user_id": user_id},
        {"$set": {
            "formation_date_added": False,
            "ein_entered": False,
            "trust_doc_uploaded": False,
            "ein_doc_uploaded": False,
            "beneficiaries_added": False,
            "assets_added": False,
            "minutes_generated": False,
            "calendar_set": False,
            "checklist_dismissed": False,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }}
    )
    
    # If no onboarding record exists yet, create one
    if result.matched_count == 0:
        await db.user_onboarding.insert_one({
            "user_id": user_id,
            "formation_date_added": False,
            "ein_entered": False,
            "trust_doc_uploaded": False,
            "ein_doc_uploaded": False,
            "beneficiaries_added": False,
            "assets_added": False,
            "minutes_generated": False,
            "calendar_set": False,
            "checklist_dismissed": False,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        })
    
    await log_api_action("reset_onboarding", {"user_id": user_id}, user_id=user_id)
    
    return {
        "message": "Onboarding checklist reset successfully",
        "user_id": user_id,
        "note": "Auto-detection will re-mark completed steps on next dashboard load"
    }


@router.post("/users/{user_id}/grant-stats")
async def grant_stats_access(
    user_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key)
):
    """
    Grant stats access to a user.
    
    Sets is_stats_user: true and stats_granted_at on the user document.
    """
    # Check if user has locked admin access
    await check_admin_access_locked(user_id)
    
    # Verify user exists
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    now = datetime.now(timezone.utc)
    
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {
            "is_stats_user": True,
            "stats_granted_at": now.isoformat()
        }}
    )
    
    await log_api_action(
        action="grant_stats",
        details={"target_user_id": user_id},
        user_id=user_id,
        ip_address=get_client_ip(request)
    )
    
    logger.info(f"API: Granted stats access to {user['email']}")
    
    return {
        "success": True,
        "message": f"Stats access granted to {user.get('email')}",
        "user_id": user_id,
        "email": user.get("email"),
        "is_stats_user": True,
        "stats_granted_at": now.isoformat()
    }


# ==================== SUBSCRIPTION FIX ENDPOINT ====================

@router.post("/subscriptions/{user_id}/fix")
async def fix_subscription(
    user_id: str,
    request: Request,
    body: FixSubscriptionRequest,
    api_key: str = Depends(verify_api_key)
):
    """
    Fix a user's subscription fields to correct mismatches between Stripe and the DB.
    
    Accepts any combination of:
    - plan_type: e.g. "monthly", "annual", "forever_free"
    - stripe_subscription_id: Stripe subscription ID
    - stripe_customer_id: Stripe customer ID
    - status: subscription status
    - current_period_end: ISO date string
    """
    # Check if user has locked admin access
    await check_admin_access_locked(user_id)
    
    # Verify user exists
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    
    # Verify subscription exists
    subscription = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
    if not subscription:
        raise HTTPException(status_code=404, detail="Subscription not found for this user")
    
    # Build update set from non-None fields
    update_fields = body.dict(exclude_none=True)
    if not update_fields:
        raise HTTPException(status_code=400, detail="No fields provided to update")
    
    # Validate plan_type if provided
    if body.plan_type is not None:
        valid_plans = ["monthly", "annual", "forever_free", "trustee", "estate", "advisor"]
        if body.plan_type not in valid_plans:
            raise HTTPException(status_code=400, detail=f"Invalid plan_type. Must be one of: {', '.join(valid_plans)}")
    
    # Always update the timestamp
    update_fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    
    result = await db.subscriptions.update_one(
        {"user_id": user_id},
        {"$set": update_fields}
    )
    
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Subscription not found")
    
    # Fetch updated subscription to return
    updated_subscription = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
    
    await log_api_action(
        action="fix_subscription",
        details={
            "target_user_id": user_id,
            "updated_fields": list(body.dict(exclude_none=True).keys()),
            "before": {k: subscription.get(k) for k in body.dict(exclude_none=True).keys()},
            "after": {k: updated_subscription.get(k) for k in body.dict(exclude_none=True).keys()}
        },
        user_id=user_id,
        ip_address=get_client_ip(request)
    )
    
    logger.info(f"API: Fixed subscription for {user['email']}: {list(update_fields.keys())}")



# ==================== RENEWALS ENDPOINT ====================

# Product label map (mirrors people_service.py + legacy; include wingpoint variants).
# See RENEWALS-CARD-DESIGN.md for bucket/window/cancel rules.
_RENEWAL_PRODUCT_LABELS = {
    "trustee": "Trustee",
    "estate": "Estate",
    "advisor": "Advisor",
    "wingpoint": "WingPoint",
    "wingpoint_trustee": "WingPoint Trustee",
    "monthly": "Trustee (Legacy)",
    "annual": "Trustee (Legacy)",
}


async def _resolve_user_for_renewal(stripe_customer_id: str, stripe_subscription_id: str):
    """Resolve a user doc from Stripe customer id, then subscription id fallback.

    Returns (user_dict_or_none, subscription_dict_or_none).
    """
    if not stripe_customer_id and not stripe_subscription_id:
        return None, None
    if stripe_customer_id:
        user = await db.users.find_one({"stripe_customer_id": stripe_customer_id}, {"_id": 0})
        if user:
            sub = await db.subscriptions.find_one({"user_id": user.get("user_id")}, {"_id": 0})
            return user, sub
    if stripe_subscription_id:
        sub = await db.subscriptions.find_one({"stripe_subscription_id": stripe_subscription_id}, {"_id": 0})
        if sub:
            user = await db.users.find_one({"user_id": sub.get("user_id")}, {"_id": 0})
            return user, sub
    return None, None


def _iso_or_none(value):
    """Stripe timestamp (int) | datetime | ISO string | None -> ISO str | None."""
    if value is None:
        return None
    if isinstance(value, int):
        return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat()
        except ValueError:
            return value
    return None


def _days_until(target_iso: Optional[str], now: datetime) -> Optional[int]:
    """Days from now to target; negative means overdue. None-safe."""
    if not target_iso:
        return None
    try:
        dt = datetime.fromisoformat(target_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (dt - now).days
    except (ValueError, TypeError):
        return None


def _subscription_status_from_stripe(stripe_sub) -> str:
    """Return normalized status string from Stripe subscription object/dict."""
    if stripe_sub is None:
        return "unknown"
    if isinstance(stripe_sub, dict):
        return stripe_sub.get("status", "unknown")
    return getattr(stripe_sub, "status", "unknown") or "unknown"


def _stripe_sub_to_dict(stripe_sub):
    """Best-effort conversion of Stripe subscription object to plain dict.

    MUST return a dict or None — never the raw resource. Callers do
    `sub_dict.get(...)`, and stripe 17+ raises
    "AttributeError: 'get' is a dict method, but a Subscription is not a dict"
    instead of returning None. That took the whole renewals card down as a 500
    (6 occurrences, first seen 2026-11-23). Any future SDK that offers none of
    these converters degrades to an attribute-by-attribute copy rather than
    handing back an object the caller cannot use.
    """
    if stripe_sub is None:
        return None
    if isinstance(stripe_sub, dict):
        # Still goes through _deep_plain: a plain dict can hold nested Stripe
        # resources (e.g. {"items": <Subscription>}), and returning it raw would
        # leak those to callers exactly as the original bug did.
        return _deep_plain(stripe_sub)
    # Stripe SDK 9-16 exposes stripe.util; 17+ moved helpers to stripe._util and
    # added to_dict() on resources.
    for getter in (lambda: __import__("stripe._util", fromlist=["convert_to_dict"]).convert_to_dict(stripe_sub),
                   lambda: __import__("stripe.util", fromlist=["convert_to_dict"]).convert_to_dict(stripe_sub),
                   lambda: stripe_sub.to_dict()):
        try:
            converted = getter()
        except Exception:
            continue
        if isinstance(converted, dict):
            return converted
    # Last resort: the SDK offered no converter at all. Copy recursively, because a
    # SHALLOW copy is not enough — `items` would survive as a raw Stripe object and
    # `items.get("data")` raises the very same AttributeError one level deeper.
    # Two call sites read into items: _resolve_period_end_ts() and the plan_type /
    # billing_period derivation in _build_renewal_row(). An independent review
    # reproduced both AttributeErrors with a shallow copy before this was fixed.
    return _deep_plain(stripe_sub)


def _deep_plain(obj, _depth=0, _seen=None):
    """Convert a Stripe resource (or anything nested in one) into plain dicts/lists.

    Never returns a raw API resource, and never raises on a weird attribute — an
    unreadable field is simply omitted, because a partially-populated renewal row
    the member can see beats a 500 they cannot.

    `_seen` holds the ids on the CURRENT descent path, not every object ever
    visited. That distinction is load-bearing: Stripe routinely expands one object
    under two sibling keys (customer and customer_details are the same Customer), so
    a globally-shared seen-set silently dropped the second one — data loss in the
    exact function written to prevent it. Ids are removed on the way back up, so
    only a genuine cycle is cut, and a recycled id() from the GC cannot fake one.
    """
    # Cap is a safety valve, not a shaping tool. Stripe's deepest realistic
    # expansion (sub -> items -> data[] -> price -> product -> default_price ->
    # recurring -> interval) is depth 8, and a reviewer showed the old cap of 6
    # silently DROPPED product.default_price.recurring.interval. Cycles are cut by
    # the path set below, so this only exists to stop a pathological non-cyclic
    # structure from exhausting the C stack.
    if _depth > 24:
        return None
    if _seen is None:
        _seen = set()
    if obj is None or isinstance(obj, (str, bytes, int, float, bool)):
        return obj
    oid = id(obj)
    if oid in _seen:
        return None
    _seen.add(oid)
    try:
        return _deep_plain_body(obj, _depth, _seen)
    finally:
        _seen.discard(oid)


def _deep_plain_body(obj, _depth, _seen):
    if isinstance(obj, Mapping):
        out = {}
        try:
            # Unpack INSIDE the guard: a Mapping whose items() yields junk (3-tuples,
            # bare strings, a generator of ints) raises ValueError/TypeError on
            # unpacking, not on the call — an independent review reproduced exactly
            # that ValueError escaping to the caller. Fall back to keyed access.
            pairs = []
            for entry in obj.items():
                k, v = entry
                pairs.append((k, v))
        except Exception:
            pairs = [(k, _safe_get(obj, k)) for k in _safe_keys(obj)]
        for k, v in pairs:
            conv = _deep_plain(v, _depth + 1, _seen)
            if conv is not None or v is None:
                out[k] = conv
        return out

    if isinstance(obj, (list, tuple, set)):
        return [_deep_plain(v, _depth + 1, _seen) for v in obj]

    # A Stripe resource: it supports __getitem__/keys() but blocks .get().
    if hasattr(obj, "keys") and hasattr(obj, "__getitem__"):
        out = {}
        for k in _safe_keys(obj):
            raw = _safe_get(obj, k)
            conv = _deep_plain(raw, _depth + 1, _seen)
            if conv is not None or raw is None:
                out[k] = conv
        # Nothing readable at all -> None, so callers' `or {}` guard applies and a
        # blank row is not mistaken for a populated one.
        return out or None

    return None


def _safe_keys(obj):
    try:
        return [k for k in obj.keys() if isinstance(k, str)]
    except Exception:
        return []


def _safe_get(obj, key):
    try:
        return obj[key]
    except Exception:
        try:
            return getattr(obj, key)
        except Exception:
            return None


def _first_item_price_unit_amount(stripe_sub) -> Optional[int]:
    """Return the unit_amount cents from the first subscription item price."""
    sub_dict = _stripe_sub_to_dict(stripe_sub) or {}
    items = sub_dict.get("items") or getattr(stripe_sub, "items", None)
    if not items:
        return None
    data = items.get("data", []) if isinstance(items, dict) else getattr(items, "data", [])
    if not data:
        return None
    first = data[0]
    price = first.get("price") if isinstance(first, dict) else getattr(first, "price", None)
    if price is None:
        return None
    if isinstance(price, dict):
        return price.get("unit_amount")
    return getattr(price, "unit_amount", None)


async def _recent_renewal_event(user_id: str, now: datetime):
    """Look for a paid subscription_cycle transaction within the last 14 days.

    Returns dict {event, event_at, amount_cents} or None.
    """
    if not user_id:
        return None
    cutoff = now - timedelta(days=14)
    tx = await db.payment_transactions.find_one(
        {
            "user_id": user_id,
            "payment_status": "paid",
            "billing_reason": "subscription_cycle",
        },
        sort={"created_at": -1},
        projection={"_id": 0, "created_at": 1, "amount": 1},
    )
    if not tx:
        return None
    created_at = _iso_or_none(tx.get("created_at"))
    if not created_at:
        return None
    try:
        created_dt = datetime.fromisoformat(created_at)
        if created_dt.tzinfo is None:
            created_dt = created_dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if created_dt < cutoff:
        return None
    amount_dollars = tx.get("amount", 0) or 0
    try:
        amount_cents = int(round(float(amount_dollars) * 100))
    except (TypeError, ValueError):
        amount_cents = 0
    return {
        "event": "renewed",
        "event_at": created_at,
        "amount_cents": amount_cents,
    }


def _resolve_period_end_ts(sub_dict):
    """Period end from top-level if present; newer Stripe API versions (2025-03-31+)
    moved current_period_start/end to the subscription ITEM level. Fall back to items."""
    cpe = sub_dict.get("current_period_end")
    if cpe:
        return cpe
    for item in (sub_dict.get("items", {}) or {}).get("data", []) or []:
        if item.get("current_period_end"):
            return item["current_period_end"]
    return None


async def _build_renewal_row(stripe_sub, now: datetime):
    """Project a single Stripe subscription into a renewal row dict."""
    sub_dict = _stripe_sub_to_dict(stripe_sub) or {}
    customer_id = sub_dict.get("customer")
    subscription_id = sub_dict.get("id")

    # Resolve user via db.users stripe_customer_id, fallback db.subscriptions stripe_subscription_id
    user, db_sub = await _resolve_user_for_renewal(customer_id, subscription_id)

    status = _subscription_status_from_stripe(stripe_sub)
    trial_end_ts = sub_dict.get("trial_end")
    current_period_end_ts = _resolve_period_end_ts(sub_dict)
    cancel_at_period_end = sub_dict.get("cancel_at_period_end", False)

    if status == "trialing" and trial_end_ts:
        due_iso = _iso_or_none(trial_end_ts)
    else:
        due_iso = _iso_or_none(current_period_end_ts)

    days_until_due = _days_until(due_iso, now)

    plan_type = None
    billing_period = None
    if db_sub:
        plan_type = db_sub.get("plan_type")
        billing_period = db_sub.get("billing_period")

    # Derive from Stripe price metadata / nickname if DB missing
    if not plan_type or not billing_period:
        items = sub_dict.get("items", {}).get("data", [])
        if items:
            price = items[0].get("price", {})
            price_id = price.get("id")
            # Try reverse map from subscriptions router
            try:
                from routers.subscriptions import PRICE_ID_TO_PLAN
            except Exception:
                PRICE_ID_TO_PLAN = {}
            mapped = PRICE_ID_TO_PLAN.get(price_id)
            if mapped:
                plan_type = plan_type or mapped[0]
                billing_period = billing_period or mapped[1]
            else:
                nickname = (price.get("nickname") or "").lower()
                if "annual" in nickname:
                    billing_period = billing_period or "annual"
                elif "month" in nickname:
                    billing_period = billing_period or "monthly"
            # product name fallback
            product = price.get("product")
            if isinstance(product, dict):
                product_name = (product.get("name") or "").lower()
            elif isinstance(product, str):
                # Need product name; skip
                product_name = ""
            else:
                product_name = ""
            if product_name:
                if "wingpoint" in product_name:
                    if "trustee" in product_name:
                        plan_type = plan_type or "wingpoint_trustee"
                    else:
                        plan_type = plan_type or "wingpoint"
                elif "advisor" in product_name:
                    plan_type = plan_type or "advisor"
                elif "estate" in product_name:
                    plan_type = plan_type or "estate"
                elif "trustee" in product_name:
                    plan_type = plan_type or "trustee"

    if not plan_type and db_sub:
        plan_type = db_sub.get("plan", db_sub.get("plan_type"))

    plan_label = _RENEWAL_PRODUCT_LABELS.get(plan_type, plan_type)

    # Resolve identity
    user_id = user.get("user_id") if user else (db_sub.get("user_id") if db_sub else None)
    name = user.get("name") if user else None
    email = user.get("email") if user else None
    unresolved = False
    if not user:
        unresolved = True
        # Use Stripe customer email as identity fallback
        customer = sub_dict.get("customer_details") or {}
        if not customer:
            # customer field might be expanded object
            customer = sub_dict.get("customer")
            if isinstance(customer, str):
                customer = {}
            elif customer is None:
                customer = {}
        email = customer.get("email") if isinstance(customer, dict) else getattr(customer, "email", None)
        name = customer.get("name") if isinstance(customer, dict) else getattr(customer, "name", None)
        if not name:
            name = email or "Unknown"

    # Last event: prefer recent renewal transaction, else derive from status/cancellation.
    last_event = None
    last_event_at = None
    amount_cents = _first_item_price_unit_amount(stripe_sub)

    renewal_event = await _recent_renewal_event(user_id, now) if user_id else None
    if renewal_event:
        last_event = renewal_event["event"]
        last_event_at = renewal_event["event_at"]
        amount_cents = renewal_event["amount_cents"] if renewal_event["amount_cents"] else amount_cents
    elif cancel_at_period_end:
        last_event = "cancel_at_period_end"
        # event_at is when cancellation was scheduled (status update time is close enough)
        last_event_at = _iso_or_none(sub_dict.get("canceled_at") or current_period_end_ts)
    elif status == "past_due":
        last_event = "past_due"
        last_event_at = _iso_or_none(sub_dict.get("status_updated_at") or current_period_end_ts)
    elif status == "trialing":
        last_event = "trials_soon"
        last_event_at = due_iso
    elif status == "active":
        last_event = "renews_soon"
        last_event_at = due_iso

    return {
        "user_id": user_id,
        "name": name,
        "email": email,
        "plan_type": plan_type,
        "plan_label": plan_label,
        "billing_period": billing_period,
        "status": status,
        "current_period_end": _iso_or_none(current_period_end_ts),
        "cancel_at_period_end": bool(cancel_at_period_end),
        "days_until_due": days_until_due,
        "last_event": last_event,
        "last_event_at": last_event_at,
        "amount_cents": amount_cents,
        "unresolved": unresolved,
    }


async def _list_renewal_rows(now: datetime):
    """Core projection + bucket logic for the renewals card.

    Returns (rows, beyond_window_count, error_string_or_none).
    """
    rows = []
    beyond_window_count = 0
    try:
        stripe_subs = stripe.Subscription.list(
            limit=100,
            expand=["data.customer"],
        )
    except Exception as exc:
        logger.error("Stripe Subscription.list failed for renewals endpoint: %s", exc)
        return [], 0, f"stripe error: {exc}"

    window_end = now + timedelta(days=14)

    for stripe_sub in stripe_subs.auto_paging_iter():
        row = await _build_renewal_row(stripe_sub, now)

        plan_type = row.get("plan_type") or ""
        status = row.get("status") or ""
        lower_plan = plan_type.lower()
        # Exclusion: free / forever_free / gifted / legacy? Contract says legacy excluded,
        # but people_service legacy means old monthly/annual price keys; here we exclude
        # explicit free/forever_free/gifted. Legacy paid plans ARE renewal-relevant.
        if lower_plan in ("free", "forever_free", "none"):
            continue
        if status == "canceled":
            continue

        # Check db gifted flag if we can
        if row.get("user_id"):
            db_sub = await db.subscriptions.find_one(
                {"user_id": row["user_id"]},
                {"_id": 0, "gifted": 1}
            )
            if db_sub and db_sub.get("gifted"):
                continue

        due_iso = row.get("current_period_end")
        if status == "trialing":
            # trialing rows key on trial_end_date (already set into current_period_end field)
            due_iso = row.get("current_period_end")
        if not due_iso and status not in ("past_due",):
            continue

        try:
            due_dt = datetime.fromisoformat(due_iso.replace("Z", "+00:00")) if due_iso else None
        except (ValueError, AttributeError):
            due_dt = None

        include = False
        if status == "past_due":
            include = True  # always include regardless of window
        elif row.get("cancel_at_period_end"):
            # include ONLY if period_end within window
            if due_dt and now <= due_dt <= window_end:
                include = True
        elif due_dt and now <= due_dt <= window_end:
            include = True

        # Renewed rows from payment_transactions within last 14 days are included
        # as rows regardless of period_end. _build_renewal_row already sets last_event='renewed'.
        if row.get("last_event") == "renewed":
            include = True

        if include:
            rows.append(row)
        else:
            # paid-active subs whose period_end > +14d count as beyond_window
            if status == "active" and not row.get("cancel_at_period_end"):
                beyond_window_count += 1

    # Sort: past_due first (most overdue), then active/trialing by due date, then renewed recent first
    def sort_key(r):
        status = r.get("status") or ""
        last_event = r.get("last_event") or ""
        days = r.get("days_until_due")
        if days is None:
            days = 9999
        # past_due first
        group = 0 if status == "past_due" else (1 if last_event == "renewed" else 2)
        return (group, days if status == "past_due" else -days if last_event == "renewed" else days)

    rows.sort(key=sort_key)
    return rows, beyond_window_count, None


@router.get("/subscriptions/renewals")
async def get_subscriptions_renewals(
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Return subscription renewal/past-due triage rows for the admin overview card.

    See RENEWALS-CARD-DESIGN.md for data contract, bucket semantics and freshness.
    """
    now = datetime.now(timezone.utc)
    rows, beyond_window_count, error = await _list_renewal_rows(now)

    await log_api_action(
        action="get_subscriptions_renewals",
        details={
            "row_count": len(rows),
            "beyond_window_count": beyond_window_count,
            "error": error,
        },
        ip_address=get_client_ip(request),
    )

    return {
        "as_of": now.isoformat(),
        "source": "stripe",
        "rows": rows,
        "beyond_window_count": beyond_window_count,
        "error": error,
    }


# ==================== LEAD ENRICHMENT ====================


@router.post("/leads/{lead_id}/enrich")
async def enrich_lead(
    lead_id: str,
    body: dict,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Enrich a lead with course progress, booked_call, stage, etc."""
    lead = await db.leads.find_one({"lead_id": lead_id})
    if not lead:
        raise HTTPException(status_code=404, detail="Lead not found")

    update_fields = {}
    now = datetime.now(timezone.utc)

    if "lessons_watched" in body:
        update_fields["lessons_watched"] = body["lessons_watched"]
    if "booked_call" in body:
        update_fields["booked_call"] = body["booked_call"]
    if "booked_call_at" in body:
        update_fields["booked_call_at"] = body["booked_call_at"]
    if "last_login" in body:
        update_fields["last_login"] = body["last_login"]
    if "stage" in body:
        update_fields["stage"] = body["stage"]
    if "score" in body:
        update_fields["score"] = body["score"]
    if "notes" in body:
        update_fields["notes"] = body["notes"]

    if update_fields:
        update_fields["updated_at"] = now.isoformat()
        await db.leads.update_one({"lead_id": lead_id}, {"$set": update_fields})

    # Add activity log entries if provided.
    # Accept both a single activity dict (legacy) and a list of activity entries
    # — a list previously crashed here with AttributeError: 'list' has no get().
    if body.get("activity"):
        activities = body["activity"]
        if not isinstance(activities, list):
            activities = [activities]
        for act in activities:
            if not isinstance(act, dict):
                continue
            await db.lead_activities.insert_one({
                "activity_id": f"act_{uuid.uuid4().hex[:12]}",
                "lead_id": lead_id,
                "action_type": act.get("type", "system"),
                "content": act.get("content", ""),
                "created_at": act.get("created_at", now.isoformat()),
            })

    await log_api_action(
        action="enrich_lead",
        details={"lead_id": lead_id, "updated_fields": list(update_fields.keys())},
        ip_address=get_client_ip(request),
    )

    logger.info(f"API: Enriched lead {lead_id}: {list(update_fields.keys())}")
    return {"success": True, "lead_id": lead_id, "updated_fields": list(update_fields.keys())}


# ==================== ADMIN PASSWORD RESET ====================


@router.post("/users/{user_id}/reset-password")
async def reset_admin_password(
    user_id: str,
    body: dict,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Reset a user's password. Requires admin API key."""
    import bcrypt

    # Check if target user has locked admin access
    await check_admin_access_locked(user_id)

    new_password = body.get("password")
    if not new_password or len(new_password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters")

    hashed = bcrypt.hashpw(new_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    result = await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"password_hash": hashed}}
    )

    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="User not found")

    await log_api_action(
        action="reset_password",
        details={"target_user_id": user_id},
        ip_address=get_client_ip(request),
    )

    logger.info(f"API: Password reset for user {user_id}")
    return {"success": True, "message": "Password reset successfully"}


@router.delete("/users/{user_id}/vault/documents/{doc_id}")
async def admin_delete_vault_document(
    user_id: str,
    doc_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Delete a vault document by doc_id. Requires admin API key."""
    doc = await db.vault_documents.find_one({"doc_id": doc_id, "user_id": user_id})
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    await db.vault_documents.delete_one({"doc_id": doc_id, "user_id": user_id})

    await log_api_action(
        action="admin_delete_vault_document",
        details={"target_user_id": user_id, "doc_id": doc_id, "title": doc.get("title", "")},
        ip_address=get_client_ip(request),
    )

    logger.info(f"API: Admin deleted vault document {doc_id} for user {user_id}")
    return {"success": True, "message": "Document deleted", "doc_id": doc_id}


@router.delete("/users/{user_id}")
async def admin_delete_user(
    user_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """
    Permanently delete a user and all associated data.
    Cancels Stripe subscription if present. Cannot delete admin accounts.
    """
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.get("is_admin") or user.get("email", "").lower() == "contact@trustoffice.app":
        raise HTTPException(status_code=400, detail="Cannot delete admin accounts")

    email = user.get("email", "unknown")

    # Cancel Stripe subscription if present
    sub = await db.subscriptions.find_one({"user_id": user_id})
    if sub and sub.get("stripe_subscription_id"):
        try:
            import stripe
            stripe.Subscription.modify(sub["stripe_subscription_id"], cancel_at_period_end=True)
            logger.info(f"Cancelled Stripe subscription {sub['stripe_subscription_id']} for deleted user {user_id}")
        except Exception as e:
            logger.warning(f"Failed to cancel Stripe subscription for user {user_id}: {e}")

    # Delete all user data across collections
    collections_to_clean = [
        "trusts", "entities", "entity_relationships", "minutes_records",
        "minutes_templates", "distribution_records", "compensation_plans",
        "compensation_payments", "governance_tasks", "schedule_a_items",
        "trust_units_settings", "trust_unit_certificates", "trust_unit_transfers",
        "benevolence_records", "health_score_snapshots", "user_onboarding",
        "user_preferences", "notification_preferences", "subscriptions",
        "user_sessions", "password_resets", "referral_codes",
        "ai_usage_tracking", "ai_suggestion_cache", "vault_documents",
        "transactions", "banking_accounts", "alerts",
    ]

    deleted_counts = {}
    for collection in collections_to_clean:
        result = await db[collection].delete_many({"user_id": user_id})
        if result.deleted_count > 0:
            deleted_counts[collection] = result.deleted_count

    # Clean up referral tracking
    await db.referral_tracking.delete_many({"referee_user_id": user_id})

    # Delete the user
    await db.users.delete_one({"user_id": user_id})

    await log_api_action(
        action="admin_delete_user",
        details={"target_user_id": user_id, "target_email": email, "deleted_records": deleted_counts},
        ip_address=get_client_ip(request),
    )

    logger.info(f"API: Admin deleted user {email} (user_id: {user_id})")
    return {"success": True, "message": f"User {email} deleted", "deleted_records": deleted_counts}


@router.post("/users/bulk-delete")
async def admin_bulk_delete_users(
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """
    Bulk delete users by user_id. Skips admin accounts. Returns per-user results.
    """
    from pydantic import BaseModel as _BM

    class BulkRequest(_BM):
        user_ids: List[str]

    try:
        body = await request.json()
        bulk = BulkRequest(**body)
    except Exception:
        raise HTTPException(status_code=422, detail="Request body must be JSON with 'user_ids' list")

    results = []
    for uid in bulk.user_ids:
        try:
            result = await admin_delete_user(uid, request, api_key)
            results.append({"user_id": uid, "success": True, "message": result["message"]})
        except HTTPException as e:
            results.append({"user_id": uid, "success": False, "error": e.detail})
        except Exception as e:
            results.append({"user_id": uid, "success": False, "error": str(e)})

    await log_api_action(
        action="admin_bulk_delete_users",
        details={"count": len(bulk.user_ids), "results": results},
        ip_address=get_client_ip(request),
    )

    return {"results": results}


# ==================== TRUST MANAGEMENT ====================


@router.get("/users/{user_id}/trusts")
async def get_user_trusts(
    user_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Get all trusts for a specific user with full details."""
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    trusts = await db.trusts.find({"user_id": user_id}, {"_id": 0}).to_list(100)

    await log_api_action(
        action="get_user_trusts",
        details={"target_user_id": user_id},
        ip_address=get_client_ip(request),
    )

    return {
        "user_id": user_id,
        "email": user.get("email"),
        "name": user.get("name"),
        "trust_count": len(trusts),
        "trusts": trusts,
    }


@router.post("/users/{user_id}/purge-demo-data")
async def purge_user_demo_data(
    user_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Remove all demo (is_demo: True) data from a user's account.

    Admin remediation for accounts where demo trusts coexist with real trusts
    (e.g. accounts provisioned via external flows before auto-cleanup existed).
    Real trusts and user-created data are never touched.
    """
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    from services.demo_cleanup import purge_demo_data_for_user
    deleted_counts = await purge_demo_data_for_user(user_id)
    total_deleted = sum(deleted_counts.values())

    await log_api_action(
        action="purge_demo_data",
        details={"target_user_id": user_id, "total_deleted": total_deleted, "deleted_counts": deleted_counts},
        ip_address=get_client_ip(request),
    )

    logger.info(f"API: Purged demo data for user {user_id} ({total_deleted} records)")

    return {
        "user_id": user_id,
        "email": user.get("email"),
        "total_deleted": total_deleted,
        "deleted_counts": deleted_counts,
        "message": f"Removed {total_deleted} demo records",
    }


@router.post("/users/{user_id}/trusts")
async def create_user_trust(
    user_id: str,
    body: dict,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Create a trust for a user via admin API."""
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if not body.get("name"):
        raise HTTPException(status_code=400, detail="Trust name is required")

    trust_id = f"trust_{uuid.uuid4().hex[:12]}"
    jurisdiction = body.get("jurisdiction", "")
    state_code = body.get("state_code", "")

    if jurisdiction and len(jurisdiction) == 2 and jurisdiction.isalpha() and not state_code:
        state_code = jurisdiction.upper()
    if state_code and not jurisdiction:
        jurisdiction = state_code.upper()

    trust_doc = {
        "trust_id": trust_id,
        "user_id": user_id,
        "name": body["name"],
        "trust_type": body.get("trust_type", "family"),
        "jurisdiction": jurisdiction,
        "role": body.get("role", "Trustee"),
        "start_date": body.get("start_date"),
        "trustees": body.get("trustees"),
        "authority_clause": body.get("authority_clause"),
        "ein": body.get("ein"),
        "state_code": state_code,
        "tax_year_end_month": body.get("tax_year_end_month"),
        "tax_year_end_day": body.get("tax_year_end_day"),
        "is_fiscal_year": body.get("tax_year_end_month") is not None and body.get("tax_year_end_day") is not None and (body.get("tax_year_end_month") != 12 or body.get("tax_year_end_day") != 31),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    await db.trusts.insert_one(trust_doc)

    try:
        from services.demo_cleanup import cleanup_demo_on_first_real_trust
        await cleanup_demo_on_first_real_trust(user_id, trust_id)
    except Exception:
        logger.warning(f"Admin API: demo data cleanup failed for user {user_id}", exc_info=True)

    await log_api_action(
        action="create_trust",
        details={"target_user_id": user_id, "trust_id": trust_id, "trust_name": body["name"]},
        ip_address=get_client_ip(request),
    )

    logger.info(f"API: Created trust {trust_id} ({body['name']}) for user {user_id}")
    return {"trust_id": trust_id, "message": "Trust created successfully", "trust": trust_doc}


# ==================== VAULT DOCUMENT UPLOAD ====================


@router.post("/users/{user_id}/trusts/{trust_id}/vault/upload")
async def upload_vault_document(
    user_id: str,
    trust_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """Upload a document to a user's trust vault via admin API. Multipart form: file, title, category, description, date."""
    import uuid as _uuid

    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found for this user")

    form = await request.form()
    upload_file = form.get("file")
    title = form.get("title", "Untitled Document")
    category = form.get("category", "other")
    description = form.get("description", "")
    date_str = form.get("date")

    if not upload_file or not hasattr(upload_file, "read"):
        raise HTTPException(status_code=400, detail="No file provided. Use multipart form data with 'file' field.")

    content = await upload_file.read()
    if len(content) > 16 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large. Maximum 16MB.")

    VALID_CATEGORIES = {
        "trust_instrument", "amendment", "schedule_a", "minutes",
        "tax_return", "k1", "ein_letter", "financial_statement",
        "appraisal", "notice", "insurance", "deed", "bank_statement",
        "legal_opinion", "court_order", "other",
    }
    if category not in VALID_CATEGORIES:
        category = "other"

    content_type = upload_file.content_type or "application/octet-stream"
    ext_map = {
        "application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png",
        "image/gif": "gif", "image/webp": "webp", "image/tiff": "tiff",
        "application/msword": "doc", "text/plain": "txt",
    }
    ext = ext_map.get(content_type, "bin")

    doc_id = f"doc_{_uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()

    record = {
        "doc_id": doc_id,
        "trust_id": trust_id,
        "user_id": user_id,
        "title": title,
        "category": category,
        "date": date_str,
        "description": description,
        "file_name": upload_file.filename,
        "file_size": len(content),
        "file_content": content,
        "content_type": content_type,
        "file_extension": ext,
        "tags": [],
        "created_at": now,
        "updated_at": now,
    }

    await db.vault_documents.insert_one(record)

    await log_api_action(
        action="upload_vault_document",
        details={"target_user_id": user_id, "trust_id": trust_id, "doc_id": doc_id, "title": title, "category": category},
        ip_address=get_client_ip(request),
    )

    logger.info(f"API: Uploaded vault document {doc_id} ({title}) for trust {trust_id}")
    return {
        "doc_id": doc_id,
        "trust_id": trust_id,
        "title": title,
        "category": category,
        "file_name": upload_file.filename,
        "file_size": len(content),
        "message": "Document uploaded to vault successfully",
    }

@router.get("/users/{user_id}/trusts/{trust_id}/vault/documents")
async def admin_list_vault_documents(
    user_id: str,
    trust_id: str,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    """
    List a user's vault documents for one trust (admin API). Excludes file_content.
    Support use: verify which documents a client can actually download.
    """
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 0})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    await check_admin_access_locked(user_id)

    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found for this user")

    docs = await db.vault_documents.find(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "file_content": 0},
    ).sort("created_at", -1).to_list(length=500)

    await log_api_action(
        action="list_vault_documents",
        details={"target_user_id": user_id, "trust_id": trust_id, "count": len(docs)},
        ip_address=get_client_ip(request),
    )

    return {"trust_id": trust_id, "user_id": user_id, "count": len(docs), "documents": docs}
