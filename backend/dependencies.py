# Shared dependencies and helper functions
from fastapi import HTTPException, Request, Depends
from fastapi.security import HTTPBearer
from datetime import datetime, timezone, timedelta
from typing import Optional
from pydantic import BaseModel, field_validator
import jwt
import bcrypt
import os
import uuid
import secrets
import logging

from database import db
from models import PartyLevel, PartyGrant, TrustParty

logger = logging.getLogger(__name__)

# JWT Config
JWT_SECRET = os.environ.get('JWT_SECRET')
if not JWT_SECRET:
    raise RuntimeError("JWT_SECRET environment variable is required — app will not start without it")
JWT_ALGORITHM = "HS256"
JWT_EXPIRATION_HOURS = 24 * 7  # 7 days — retained for backward compatibility (admin impersonation/etc.)
ACCESS_TOKEN_EXPIRATION_MINUTES = 30  # Session-hardening: short-lived access tokens
REFRESH_TOKEN_EXPIRATION_DAYS = 30    # Refresh-token lifetime
REFRESH_TOKEN_LENGTH = 48            # secrets.token_urlsafe(48) -> opaque random string
# Grace window for presenting a JUST-rotated refresh token. Multiple open tabs
# share one refresh cookie; when several expire together they race the single-use
# rotation and the losers would otherwise trigger reuse detection (revoke ALL),
# i.e. a guaranteed mass logout. Legit overlap happens within seconds, so 60s of
# re-presenting the previous link in the chain is safe: a real attacker replaying
# a stolen token is not bounded to a 60s window. (2026-09-15 — 30-min kickout fix.)
REFRESH_ROTATION_GRACE_SECONDS = 60

TRIAL_DAYS = 14  # Legacy — existing trial users still have this period. New signups go straight to paid.

# Forever free accounts - these emails get unlimited access without payment
FOREVER_FREE_EMAILS = {
    "admin@wingpointtrusts.com",
    "contact@trustoffice.app",
    "jeff@socialize.video",
}

security = HTTPBearer(auto_error=False)

# Paths that don't require active subscription (allow full access)
SUBSCRIPTION_EXEMPT_PATHS = {
    "/api/auth/register",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/session",
    "/api/auth/me",
    "/api/auth/forgot-password",
    "/api/auth/reset-password",
    "/api/auth/verify-reset-token",
    "/api/subscription",
    "/api/subscription/create-checkout",
    "/api/subscription/verify-payment",
    "/api/subscription/create-portal",
    "/api/subscription/cancel",
    "/api/subscription/reactivate",
    "/api/subscription/upgrade",
    "/api/subscription/change-plan-preview",
    "/api/stripe/webhook",
    "/api/categories",
}

# Read-only error message for expired subscriptions
READ_ONLY_ERROR_MESSAGE = "Your subscription is inactive. Please subscribe to create, update, or delete data."
READ_ONLY_ERROR_CODE = 403

# Premium feature error message
PREMIUM_FEATURE_ERROR_MESSAGE = "This feature requires a paid subscription. Please subscribe or renew to access."
PREMIUM_FEATURE_ERROR_CODE = 402


# ==================== SUBSCRIPTION STATE ====================

class SubscriptionState(BaseModel):
    """Normalized subscription state object for consistent access across modules"""
    user_id: str
    subscription_id: Optional[str] = None
    plan_type: str  # "trustee", "estate", "advisor", "free", "forever_free", legacy: "monthly", "annual"
    status: str  # "trialing", "active", "past_due", "canceled", "expired"
    billing_period: Optional[str] = None  # "monthly" | "annual" (new tiers)
    legacy_trust_limit: Optional[int] = None  # for grandfathered users
    is_legacy_price: Optional[bool] = None  # holds a pre-restructure price object (legacy rate locked)
    price_amount: Optional[float] = None  # exact legacy amount the price bills at
    trial_start_date: Optional[str] = None
    trial_end_date: Optional[str] = None
    trial_days_remaining: Optional[int] = None
    is_trial: bool = False
    is_active: bool = False
    is_read_only: bool = True  # Default to read-only for safety
    is_gifted: bool = False  # Whether this is an admin-gifted account
    gift_type: Optional[str] = None  # "14day", "monthly", "annual"
    gift_days_remaining: Optional[int] = None  # Days left on gift
    stripe_customer_id: Optional[str] = None
    stripe_subscription_id: Optional[str] = None
    current_period_end: Optional[str] = None
    cancel_at_period_end: Optional[bool] = None

    @field_validator("current_period_end", mode="before")
    @classmethod
    def _coerce_period_end(cls, v):
        # Mongo may hold this as a native datetime (legacy writers); coerce to
        # an ISO string so SubscriptionState validation never 500s.
        if isinstance(v, datetime):
            return v.isoformat()
        return v


PRIMARY_ADMIN_EMAIL = "contact@trustoffice.app"


def _parse_iso_datetime(date_str: Optional[str]) -> Optional[datetime]:
    """Parse an ISO date string into a timezone-aware datetime, or None on failure."""
    if not date_str:
        return None
    try:
        dt = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (ValueError, TypeError, AttributeError):
        return None


def _resolve_effective_plan_type(sub: dict, is_forever_free: bool) -> str:
    """Map legacy/trial/free plan types based on forever-free eligibility.

    is_forever_free is an ELIGIBILITY fact (a forever-free email, an admin, or a
    forever_free plan). A user with no billing record gets a placeholder row with
    plan_type="none" (see _ensure_subscription_exists); the previous version
    returned "none" for those users, silently discarding the grant. Reproduced
    2026-12-30: an admin whose row was "none"/"expired" was refused every GET with
    403, because the admin/forever-free check above had already decided true and
    then been thrown away here.

    Eligibility must NOT override a live paid plan (Sonnet review, defect M4). An
    earlier version returned "forever_free" before ever reading plan_type, so an
    admin or forever-free email holding trustee/estate/advisor would have silently
    dropped to the forever-free tier and lost paid entitlements and billing
    controls. The parent commit kept the paid plan; this preserves that. So the
    grant only replaces the placeholder values a user cannot actually be billed
    for — "none", "expired", or nothing at all.
    """
    raw_plan = sub.get("plan_type")
    if raw_plan in ("trial", "forever_free", "free"):
        # Legacy/trial labels: the grant decides, exactly as before.
        return "forever_free" if is_forever_free else "free"
    if is_forever_free and raw_plan in (None, "", "none", "expired", "canceled"):
        # The placeholder case this fix exists for — no live plan to protect. A
        # canceled plan is not a live entitlement, so eligibility still wins.
        return "forever_free"
    return raw_plan or "trial"


async def _ensure_subscription_exists(user_id: str, now: datetime) -> dict:
    """Fetch subscription for user, creating a 'none' placeholder if missing.
    
    Race-safe: if two concurrent requests both see no subscription and both
    try to insert, catch the E11000 duplicate key error and re-fetch.
    """
    sub = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
    if not sub:
        sub = {
            "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
            "user_id": user_id,
            "plan_type": "none",
            "status": "expired",
            "trial_start_date": None,
            "trial_end_date": None,
            "stripe_customer_id": None,
            "stripe_subscription_id": None,
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "notes": "No free plan — user must subscribe for access"
        }
        try:
            await db.subscriptions.insert_one(sub)
        except Exception as e:
            # E11000 duplicate key — another concurrent request already inserted.
            # Re-fetch the existing doc instead of crashing.
            logger.warning("Subscription insert race for user=%s: %s — re-fetching", user_id, e)
            sub = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
            if not sub:
                # Should never happen, but don't crash
                logger.error("Subscription re-fetch returned None for user=%s after duplicate key", user_id)
                sub = {"user_id": user_id, "plan_type": "none", "status": "expired"}
    return sub


def _build_forever_free_state(user_id: str, sub: dict) -> SubscriptionState:
    """Build SubscriptionState for a forever-free user."""
    return SubscriptionState(
        user_id=user_id,
        subscription_id=sub.get("subscription_id"),
        plan_type="forever_free",
        status="active",
        trial_start_date=None,
        trial_end_date=None,
        trial_days_remaining=None,
        is_trial=False,
        is_active=True,
        is_read_only=False,
        stripe_customer_id=None,
        stripe_subscription_id=None,
        current_period_end=None,
        cancel_at_period_end=None,
    )


def _apply_gift_fields_to_free_state(state: SubscriptionState, sub: dict, now: datetime):
    """Apply gifted fields and expiration checks to a free-plan state (in-place).

    A gifted free user (sub['gifted'] truthy) has FULL write access while the
    gift is active, and drops to read-only once it expires. Non-gifted free
    users stay read-only (set by _build_free_state).
    """
    if not sub.get("gifted"):
        return

    state.is_gifted = True
    state.gift_type = sub.get("gift_type", "14day")

    gift_end = sub.get("gift_end_date")
    if gift_end:
        end = _parse_iso_datetime(gift_end)
        if end:
            state.gift_days_remaining = max(0, (end - now).days)
            if end < now:
                # Gift expired -> read-only
                state.status = "expired"
                state.is_active = False
                state.is_read_only = True
                state.is_trial = False
            else:
                # Active gift -> full write access
                state.is_active = True
                state.is_read_only = False
                state.is_trial = False
    elif sub.get("trial_end_date"):
        end = _parse_iso_datetime(sub["trial_end_date"])
        if end:
            state.gift_days_remaining = max(0, (end - now).days)
            if end >= now:
                # Active gift (trial-based) -> full write access
                state.is_active = True
                state.is_read_only = False
                state.is_trial = False
            else:
                state.status = "expired"
                state.is_active = False
                state.is_read_only = True
                state.is_trial = False


def _build_free_state(user_id: str, sub: dict, now: datetime) -> SubscriptionState:
    """Build SubscriptionState for a free-plan user, including gift handling.

    FREE users (non-gifted) are READ-ONLY: they can view their own data but
    cannot do write work. Gifted users get full write access while their gift
    is active (handled in _apply_gift_fields_to_free_state).
    """
    state = SubscriptionState(
        user_id=user_id,
        subscription_id=sub.get("subscription_id"),
        plan_type="free",
        status="active",
        trial_start_date=sub.get("trial_start_date"),
        trial_end_date=sub.get("trial_end_date"),
        trial_days_remaining=None,
        is_trial=True,
        is_active=True,
        is_read_only=True,
        stripe_customer_id=sub.get("stripe_customer_id"),
        stripe_subscription_id=sub.get("stripe_subscription_id"),
        current_period_end=sub.get("current_period_end"),
        cancel_at_period_end=sub.get("cancel_at_period_end"),
    )
    _apply_gift_fields_to_free_state(state, sub, now)
    return state


def _apply_active_status(state: SubscriptionState):
    """Mark state as active paid subscription."""
    state.is_active = True
    state.is_read_only = False
    state.is_trial = False
    state.trial_days_remaining = None


def _apply_trial_status(state: SubscriptionState, sub: dict, now: datetime):
    """Apply trialing status with trial-end validation."""
    trial_end = _parse_iso_datetime(sub.get("trial_end_date"))
    if not trial_end:
        state.is_active = False
        state.is_read_only = True
        state.trial_days_remaining = 0
        return

    days_remaining = (trial_end - now).days
    state.trial_days_remaining = max(0, days_remaining)
    state.is_trial = True

    if trial_end >= now:
        state.is_active = True
        state.is_read_only = False
    else:
        state.status = "expired"
        state.is_active = False
        state.is_read_only = True


def _apply_inactive_status(state: SubscriptionState):
    """Mark state as inactive (canceled, expired, past_due, or unknown)."""
    state.is_active = False
    state.is_read_only = True
    state.is_trial = False


def _apply_gifted_override(state: SubscriptionState, sub: dict, now: datetime):
    """Apply gifted display fields and expiry check for paid plans (in-place)."""
    if not sub.get("gifted") or state.is_gifted:
        return

    state.is_gifted = True
    state.gift_type = sub.get("gift_type", "14day")

    gift_end = _parse_iso_datetime(sub.get("gift_end_date"))
    if not gift_end:
        state.gift_days_remaining = None
        return

    state.gift_days_remaining = max(0, (gift_end - now).days)

    # A gift is not a paid subscription. Only a real Stripe subscription
    # preserves access after the gift window ends.
    has_active_paid_sub = bool(sub.get("stripe_subscription_id"))
    if gift_end < now and not has_active_paid_sub:
        state.status = "expired"
        state.is_active = False
        state.is_read_only = True
        state.is_trial = False


_STATUS_HANDLERS = {
    "active": _apply_active_status,
    "trialing": _apply_trial_status,
}


def _apply_status(state: SubscriptionState, sub: dict, now: datetime):
    """Apply the correct status handler based on subscription status."""
    # .get, not ["status"]: a subscription document missing the key must degrade
    # to INACTIVE, not raise KeyError and 500 every entitlement-dependent route.
    # All current writers set it; this is the guard for the next one that forgets.
    status = sub.get("status")
    handler = _STATUS_HANDLERS.get(status)
    if handler:
        if status == "trialing":
            handler(state, sub, now)
        else:
            handler(state)
    else:
        _apply_inactive_status(state)


def _build_paid_state(user_id: str, sub: dict, now: datetime) -> SubscriptionState:
    """Build SubscriptionState for a paid/trial subscription with status-based logic."""
    state = SubscriptionState(
        user_id=user_id,
        subscription_id=sub.get("subscription_id"),
        plan_type=sub.get("plan_type", "trial"),
        status=sub.get("status", "trialing"),
        billing_period=sub.get("billing_period"),
        legacy_trust_limit=sub.get("legacy_trust_limit"),
        trial_start_date=sub.get("trial_start_date"),
        trial_end_date=sub.get("trial_end_date"),
        stripe_customer_id=sub.get("stripe_customer_id"),
        stripe_subscription_id=sub.get("stripe_subscription_id"),
        current_period_end=sub.get("current_period_end"),
        cancel_at_period_end=sub.get("cancel_at_period_end"),
    )

    _apply_status(state, sub, now)
    _apply_gifted_override(state, sub, now)
    return state


async def get_subscription_state(user_id: str) -> SubscriptionState:
    """
    Get normalized subscription state for a user.
    Returns a consistent SubscriptionState object with all computed fields.
    This is the single source of truth for subscription status across all modules.
    """
    now = datetime.now(timezone.utc)

    # Check if user has a forever free account or is an admin
    user = await db.users.find_one({"user_id": user_id}, {"_id": 0, "email": 1, "is_admin": 1})
    user_email = user.get("email", "").lower() if user else ""
    is_admin = user.get("is_admin", False) if user else False

    is_primary_admin = user_email == PRIMARY_ADMIN_EMAIL

    sub = await _ensure_subscription_exists(user_id, now)
    sub_plan_is_forever_free = sub.get("plan_type") == "forever_free"
    is_forever_free = user_email in FOREVER_FREE_EMAILS or is_admin or is_primary_admin or sub_plan_is_forever_free
    effective_plan_type = _resolve_effective_plan_type(sub, is_forever_free)

    if effective_plan_type == "forever_free":
        return _build_forever_free_state(user_id, sub)

    if effective_plan_type == "free":
        return _build_free_state(user_id, sub, now)

    return _build_paid_state(user_id, sub, now)




# ==================== FEATURE GATING ====================

class Feature:
    """Feature flags for premium gating"""
    # Core features - available to all (trial + paid)
    MINUTES_BASIC = "minutes_basic"
    DISTRIBUTIONS_BASIC = "distributions_basic"
    GOVERNANCE_BASIC = "governance_basic"
    SINGLE_TRUST = "single_trust"
    
    # Premium features - paid only
    PDF_NO_WATERMARK = "pdf_no_watermark"
    CSV_EXPORT = "csv_export"
    MULTIPLE_TRUSTS = "multiple_trusts"
    BENEVOLENCE_MODE = "benevolence_mode"
    BENEFICIARY_DASHBOARD = "beneficiary_dashboard"
    TRUST_UNITS = "trust_units"
    GOVERNANCE_HISTORY = "governance_history"
    ADVANCED_TEMPLATES = "advanced_templates"
    
    # Advisor-tier features (Phase 2 sprint, not yet built)
    # CLIENT_VIEW ("client_view") RETIRED 2026-09-23 per TRUST-PARTY-ACCESS-DESIGN §6:
    # dead flag removed; advisor read access is enforced through trust-party
    # grants (level=viewer) behind TOGGLE_TRUST_PARTIES instead.
    # CLIENT_ACCESS Grants re-introduced 2026-10-14 (Jeff decision): the
    # org-grant feature (TrustAccessPage -> /trusts/{id}/org-grants) is an
    # Estate/Advisor capability. Trustee keeps self-serve records only.
    CLIENT_ACCESS_GRANTS = "client_access_grants"
    WHITE_LABEL_BINDER = "white_label"    # White-label PDF binder export
    MULTI_SIGNATURE = "multi_signature"   # Multi-signature approvals


# Features available to each plan type
PLAN_FEATURES = {
    "trial": {
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.SINGLE_TRUST,
        Feature.MULTIPLE_TRUSTS,
        # Trial gets limited features with watermark (legacy — existing trial users)
    },
    "free": {
        # Free plan — core trust management, up to 10 trusts.
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.SINGLE_TRUST,
        Feature.MULTIPLE_TRUSTS,
    },
    "none": {
        # No features until they subscribe
    },
    # Legacy plans (migrated to trustee but kept for compatibility)
    "monthly": {
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.SINGLE_TRUST,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.MULTIPLE_TRUSTS,
        Feature.BENEVOLENCE_MODE,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        # Grandfathered parity: legacy monthly bills at estate-equivalent
        # rates; keep parity with estate features (2026-10-14 re-tier).
        Feature.CLIENT_ACCESS_GRANTS,
    },
    "annual": {
        # Same as monthly (legacy)
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.SINGLE_TRUST,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.MULTIPLE_TRUSTS,
        Feature.BENEVOLENCE_MODE,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        Feature.CLIENT_ACCESS_GRANTS,
    },
    # New 3-tier system
    "trustee": {
        # All current features, single trust
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.BENEVOLENCE_MODE,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        Feature.SINGLE_TRUST,
    },
    "wingpoint_trustee": {
        # Exact public Trustee entitlement set, with one-trust limit below.
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.BENEVOLENCE_MODE,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        Feature.SINGLE_TRUST,
    },
    "estate": {
        # Everything in trustee + multi-trust
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.BENEVOLENCE_MODE,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        Feature.MULTIPLE_TRUSTS,
        Feature.CLIENT_ACCESS_GRANTS,
    },
    "advisor": {
        # Everything in estate + advisor-exclusive features
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.BENEVOLENCE_MODE,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        Feature.MULTIPLE_TRUSTS,
        Feature.CLIENT_ACCESS_GRANTS,
        Feature.WHITE_LABEL_BINDER,
        Feature.MULTI_SIGNATURE,
    },
    "wingpoint": {
        # WingPoint exclusive annual plan — Estate-level features, unlimited trusts
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.BENEVOLENCE_MODE,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        Feature.MULTIPLE_TRUSTS,
        Feature.CLIENT_ACCESS_GRANTS,
    },
    "forever_free": {
        # Free tier — core trust management, up to 10 trusts.
        Feature.MINUTES_BASIC,
        Feature.DISTRIBUTIONS_BASIC,
        Feature.GOVERNANCE_BASIC,
        Feature.SINGLE_TRUST,
        Feature.MULTIPLE_TRUSTS,
        Feature.BENEFICIARY_DASHBOARD,
        Feature.TRUST_UNITS,
        Feature.GOVERNANCE_HISTORY,
        Feature.ADVANCED_TEMPLATES,
        Feature.PDF_NO_WATERMARK,
        Feature.CSV_EXPORT,
        Feature.BENEVOLENCE_MODE,
    }
}

# ==================== TRUST LIMITS ====================

PLAN_TRUST_LIMITS = {
    "none": 0,
    "free": 1,
    "forever_free": 1,
    "trustee": 1,
    "wingpoint_trustee": 1,      # WingPoint-gated discount Ã¢ÂÂ 1 trust
    "estate": 8,
    "advisor": float('inf'),  # unlimited
    "wingpoint": float('inf'),  # unlimited — WingPoint exclusive annual plan
    # Legacy (grandfathered)
    "monthly": 10,
    "annual": 10,
    "trial": 10,
}

def get_trust_limit(plan_type: str, legacy_limit: Optional[int] = None) -> float:
    """Get the trust limit for a plan, respecting grandfathered limits."""
    if legacy_limit is not None:
        return legacy_limit  # grandfathered users keep their limit
    limit = PLAN_TRUST_LIMITS.get(plan_type)
    if limit is None:
        # Entitlement truth (P1): an unrecognized plan_type silently falls through
        # to a 1-trust limit below. Do NOT change the returned value here — that is
        # a billing decision (P3) — but make the silent default VISIBLE so an
        # unknown plan_type is a logged event rather than an invisible paywall.
        logger.warning(
            "get_trust_limit: unrecognized plan_type %r not in PLAN_TRUST_LIMITS; "
            "falling back to the default limit of 1", plan_type,
        )
        return 1
    return limit


# Human-readable plan names for entitlement surfaces (GET /api/trusts/capacity
# `plan_name`). Keys mirror PLAN_TRUST_LIMITS. Unknown plan_types fall back to a
# title-cased form of the raw value so the field is always a populated string.
PLAN_DISPLAY_NAMES = {
    "none": "No Plan",
    "free": "Free",
    "forever_free": "Forever Free",
    "trustee": "Trustee",
    "wingpoint_trustee": "WingPoint Trustee",
    "estate": "Estate",
    "advisor": "Advisor",
    "wingpoint": "WingPoint",
    "monthly": "Trustee (Legacy Monthly)",
    "annual": "Trustee (Legacy Annual)",
    "trial": "Trial",
}


def get_plan_display_name(plan_type: str) -> str:
    """Return the human display name for a plan_type (never an empty string)."""
    return PLAN_DISPLAY_NAMES.get(plan_type) or (plan_type or "Unknown").title()


async def count_billable_trusts(user_id: str) -> int:
    """Return the number of REAL (billable) trusts owned by ``user_id``.

    This is the ONLY permitted definition of "how many trusts does this account
    have" for entitlement, capacity, gating and plan-fit purposes. Every router
    and service MUST call this helper instead of issuing its own
    ``db.trusts.count_documents({\"user_id\": ...})`` — an unfiltered count
    silently counts demo trusts as real capacity and blocks a demo-only prospect
    from purchasing (verified at origin/main). ``tests/test_trust_count_canonical.py``
    enforces this at CI time.

    Demo trusts (``is_demo: True``) are seeded sample documents, never consume
    plan capacity, and are deleted by ``cleanup_demo_on_first_real_trust`` when
    the first real trust lands. A document with ``is_demo`` absent, ``False`` or
    any non-True value is a real trust.
    """
    return await db.trusts.count_documents({"user_id": user_id, "is_demo": {"$ne": True}})


async def check_feature_access(user_id: str, feature: str) -> bool:
    """
    Check if a user has access to a specific feature based on their subscription plan.
    Returns True if access is granted, False otherwise.
    """
    state = await get_subscription_state(user_id)
    
    # If subscription is not active, no premium features
    if not state.is_active:
        return False
    
    plan_features = PLAN_FEATURES.get(state.plan_type, set())
    return feature in plan_features


async def is_white_label(user_id: str) -> bool:
    """Return True if the user's plan includes the white-label binder export feature."""
    try:
        return await check_feature_access(user_id, Feature.WHITE_LABEL_BINDER)
    except Exception:
        return False


async def require_feature(feature: str, user: dict) -> dict:
    """
    Dependency that checks if user has access to a specific feature.
    Raises 402 if feature is not available on their plan.
    """
    has_access = await check_feature_access(user["user_id"], feature)
    
    if not has_access:
        state = await get_subscription_state(user["user_id"])
        raise HTTPException(
            status_code=PREMIUM_FEATURE_ERROR_CODE,
            detail=f"{PREMIUM_FEATURE_ERROR_MESSAGE} Feature: {feature}",
            headers={
                "X-Required-Feature": feature,
                "X-Current-Plan": state.plan_type
            }
        )
    
    return user


def require_premium_feature(feature: str):
    """
    Factory function to create a dependency that requires a specific feature.
    Usage: user = Depends(require_premium_feature(Feature.CSV_EXPORT))
    """
    async def _require_feature(user: dict = Depends(get_current_user)) -> dict:
        return await require_feature(feature, user)
    return _require_feature


async def get_user_features(user_id: str) -> dict:
    """
    Get a dictionary of all features and whether the user has access to them.
    Useful for frontend to show/hide features.
    """
    state = await get_subscription_state(user_id)
    plan_features = PLAN_FEATURES.get(state.plan_type, set()) if state.is_active else PLAN_FEATURES.get("free", set())
    
    return {
        "plan_type": state.plan_type,
        "is_active": state.is_active,
        "is_trial": state.is_trial,
        "features": {
            Feature.MINUTES_BASIC: Feature.MINUTES_BASIC in plan_features,
            Feature.DISTRIBUTIONS_BASIC: Feature.DISTRIBUTIONS_BASIC in plan_features,
            Feature.GOVERNANCE_BASIC: Feature.GOVERNANCE_BASIC in plan_features,
            Feature.SINGLE_TRUST: Feature.SINGLE_TRUST in plan_features,
            Feature.PDF_NO_WATERMARK: Feature.PDF_NO_WATERMARK in plan_features,
            Feature.CSV_EXPORT: Feature.CSV_EXPORT in plan_features,
            Feature.MULTIPLE_TRUSTS: Feature.MULTIPLE_TRUSTS in plan_features,
            Feature.BENEVOLENCE_MODE: Feature.BENEVOLENCE_MODE in plan_features,
            Feature.BENEFICIARY_DASHBOARD: Feature.BENEFICIARY_DASHBOARD in plan_features,
            Feature.TRUST_UNITS: Feature.TRUST_UNITS in plan_features,
            Feature.GOVERNANCE_HISTORY: Feature.GOVERNANCE_HISTORY in plan_features,
            Feature.ADVANCED_TEMPLATES: Feature.ADVANCED_TEMPLATES in plan_features,
        }
    }


async def get_subscription_state_for_user(user: dict = Depends("get_current_user")) -> SubscriptionState:
    """Dependency that returns subscription state for authenticated user."""
    return await get_subscription_state(user["user_id"])


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode('utf-8'), hashed.encode('utf-8'))


def create_jwt_token(user_id: str, email: str) -> str:
    """Mint a short-lived access token (type=='access', 30-min expiry)."""
    now = datetime.now(timezone.utc)
    payload = {
        "user_id": user_id,
        "email": email,
        "type": "access",  # Session-hardening: token validation rejects tokens without this
        "jti": str(uuid.uuid4()),  # Unique token ID for revocation support
        "exp": now + timedelta(minutes=ACCESS_TOKEN_EXPIRATION_MINUTES),
        "iat": now
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def hash_refresh_token(raw_token: str) -> str:
    """Return the SHA-256 hex digest of an opaque refresh token for storage."""
    import hashlib
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    """Generate a cryptographically-random opaque refresh token."""
    return secrets.token_urlsafe(REFRESH_TOKEN_LENGTH)


async def create_refresh_token_record(user_id: str, rotated_from: Optional[str] = None) -> str:
    """Persist a new refresh-token record (SHA-256 hashed) and return the raw token."""
    now = datetime.now(timezone.utc)
    raw = generate_refresh_token()
    record = {
        "user_id": user_id,
        "token_hash": hash_refresh_token(raw),
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(days=REFRESH_TOKEN_EXPIRATION_DAYS)).isoformat(),
        "rotated_from": rotated_from,
        "revoked": False,
    }
    await db.refresh_tokens.insert_one(record)
    return raw


async def _revoke_all_refresh_tokens(user_id: str) -> int:
    """Revoke every outstanding refresh token for a user. Returns count revoked."""
    result = await db.refresh_tokens.update_many(
        {"user_id": user_id, "revoked": False},
        {"$set": {"revoked": True, "revoked_at": datetime.now(timezone.utc).isoformat()}},
    )
    return getattr(result, "modified_count", 0) or 0


async def revoke_all_user_refresh_tokens(user_id: str, reason: str = "revoked") -> int:
    """Public revocation of all a user's refresh tokens (password change/reset, logout-all)."""
    return await _revoke_all_refresh_tokens(user_id)


async def revoke_all_user_access_tokens(user_id: str) -> None:
    """Revoke all outstanding access tokens via the jti revocation list ('all' marker)."""
    await db.jwt_revocations.insert_one({
        "user_id": user_id,
        "jti": "all",  # Special marker: revoke ALL access tokens for this user
        "created_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": (
            datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)
        ).isoformat(),  # Auto-cleanup after max legacy token lifetime
    })


async def revoke_refresh_token_by_hash(token_hash: str, user_id: str) -> None:
    """Mark a single refresh-token record revoked."""
    await db.refresh_tokens.update_one(
        {"token_hash": token_hash, "user_id": user_id},
        {"$set": {"revoked": True, "revoked_at": datetime.now(timezone.utc).isoformat()}},
    )


# ---------------------------------------------------------------------------
# User session tracking (device/session manager, FEATURE 5 item 2)
# ---------------------------------------------------------------------------
# A "session" is one issued access token (identified by its jti). We keep a
# lightweight record per jti so the user can see their active devices and
# remotely sign them out. Sessions expire on a sliding window that is bumped
# whenever the session is touched (throttled).

SESSION_IDLE_TTL_DAYS = 30  # sliding expiry: refreshed on each throttled touch
SESSION_TOUCH_THROTTLE_SECONDS = 5 * 60  # at most one last_seen write / 5 min

# In-memory throttle map: jti -> last successful write epoch seconds.
_session_touch_log: dict = {}


def parse_device_label(user_agent: Optional[str]) -> str:
    """Best-effort human label from a User-Agent, e.g. 'Chrome on macOS'."""
    if not user_agent:
        return "Unknown device"
    ua = user_agent

    # Browser
    browser = "Unknown browser"
    if "Edg/" in ua or "Edge/" in ua:
        browser = "Edge"
    elif "OPR/" in ua or "Opera" in ua:
        browser = "Opera"
    elif "Firefox/" in ua:
        browser = "Firefox"
    elif "Chrome/" in ua and "Chromium" not in ua:
        browser = "Chrome"
    elif "Chromium" in ua:
        browser = "Chromium"
    elif "Safari/" in ua and "Chrome" not in ua:
        browser = "Safari"

    # OS
    os_name = "Unknown OS"
    if "iPhone" in ua or "iPad" in ua or "iPod" in ua:
        os_name = "iOS"
    elif "Mac OS X" in ua or "Macintosh" in ua:
        os_name = "macOS"
    elif "Windows NT" in ua:
        os_name = "Windows"
    elif "Android" in ua:
        os_name = "Android"
    elif "Linux" in ua:
        os_name = "Linux"

    return f"{browser} on {os_name}"


def _client_ip_from_request(request: "Request") -> Optional[str]:
    """Best-effort client IP honoring X-Forwarded-For for proxied requests."""
    forwarded = request.headers.get("X-Forwarded-For", "") if request else ""
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if (request and request.client) else None


async def record_session_for_token(
    user_id: str, jti: str, request: "Request", email: Optional[str] = None
) -> None:
    """Upsert a user_sessions record for a freshly issued access token.

    Stores user_id, jti, device_label (parsed from User-Agent), ip, created_at
    (insert only), last_seen_at and a sliding expires_at. Never raises -
    session tracking must not break the auth path.
    """
    try:
        if not jti:
            return
        now = datetime.now(timezone.utc)
        ua = request.headers.get("User-Agent") if request else None
        ip = _client_ip_from_request(request)
        device_label = parse_device_label(ua)
        expires_at = (now + timedelta(days=SESSION_IDLE_TTL_DAYS)).isoformat()
        await db.user_sessions.update_one(
            {"user_id": user_id, "jti": jti},
            {
                "$set": {
                    "user_id": user_id,
                    "jti": jti,
                    "device_label": device_label,
                    "ip": ip,
                    "email": email,
                    "last_seen_at": now.isoformat(),
                    "expires_at": expires_at,
                    "revoked": False,
                },
                "$setOnInsert": {
                    "created_at": now.isoformat(),
                },
            },
            upsert=True,
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(f"record_session_for_token failed (non-fatal): {exc}")


async def touch_session(user_id: Optional[str], jti: Optional[str], request: "Request") -> None:
    """Throttled last_seen_at update for an authenticated session.

    Writes at most once per SESSION_TOUCH_THROTTLE_SECONDS per jti to avoid a
    DB write on every request. Never raises.
    """
    try:
        if not jti or not user_id:
            return
        now = datetime.now(timezone.utc)
        last = _session_touch_log.get(jti)
        if last is not None and (now.timestamp() - last) < SESSION_TOUCH_THROTTLE_SECONDS:
            return
        _session_touch_log[jti] = now.timestamp()
        expires_at = (now + timedelta(days=SESSION_IDLE_TTL_DAYS)).isoformat()
        await db.user_sessions.update_one(
            {"user_id": user_id, "jti": jti, "revoked": False},
            {"$set": {"last_seen_at": now.isoformat(), "expires_at": expires_at}},
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(f"touch_session failed (non-fatal): {exc}")


async def get_active_sessions(user_id: str, current_jti: Optional[str]) -> list:
    """List active (non-revoked, non-expired) sessions for a user, newest first."""
    now_iso = datetime.now(timezone.utc).isoformat()
    cursor = db.user_sessions.find(
        {
            "user_id": user_id,
            "revoked": False,
            "expires_at": {"$gt": now_iso},
        },
        {"_id": 0},
    )
    docs = await cursor.to_list(length=None)
    sessions = []
    for d in docs:
        sessions.append({
            "jti": d.get("jti"),
            "device_label": d.get("device_label") or "Unknown device",
            "ip": d.get("ip"),
            "created_at": d.get("created_at"),
            "last_seen_at": d.get("last_seen_at"),
            "is_current": d.get("jti") == current_jti,
        })
    # Most recent first by last_seen_at (fallback created_at)
    def _sort_key(s):
        return s.get("last_seen_at") or s.get("created_at") or ""
    sessions.sort(key=_sort_key, reverse=True)
    return sessions


async def revoke_user_session(user_id: str, jti: str) -> bool:
    """Revoke a single session by jti. Returns True if a record was revoked."""
    result = await db.user_sessions.update_one(
        {"user_id": user_id, "jti": jti, "revoked": False},
        {"$set": {"revoked": True, "revoked_at": datetime.now(timezone.utc).isoformat()}},
    )
    revoked = getattr(result, "modified_count", 0) or 0
    if revoked:
        # Invalidate the outstanding access token too.
        await db.jwt_revocations.insert_one({
            "user_id": user_id,
            "jti": jti,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)).isoformat(),
        })
    return bool(revoked)


async def revoke_all_other_sessions(user_id: str, current_jti: Optional[str]) -> int:
    """Revoke every session except the current one. Returns count revoked."""
    now_iso = datetime.now(timezone.utc).isoformat()
    query = {"user_id": user_id, "revoked": False}
    if current_jti:
        query["jti"] = {"$ne": current_jti}
    others = await db.user_sessions.find(query, {"_id": 0, "jti": 1}).to_list(length=None)
    count = 0
    for s in others:
        jti = s.get("jti")
        if not jti:
            continue
        # Invalidate the outstanding access token.
        await db.jwt_revocations.insert_one({
            "user_id": user_id,
            "jti": jti,
            "created_at": now_iso,
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=JWT_EXPIRATION_HOURS)).isoformat(),
        })
        count += 1
    if count:
        await db.user_sessions.update_many(
            query,
            {"$set": {"revoked": True, "revoked_at": now_iso}},
        )
    return count


async def _check_jwt_revocation(jti: Optional[str], user_id: Optional[str], payload: dict):
    """Check if a JWT has been revoked via jti or user-wide revocation. Raises 401 if revoked."""
    if jti:
        revoked = await db.jwt_revocations.find_one({"jti": jti})
        if revoked:
            raise HTTPException(status_code=401, detail="Token revoked")

    if not user_id:
        return

    user_revocation = await db.jwt_revocations.find_one({"user_id": user_id, "jti": "all"})
    if not user_revocation:
        return

    # Check if this token was issued BEFORE the revocation
    token_iat = payload.get("iat")
    if not token_iat:
        raise HTTPException(status_code=401, detail="Invalid token: missing issued-at claim")

    from datetime import datetime as dt
    if isinstance(token_iat, (int, float)):
        token_issued = dt.fromtimestamp(token_iat, tz=timezone.utc)
    else:
        token_issued = token_iat

    revocation_time = user_revocation.get("created_at")
    if revocation_time:
        if isinstance(revocation_time, str):
            revocation_time = dt.fromisoformat(revocation_time)
        if hasattr(revocation_time, 'tzinfo') and revocation_time.tzinfo is None:
            revocation_time = revocation_time.replace(tzinfo=timezone.utc)
        if token_issued < revocation_time:
            raise HTTPException(status_code=401, detail="Token revoked")


def _extract_token(request: Request) -> Optional[str]:
    """Extract JWT token from Authorization header or session cookie."""
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.split(" ")[1]
    return request.cookies.get("session_token")


async def _lookup_session_user(session_token: str) -> Optional[dict]:
    """Look up a user by session token, checking expiry. Returns user dict or None."""
    session = await db.user_sessions.find_one({"session_token": session_token}, {"_id": 0})
    if not session:
        return None

    expires_at = session.get("expires_at")
    if isinstance(expires_at, str):
        expires_at = datetime.fromisoformat(expires_at)
    if expires_at and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at and expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Session expired")

    return await db.users.find_one({"user_id": session["user_id"]}, {"_id": 0})


async def get_current_user(request: Request) -> dict:
    token = _extract_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    # Try JWT token first
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        # Session-hardening: only 'access' tokens are valid for authorization.
        # Impersonation/admin tokens that predate the change lack this claim
        # and are rejected — newly minted ones must carry type=='access'.
        if payload.get("type") != "access":
            raise jwt.InvalidTokenError("Token is not an access token")
        await _check_jwt_revocation(payload.get("jti"), payload.get("user_id"), payload)
        user = await db.users.find_one({"user_id": payload["user_id"]}, {"_id": 0})
        if user:
            return user
    except jwt.ExpiredSignatureError:
        pass  # fall through to session cookie/DB lookup
    except jwt.InvalidTokenError:
        pass  # fall through to session cookie/DB lookup
    except HTTPException:
        raise  # revocation 401 must propagate

    # Try session token — use the cookie value, not the Bearer JWT string
    session_token = request.cookies.get("session_token") or token
    if not session_token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    user = await _lookup_session_user(session_token)
    if user:
        return user

    # LAST-RESORT jti fallback (2026-11-01, session-kickout data-loss fix):
    # password-login sessions are written jti-keyed by record_session_for_token()
    # (no `session_token` field), so the DB lookup above never resolves for them
    # once the 30-min access JWT expires. The browser still presents the expired
    # JWT + a live refresh cookie, so the user is mid-session — the UI refresh
    # flow simply hasn't run yet. Fall back ONLY through the user_sessions jti
    # record, gated by the 2026-09-15 hardening guarantees (council F5):
    # revoked → rejected, jwt_revocations (jti or user 'all'-marker issued
    # before the marker) → rejected, and no live unrotated refresh chain →
    # rejected (dead chain = dead session). Never extends the sliding idle TTL —
    # touch happens on normal authenticated requests exactly as today.
    try:
        expired_payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            options={"verify_exp": False},
        )
    except jwt.InvalidTokenError:
        expired_payload = None
    if expired_payload and expired_payload.get("type") == "access":
        fallback_user = await _resolve_session_by_jti(expired_payload)
        if fallback_user:
            return fallback_user

    raise HTTPException(status_code=401, detail="Invalid token")


async def _resolve_session_by_jti(payload: dict) -> Optional[dict]:
    """Fallback auth via the jti-keyed user_sessions record of an EXPIRED access token.

    Security gates (council F5 — ALL must pass, else no fallback auth):
      (a) session record exists for that jti, revoked:false, sliding
          expires_at still in the future;
      (b) jwt_revocations has NO entry for the token's jti AND no
          user_id+'all'-marker revocation row created after the token was
          issued (`iat`);
      (c) the user has at least one live unrotated refresh-token record
          (revoked:false, expires_at in the future, rotated_at absent or
          within the rotation grace window).

    Returns the user doc (same shape as get_current_user) or None. NEVER
    extends the session idle TTL — touch_session on normal authenticated
    requests remains the only sliding-expiry writer.
    """
    user_id = payload.get("user_id")
    jti = payload.get("jti")
    if not user_id or not jti:
        return None

    try:
        session = await db.user_sessions.find_one(
            {"user_id": user_id, "jti": jti}, {"_id": 0}
        )
        if not session:
            return None

        # Gate (a): revoked-or-idle-expired session → no fallback.
        if session.get("revoked"):
            return None
        session_expires_at = session.get("expires_at")
        if isinstance(session_expires_at, str):
            try:
                session_expires_at = datetime.fromisoformat(session_expires_at)
            except ValueError:
                session_expires_at = None
        if isinstance(session_expires_at, datetime) and session_expires_at.tzinfo is None:
            session_expires_at = session_expires_at.replace(tzinfo=timezone.utc)
        if session_expires_at and session_expires_at < datetime.now(timezone.utc):
            return None

        # Gate (b): token-level or user-wide revocation → no fallback.
        if await db.jwt_revocations.find_one({"jti": jti}):
            return None
        user_revocation = await db.jwt_revocations.find_one({"user_id": user_id, "jti": "all"})
        if user_revocation:
            # Mirror _check_jwt_revocation: only tokens issued BEFORE a
            # user-wide revocation marker are dead; tokens minted after it
            # belong to the new session era and stay valid.
            token_issued = None
            token_iat = payload.get("iat")
            if isinstance(token_iat, (int, float)):
                token_issued = datetime.fromtimestamp(token_iat, tz=timezone.utc)
            elif isinstance(token_iat, str):
                try:
                    token_issued = datetime.fromisoformat(token_iat.replace("Z", "+00:00"))
                except ValueError:
                    token_issued = None
            elif isinstance(token_iat, datetime):
                token_issued = token_iat
            if token_issued is not None and isinstance(token_issued, datetime):
                if token_issued.tzinfo is None:
                    token_issued = token_issued.replace(tzinfo=timezone.utc)
                revocation_time = user_revocation.get("created_at")
                if isinstance(revocation_time, str):
                    try:
                        revocation_time = datetime.fromisoformat(revocation_time.replace("Z", "+00:00"))
                    except ValueError:
                        revocation_time = None
                if hasattr(revocation_time, "tzinfo") and revocation_time.tzinfo is None:
                    revocation_time = revocation_time.replace(tzinfo=timezone.utc)
                if revocation_time and token_issued < revocation_time:
                    return None

        # Gate (c): a live unrotated refresh chain must exist — a dead chain
        # means every session for the user is dead (password change,
        # logout-all, reuse detection) and the fallback must NOT authenticate.
        # Query uses plain-equality fields only (FakeDB-compatible); expiry and
        # rotation-age filtering happens below in Python.
        now = datetime.now(timezone.utc)
        cursor = db.refresh_tokens.find(
            {"user_id": user_id, "revoked": False},
            {"_id": 0, "rotated_at": 1, "expires_at": 1},
        )
        docs = await cursor.to_list(length=None)
        now_iso = now.isoformat()
        has_live_chain = False
        for record in docs:
            # Unexpired check (string ISO compare is fine — all writers emit
            # timezone-aware ISO strings via datetime.now(timezone.utc).isoformat()).
            expires_at = record.get("expires_at")
            if not isinstance(expires_at, str) or expires_at <= now_iso:
                continue
            rotated_at = record.get("rotated_at")
            if not rotated_at:
                has_live_chain = True
                break
            # Rotated within the tab-race grace window still counts as live
            # (mirrors _consume_refresh_token's grace serving). Use the same
            # REFRESH_ROTATION_GRACE_SECONDS constant.
            try:
                ra = datetime.fromisoformat(str(rotated_at).replace("Z", "+00:00"))
                if ra.tzinfo is None:
                    ra = ra.replace(tzinfo=timezone.utc)
                age_seconds = (now - ra).total_seconds()
                if age_seconds >= 0 and age_seconds <= REFRESH_ROTATION_GRACE_SECONDS:
                    has_live_chain = True
                    break
            except (ValueError, TypeError):
                continue

        if not has_live_chain:
            return None

        user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
        return user or None
    except HTTPException:
        raise
    except Exception as exc:  # defensive — fallback must never break auth
        logger.warning(f"_resolve_session_by_jti failed (non-fatal, no fallback): {exc}")
        return None


def _is_subscription_active(sub: dict) -> bool:
    """Check if a raw subscription doc represents an active (non-expired) subscription."""
    if sub["status"] == "active":
        return True
    if sub["status"] == "trialing":
        trial_end = _parse_iso_datetime(sub.get("trial_end_date"))
        if trial_end and trial_end >= datetime.now(timezone.utc):
            return True
    return False


async def should_show_watermark(user_id: str) -> bool:
    """Check if watermark should be shown on PDFs."""
    sub = await db.subscriptions.find_one({"user_id": user_id}, {"_id": 0})
    if not sub:
        return True

    if not _is_subscription_active(sub):
        return True

    user_prefs = await db.user_preferences.find_one({"user_id": user_id}, {"_id": 0})
    hide_watermark = user_prefs.get("hide_watermark", False) if user_prefs else False
    return not hide_watermark


async def check_subscription_active(user: dict = Depends(get_current_user)) -> dict:
    """Dependency that checks if user has active subscription."""
    sub = await db.subscriptions.find_one({"user_id": user["user_id"]}, {"_id": 0})

    if not sub:
        now = datetime.now(timezone.utc)
        sub = {
            "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
            "user_id": user["user_id"],
            "plan_type": "none",
            "status": "expired",
            "trial_start_date": None,
            "trial_end_date": None,
            "stripe_customer_id": None,
            "stripe_subscription_id": None,
            "created_at": now.isoformat(),
            "updated_at": now.isoformat(),
            "notes": "New signup — subscribe to activate"
        }
        await db.subscriptions.insert_one(sub)

    if _is_subscription_active(sub):
        return user

    if sub["status"] == "trialing":
        raise HTTPException(
            status_code=402,
            detail="Trial expired. Please subscribe to continue using TrustOffice."
        )

    raise HTTPException(
        status_code=402,
        detail="Subscription inactive. Please subscribe to continue using TrustOffice."
    )


async def require_write_access(user: dict = Depends(get_current_user)) -> dict:
    """
    Dependency for write operations (create, update, delete).
    Returns user if subscription is active, raises 403 if read-only.
    Use this for all POST, PUT, PATCH, DELETE endpoints that modify user data.
    """
    state = await get_subscription_state(user["user_id"])
    
    if state.is_read_only:
        raise HTTPException(
            status_code=READ_ONLY_ERROR_CODE,
            detail=READ_ONLY_ERROR_MESSAGE,
            headers={"X-Subscription-Status": state.status}
        )
    
    return user


async def get_user_with_subscription(user: dict = Depends(get_current_user)) -> dict:
    """
    Dependency that returns user with subscription state attached.
    Allows read access regardless of subscription status.
    """
    state = await get_subscription_state(user["user_id"])
    return {
        **user,
        "subscription_state": state.model_dump()
    }


def get_task_status(due_date: str, completed_at: Optional[str]) -> str:
    """Calculate task status based on due_date and completed_at"""
    if completed_at:
        return "completed"
    
    try:
        due = datetime.fromisoformat(due_date.replace('Z', '+00:00'))
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        if due < datetime.now(timezone.utc):
            return "overdue"
    except (ValueError, AttributeError):
        pass
    
    return "upcoming"


def get_quarter_start(dt: datetime) -> datetime:
    """Get the start of the current quarter"""
    quarter = (dt.month - 1) // 3
    month = quarter * 3 + 1
    return datetime(dt.year, month, 1, tzinfo=timezone.utc)


def get_year_start(dt: datetime) -> datetime:
    """Get the start of the current year"""
    return datetime(dt.year, 1, 1, tzinfo=timezone.utc)


async def auto_update_onboarding(user_id: str, trust_id: str):
    """Auto-update onboarding state based on user actions"""
    updates = {}
    
    # Check trust profile completion
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user_id}, {"_id": 0})
    if trust:
        if trust.get("start_date"):
            updates["formation_date_added"] = True
        if trust.get("ein"):
            updates["ein_entered"] = True
    
    # Check document uploads in vault (fixed: was checking wrong category names)
    trust_doc_count = await db.vault_documents.count_documents({
        "trust_id": trust_id,
        "user_id": user_id,
        "category": {"$in": ["trust_instrument", "amendment"]}
    })
    if trust_doc_count > 0:
        updates["trust_doc_uploaded"] = True
    
    # Check if trust document has been analyzed by AI
    analysis_count = await db.trust_document_analysis.count_documents({
        "trust_id": trust_id, "status": "complete"
    })
    if analysis_count > 0:
        updates["trust_doc_analyzed"] = True
    
    ein_doc_count = await db.vault_documents.count_documents({
        "trust_id": trust_id,
        "user_id": user_id,
        "category": {"$in": ["ein_letter", "irs_notice"]}
    })
    if ein_doc_count > 0:
        updates["ein_doc_uploaded"] = True
    
    # Check beneficiaries (stored in trust_unit_certificates, not db.beneficiaries)
    beneficiary_count = await db.trust_unit_certificates.count_documents({
        "trust_id": trust_id,
        "user_id": user_id,
        "status": "active"
    })
    if beneficiary_count > 0:
        updates["beneficiaries_added"] = True
    
    # Check assets (via Schedule A items — entities are auto-created on trust creation
    # and would falsely mark this step complete for every trust).
    schedule_a_count = await db.schedule_a_items.count_documents({"trust_id": trust_id, "user_id": user_id})
    if schedule_a_count > 0:
        updates["assets_added"] = True
    
    # Check governance tasks (calendar)
    task_count = await db.governance_tasks.count_documents({
        "trust_id": trust_id, 
        "user_id": user_id,
        "task_type": {"$ne": "custom"}
    })
    # Also check that tax deadlines have been generated
    tax_count = await db.tax_calendar.count_documents({
        "trust_id": trust_id
    })
    if task_count > 0 and tax_count > 0:
        updates["calendar_set"] = True
    
    # Check minutes (both records from unified flow and templates from template form)
    minutes_count = await db.minutes_records.count_documents({"trust_id": trust_id, "user_id": user_id})
    templates_count = await db.minutes_templates.count_documents({"trust_id": trust_id, "user_id": user_id})
    if minutes_count > 0 or templates_count > 0:
        updates["minutes_generated"] = True
    
    if updates:
        updates["updated_at"] = datetime.now(timezone.utc).isoformat()
        await db.user_onboarding.update_one(
            {"user_id": user_id},
            {"$set": updates},
            upsert=True
        )


async def create_initial_governance_tasks(trust_id: str, user_id: str):
    """Seed a new trust with default governance tasks"""
    # 2026-11-30 PHASE 0 HALT (JOB: TO-HEALTH-SCORE-RESEARCH):
    # Auto-seeding these 4 types with no preconditions produced 309 active
    # nonsense prompts in prod (72% of all active tasks): annual re-valuation
    # on trusts with no Schedule A assets, compensation review with no comp
    # plan, annual review on 7-day-old trusts, etc. Full evidence:
    # workspace SYSTEM/reports/2026-11-30-health-score/ (council-reviewed).
    # Flag OFF = halt seeding; ON = legacy behavior. Default ON keeps every
    # existing caller + test environment unchanged until prod env flips it.
    import os
    _gov_seed_defaults = os.environ.get("GOVERNANCE_SEED_DEFAULTS", "1").strip().lower()
    if _gov_seed_defaults in ("0", "false", "no", "off"):
        logger.info(
            "governance seed halt: GOVERNANCE_SEED_DEFAULTS off - skipped "
            f"default governance task seeding for trust {trust_id}"
        )
        return

    now = datetime.now(timezone.utc)

    # Calculate annual review due date from the trust's formation/start date.
    # Falls back to now + 365 days if no start_date is set.
    trust_doc = await db.trusts.find_one({"trust_id": trust_id}, {"_id": 0, "start_date": 1})
    start_date_str = trust_doc.get("start_date") if trust_doc else None
    annual_review_due = None
    if start_date_str:
        try:
            from datetime import datetime as dt
            # start_date is stored as 'yyyy-MM-dd'
            formation = dt.fromisoformat(start_date_str)
            try:
                annual_review_due = formation.replace(year=formation.year + 1)
            except ValueError:
                # Feb 29 on a non-leap year → use Feb 28
                annual_review_due = formation.replace(month=2, day=28, year=formation.year + 1)
        except (ValueError, TypeError):
            pass
    if annual_review_due is None:
        annual_review_due = now + timedelta(days=365)

    default_tasks = [
        {
            "task_id": f"task_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user_id,
            "task_type": "annual_review",
            "due_date": annual_review_due.isoformat(),
            "completed_at": None,
            "description": "Annual review of the trust's actions and full asset picture. Run it once most assets are on Schedule A.",
            "created_at": now.isoformat()
        },
        {
            "task_id": f"task_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user_id,
            "task_type": "quarterly_review",
            "due_date": (now + timedelta(days=90)).isoformat(),
            "completed_at": None,
            "description": "Record this quarter's trustee decisions. TrustOffice compiles the draft from your records.",
            "created_at": now.isoformat()
        },
        {
            "task_id": f"task_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user_id,
            "task_type": "compensation_review",
            "due_date": (now + timedelta(days=180)).isoformat(),
            "completed_at": None,
            "description": "Review trustee compensation arrangements",
            "created_at": now.isoformat()
        },
        {
            "task_id": f"task_{uuid.uuid4().hex[:12]}",
            "trust_id": trust_id,
            "user_id": user_id,
            "task_type": "asset_revaluation",
            "due_date": (now + timedelta(days=365)).isoformat(),
            "completed_at": None,
            "description": "Annual re-valuation of all Schedule A assets",
            "created_at": now.isoformat()
        }
    ]
    
    await db.governance_tasks.insert_many(default_tasks)



# calculate_health_score has been moved to routers/governance.py
# This wrapper preserves backwards compatibility for callers importing from dependencies.
# We use a lazy import to avoid a circular dependency (governance.py imports from dependencies).
async def calculate_health_score(trust_id: str, user_id: str, save_snapshot: bool = True) -> dict:
    from routers.governance import calculate_health_score as _calc
    return await _calc(trust_id, user_id, save_snapshot=save_snapshot)


# ==================== TRUST ARCHIVE GUARD (Records Repository F1, 2026-09-12) ====================
# One dependency-level enforcement point: when a trust is dissolved_archived,
# every mutating trust-scoped route raises 409 trust_dissolved. Routes opt in
# by depending on guard_trust_archive(trust_id) (path param) or
# guard_trust_archive_body(request) (body/other param). READ endpoints are
# unaffected — dissolved archives stay fully viewable/exportable.

TRUST_DISSOLVED_ERROR_CODE = 409
TRUST_DISSOLVED_ERROR_DETAIL = (
    "This trust is dissolved and archived read-only. Records are preserved — "
    "export them anytime, but changes are no longer possible."
)


async def get_trust_status_for_guard(trust_id: str, user_id: str) -> str:
    """Fetch a trust's lifecycle status for the archive guard.

    Returns "active" for missing trusts — ownership is enforced by the route's
    own trust lookup (404 there), never here.
    """
    try:
        from database import db
        trust = await db.trusts.find_one(
            {"trust_id": trust_id, "user_id": user_id},
            {"_id": 0, "status": 1}
        )
    except Exception:
        return "active"  # never break the request path on guard lookup failure
    if not trust:
        return "active"
    return trust.get("status") or "active"


def _dissolved_guard_exception() -> HTTPException:
    return HTTPException(
        status_code=TRUST_DISSOLVED_ERROR_CODE,
        detail={"code": "trust_dissolved", "message": TRUST_DISSOLVED_ERROR_DETAIL},
    )


async def guard_trust_archive(
    trust_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    """Dependency-level read-only archive guard (path-param form).

    Usage: user: dict = Depends(guard_trust_archive)
    The route MUST have a {trust_id} path param; the shared trust_id value is
    resolved by FastAPI dependency caching. Body params are read from the
    cached request body so one enforcement point covers both forms.
    """
    status = await get_trust_status_for_guard(trust_id, user["user_id"])
    if status == "dissolved_archived":
        raise _dissolved_guard_exception()
    return user


async def guard_trust_archive_body(
    request: Request,
    user: dict = Depends(get_current_user),
) -> dict:
    """Dependency-level read-only archive guard (body/other-param form).

    Usage on routes that take trust_id in the body or as a non-path param:
        user: dict = Depends(guard_trust_archive_body)
    Reads trust_id from the request body (also honors ?trust_id= query) and
    applies the same 409 trust_dissolved contract as guard_trust_archive.
    Routes with no trust scoping (e.g. bare DELETE /vault/documents/bulk)
    pass through — their scope is account-wide, not trust-scoped.
    """
    trust_id = None
    try:
        body = await request.json()
        if isinstance(body, dict):
            trust_id = body.get("trust_id")
    except Exception:
        pass
    if not trust_id:
        trust_id = request.query_params.get("trust_id")
    if not trust_id:
        return user
    status = await get_trust_status_for_guard(trust_id, user["user_id"])
    if status == "dissolved_archived":
        raise _dissolved_guard_exception()
    return user


# Legacy alias (kept so the frontend contract name reads cleanly in imports).
guard_trust_not_dissolved = guard_trust_archive


# ==================== AI FAIR-USE METER (Records Repository, 2026-09-12) ====================
# Monthly per-account counter for Trust Assistant queries answered against a
# dissolved_archived trust. Stored in Mongo (repository_ai_quota), keyed by
# user + "YYYY-MM" month key. Reset is lazy: the month key changes on rollover,
# so the counter starts fresh with no cron. Checked BEFORE the query runs.

REPOSITORY_AI_MONTHLY_QUOTA = int(os.environ.get("REPOSITORY_AI_MONTHLY_QUOTA", "20"))


def _quota_month_key(now: Optional[datetime] = None) -> str:
    """Month key for the fair-use counter, UTC — 'YYYY-MM'."""
    now = now or datetime.now(timezone.utc)
    return f"{now.year:04d}-{now.month:02d}"


def _quota_reset_date(now: Optional[datetime] = None) -> str:
    """First day of the NEXT month (UTC, yyyy-MM-dd) for the quota message."""
    now = now or datetime.now(timezone.utc)
    if now.month == 12:
        return f"{now.year + 1:04d}-01-01"
    return f"{now.year:04d}-{now.month + 1:02d}-01"


async def check_repository_ai_quota(user_id: str) -> dict:
    """Check + increment the monthly AI fair-use counter for this account.

    Returns {"allowed": True, "count": int, "quota": int} when within quota.
    Raises HTTPException(429) once count > REPOSITORY_AI_MONTHLY_QUOTA; the
    message carries the reset date (first of next month). The check-and-increment
    is one Mongo find_and_modify-style update: the incremented value is the
    authoritative count, so concurrent requests stay bounded by quota + in-flight.
    """
    from database import db

    month_key = _quota_month_key()
    now_iso = datetime.now(timezone.utc).isoformat()

    updated = await db.repository_ai_quota.find_one_and_update(
        {"user_id": user_id, "month_key": month_key},
        {"$inc": {"count": 1}, "$set": {"updated_at": now_iso}},
        upsert=True,
        return_document=True,  # pymongo.ReturnDocument.AFTER
        projection={"_id": 0},
    )
    count = int((updated or {}).get("count", 1))

    if count > REPOSITORY_AI_MONTHLY_QUOTA:
        raise HTTPException(
            status_code=429,
            detail=(
                "Your monthly archive search allowance has been reached — "
                f"it resets on {_quota_reset_date()}."
            ),
        )
    return {"allowed": True, "count": count, "quota": REPOSITORY_AI_MONTHLY_QUOTA}


# ==================== TRUST PARTY GUARD (M2) ====================
# Resolution order: owner -> party grant -> org grant -> 403.
# Short-circuits when TOGGLE_TRUST_PARTIES off (byte-identical legacy behavior).

# ==================== FEATURE FLAGS (M1/M2, D8) ====================

def _toggle_trust_parties() -> bool:
    return os.environ.get("TOGGLE_TRUST_PARTIES", "").lower() in ("1", "true", "yes")


def _toggle_institution() -> bool:
    return os.environ.get("TOGGLE_INSTITUTION", "").lower() in ("1", "true", "yes")


def _my_memberships(user: dict):
    """Cursor of org_member docs where user is linked (by user_id or email)."""
    return db.org_members.find(
        {"$or": [{"user_id": user["user_id"]}, {"email": user.get("email", "")}]},
        {"_id": 0, "org_id": 1, "member_id": 1, "role": 1, "status": 1},
    )


async def _active_member_ids(user: dict) -> list:
    """member_ids of this user's active org memberships (M1 helper, shared by guards)."""
    ids = []
    cursor = _my_memberships(user)
    async for m in cursor:
        if m.get("status") == "active":
            ids.append(m["member_id"])
    return ids


# ==================== ORG GUARD (M1, spec §4) ====================
# Modeled line-for-line on guard_trust_archive (dependencies.py:1346).
# Resolution order: trust owner -> org grant -> 403.
# Short-circuits when TOGGLE_INSTITUTION is off (D8): returns user as-is.


async def require_org_grant(
    trust_id: str,
    min_level=None,
    request: Request = None,
    user: dict = Depends(get_current_user),
) -> dict:
    from models import GrantLevel as _GrantLevel
    min_level = min_level or _GrantLevel.viewer
    if not _toggle_institution():
        return user  # D8 short-circuit: byte-identical legacy behavior
    # NOTE: deliberately NO plan gate here. require_org_grant runs on ~19 owner
    # write paths (distributions, minutes, schedule-a, successor, kits) where a
    # Trustee-plan owner passes as "owner". The Estate/Advisor tier gate lives
    # on grant CREATION only (orgs.grant_trust_access) — see _ensure_client_access_plan.
    trust = await db.trusts.find_one({"trust_id": trust_id})
    if trust and trust.get("user_id") == user["user_id"]:
        return user  # owner always passes
    now = datetime.now(timezone.utc).isoformat()
    grant = await db.trust_grants.find_one({
        "trust_id": trust_id,
        "status": "active",
        "member_id": {"$in": await _active_member_ids(user)},
        "$or": [
            {"expires_at": {"$gte": now}},
            {"expires_at": {"$exists": False}},
            {"expires_at": None},
        ],
    })
    if not grant or _level_rank(grant["level"]) < _level_rank(min_level.value):
        raise HTTPException(
            status_code=403,
            detail={"code": "org_access_denied"},
        )
    return {**user, "org_grant": grant}


def _party_level_rank(level: str) -> int:
    # per TRUST-PARTY-ACCESS-DESIGN.md: viewer < actor < protector_scope
    return {"viewer": 1, "actor": 2, "protector": 3, "protector_scope": 3}.get(level, 0)


def _level_rank(level: str) -> int:
    """Org-grant level rank (M1 D1): viewer < preparer."""
    return {"viewer": 1, "preparer": 2}.get(level, 0)


async def _my_party_ids(user: dict) -> list:
    """Return party_ids for active trust parties bound to this user."""
    ids = []
    cursor = db.trust_parties.find(
        {"user_id": user["user_id"], "status": "active"},
        {"_id": 0, "party_id": 1},
    )
    async for p in cursor:
        ids.append(p["party_id"])
    return ids


async def require_trust_party_access(
    trust_id: str,
    min_level: PartyLevel = PartyLevel.viewer,
    request: Request = None,
    user: dict = Depends(get_current_user),
) -> dict:
    if not _toggle_trust_parties():
        return user  # D8 short-circuit: byte-identical legacy behavior
    trust = await db.trusts.find_one({"trust_id": trust_id})
    if trust and trust.get("user_id") == user["user_id"]:
        return user  # owner always passes
    now = datetime.now(timezone.utc).isoformat()
    # Check party grants (with expiry)
    party_ids = await _my_party_ids(user)
    if party_ids:
        party_grant = await db.party_grants.find_one({
            "trust_id": trust_id,
            "party_id": {"$in": party_ids},
            "status": "active",
            "$or": [
                {"expires_at": {"$gte": now}},
                {"expires_at": {"$exists": False}},
                {"expires_at": None},
            ],
        })
        if party_grant:
            if _party_level_rank(party_grant["level"]) >= _party_level_rank(min_level.value):
                return {**user, "party_grant": party_grant}
            raise HTTPException(status_code=403, detail={"code": "party_access_denied"})
    # Check org grants (with expiry)
    org_grant = await db.trust_grants.find_one({
        "trust_id": trust_id,
        "status": "active",
        "member_id": {"$in": [m["member_id"] async for m in db.org_members.find(
            {"user_id": user["user_id"], "status": "active"},
            {"_id": 0, "member_id": 1},
        )]},
        "$or": [
            {"expires_at": {"$gte": now}},
            {"expires_at": {"$exists": False}},
            {"expires_at": None},
        ],
    })
    # Org-grant fallback (union per TRUST-PARTY-ACCESS-DESIGN §0): compare the
    # org level against the PARTY level on their rank scales — viewer=1 on both,
    # actor(2) maps to preparer(2). Using _level_rank here ranked party levels
    # like "actor"/"protector_scope" as 0, letting a viewer org grant pass an
    # actor/protector check (escalation bug, caught by D-B probes 2026-09-23).
    if org_grant and _level_rank(org_grant["level"]) >= _party_level_rank(min_level.value):
        return {**user, "org_grant": org_grant}
    raise HTTPException(status_code=403, detail={"code": "party_access_denied"})
