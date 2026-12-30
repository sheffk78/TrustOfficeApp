# Subscriptions router - handles Stripe payments and subscription management
from fastapi import APIRouter, HTTPException, Depends, Request
from fastapi.responses import JSONResponse
from datetime import datetime, timezone, timedelta
from typing import Optional
import uuid
import logging
import os
import traceback

import stripe
from pymongo import ReturnDocument
import hmac
import hashlib
import jwt

from database import db
from dependencies import (
    get_current_user,
    get_subscription_state,
    get_user_features,
    get_trust_limit,
    count_billable_trusts,
    hash_password,
    create_jwt_token,
    generate_refresh_token,
    hash_refresh_token,
    create_refresh_token_record,
    ACCESS_TOKEN_EXPIRATION_MINUTES,
    REFRESH_TOKEN_EXPIRATION_DAYS,
    TRIAL_DAYS,
    JWT_SECRET,
    JWT_ALGORITHM,
)
from routers.auth import rate_limit, validate_password_strength
from services.wingpoint_identity import is_wingpoint_user, wp_ref_belongs_to_referrer
from models import (
    SubscriptionResponse, CheckoutRequest, GuestCheckoutRequest,
    PortalRequest, ChangePlanRequest, ChangePlanPreviewRequest, ChangePlanPreviewResponse,
    GuestSetPasswordRequest
)

# Import email service
from email_service import email_service

logger = logging.getLogger(__name__)

router = APIRouter(tags=["subscriptions"])

# Stripe Config
stripe.api_key = os.environ.get('STRIPE_SECRET_KEY')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET')
STRIPE_MONTHLY_PRICE_ID = os.environ.get('STRIPE_MONTHLY_PRICE_ID')
STRIPE_ANNUAL_PRICE_ID = os.environ.get('STRIPE_ANNUAL_PRICE_ID')

# New 3-tier price IDs (6 total: 3 tiers x 2 billing periods)
STRIPE_TRUSTEE_MONTHLY_PRICE_ID = os.environ.get('STRIPE_TRUSTEE_MONTHLY_PRICE_ID')
STRIPE_TRUSTEE_ANNUAL_PRICE_ID = os.environ.get('STRIPE_TRUSTEE_ANNUAL_PRICE_ID')
STRIPE_ESTATE_MONTHLY_PRICE_ID = os.environ.get('STRIPE_ESTATE_MONTHLY_PRICE_ID')
STRIPE_ESTATE_ANNUAL_PRICE_ID = os.environ.get('STRIPE_ESTATE_ANNUAL_PRICE_ID')
STRIPE_ADVISOR_MONTHLY_PRICE_ID = os.environ.get('STRIPE_ADVISOR_MONTHLY_PRICE_ID')
STRIPE_ADVISOR_ANNUAL_PRICE_ID = os.environ.get('STRIPE_ADVISOR_ANNUAL_PRICE_ID')
STRIPE_WINGPOINT_ANNUAL_PRICE_ID = os.environ.get('STRIPE_WINGPOINT_ANNUAL_PRICE_ID')
STRIPE_WINGPOINT_MONTHLY_PRICE_ID = os.environ.get('STRIPE_WINGPOINT_MONTHLY_PRICE_ID')
# WingPoint gated-discount tier (commit 5049499) — these two definitions were
# missing, NameError-ing the module import at Docker build (import-check RUN
# step) and failing every deploy after 2026-10-28T18:03Z. Price IDs are staged
# on Railway separately per the same commit's plan.
STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID = os.environ.get('STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID')
STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID = os.environ.get('STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID')

# Price ID lookup: (plan_type, billing_period) -> stripe_price_id
PRICE_IDS = {
    ("trustee", "monthly"): STRIPE_TRUSTEE_MONTHLY_PRICE_ID,
    ("trustee", "annual"): STRIPE_TRUSTEE_ANNUAL_PRICE_ID,
    ("estate", "monthly"): STRIPE_ESTATE_MONTHLY_PRICE_ID,
    ("estate", "annual"): STRIPE_ESTATE_ANNUAL_PRICE_ID,
    ("advisor", "monthly"): STRIPE_ADVISOR_MONTHLY_PRICE_ID,
    ("advisor", "annual"): STRIPE_ADVISOR_ANNUAL_PRICE_ID,
    ("wingpoint", "monthly"): STRIPE_WINGPOINT_MONTHLY_PRICE_ID,
    ("wingpoint", "annual"): STRIPE_WINGPOINT_ANNUAL_PRICE_ID,
    ("wingpoint_trustee", "monthly"): STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID,
    ("wingpoint_trustee", "annual"): STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID,
}

# Amount lookup (for payment_transactions logging)
# 2026-09-08: annual anchor structure — annual billed = monthly × 12 × 0.8
# ("save 20% with annual"). Legacy (trustee, legacy-monthly/legacy-annual)
# keys preserve the pre-restructure amounts for grandfathered flows.
PLAN_AMOUNTS = {
    ("trustee", "monthly"): 99.00,
    ("trustee", "annual"): 948.00,
    ("estate", "monthly"): 189.00,
    ("estate", "annual"): 1788.00,
    ("wingpoint", "monthly"): 99.00,
    ("wingpoint", "annual"): 948.00,
    # WingPoint gated discount â 1 trust (WingPoint customers only,
    # verified checkout-path membership): $79/mo monthly · $780/yr annual
    # Jeff approval 2026-12-16, msg 1582879732557676678: $65/mo equivalent.
    ("wingpoint_trustee", "monthly"): 79.00,
    ("wingpoint_trustee", "annual"): 780.00,
    ("advisor", "monthly"): 499.00,
    ("advisor", "annual"): 4788.00,
    # Legacy rates (grandfathered subscribers keep these until cancel)
    ("trustee", "legacy-monthly"): 79.00,
    ("trustee", "legacy-annual"): 790.00,
    # Pre-2026-09-08 legacy identifiers (kept for backward compatibility)
    ("monthly", "monthly"): 79.00,
    ("annual", "annual"): 790.00,
}

# Reverse lookup for webhook: price_id -> (plan_type, billing_period)
PRICE_ID_TO_PLAN = {v: (k[0], k[1]) for k, v in PRICE_IDS.items() if v}

# Startup validation: warn if any tier price IDs are missing
_missing_prices = [k for k, v in PRICE_IDS.items() if not v]
if _missing_prices:
    logger.warning(f"Missing Stripe price env vars for tiers: {_missing_prices}. Checkout for these tiers will fail.")

# Legacy price ID mapping (backward compat during migration)
LEGACY_PRICE_MAP = {
    STRIPE_MONTHLY_PRICE_ID: ("trustee", "monthly", 10),   # (plan_type, billing_period, legacy_trust_limit)
    STRIPE_ANNUAL_PRICE_ID: ("trustee", "annual", 10),
}

# 2026-09-08 pricing restructure: subscribers who hold one of these legacy
# price objects (Trustee $79/mo, $790/yr) keep their rate until they cancel.
# The rate survives renewals automatically (Stripe keeps billing the same
# price). Changing tier or billing period swaps the price and ENDS the
# legacy rate — the UI and plan-change email warn about this.
LEGACY_TRUSTEE_PRICE_IDS = {STRIPE_MONTHLY_PRICE_ID, STRIPE_ANNUAL_PRICE_ID}

# Mailercloud Config
from mailercloud_service import add_to_paid_list


# ==================== HELPER FUNCTIONS ====================


async def _try_send_email(send_func, label: str) -> None:
    """Send an email if configured, logging errors without failing the request."""
    if not email_service.is_configured:
        return
    try:
        await send_func()
    except (Exception,) as e:
        logger.error(f"Failed to send {label}: {e}")


async def get_or_create_subscription(user_id: str) -> dict:
    """Get or create subscription for a user (atomic upsert to avoid race conditions)"""
    now = datetime.now(timezone.utc).isoformat()
    default_sub = {
        "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
        "user_id": user_id,
        "plan_type": "none",
        "status": "expired",
        "trial_start_date": None,
        "trial_end_date": None,
        "stripe_customer_id": None,
        "stripe_subscription_id": None,
        "created_at": now,
        "updated_at": now,
        "notes": "New signup — subscribe to activate"
    }
    # Use find_one_and_update with upsert to atomically get-or-create
    # NOTE: A unique index on user_id is created at app startup (see server.py startup_event)
    sub = await db.subscriptions.find_one_and_update(
        {"user_id": user_id},
        {"$setOnInsert": default_sub},
        upsert=True,
        return_document=ReturnDocument.AFTER,
        projection={"_id": 0}
    )
    return sub


def _calc_trial_status(sub: dict, result: dict, now: datetime) -> dict:
    """Calculate trial status with days remaining."""
    trial_end = datetime.fromisoformat(sub["trial_end_date"].replace('Z', '+00:00'))
    if trial_end.tzinfo is None:
        trial_end = trial_end.replace(tzinfo=timezone.utc)
    days_remaining = (trial_end - now).days
    is_expired = days_remaining < 0
    return {
        **result,
        "is_active": not is_expired,
        "days_remaining": max(0, days_remaining),
        "status": "expired" if is_expired else "trialing"
    }


def calculate_subscription_status(sub: dict) -> dict:
    """Calculate current status and days remaining, fetch Stripe data if available"""
    now = datetime.now(timezone.utc)

    result = {
        **sub,
        "current_period_end": None,
        "cancel_at_period_end": None
    }

    # If there's an active Stripe subscription, fetch details
    if sub.get("stripe_subscription_id") and sub["status"] == "active":
        try:
            stripe_sub = stripe.Subscription.retrieve(sub["stripe_subscription_id"])
            # Stripe can return incomplete subscription objects for legacy,
            # canceled, or partially migrated records. Never let a missing
            # optional field turn /api/subscription into a 500.
            stripe_data = getattr(stripe_sub, "_data", {}) or {}
            period_end = _resolve_period_end_ts(stripe_sub)
            if period_end:
                result["current_period_end"] = datetime.fromtimestamp(
                    period_end, tz=timezone.utc
                ).isoformat()
            result["cancel_at_period_end"] = stripe_data.get("cancel_at_period_end")
            result["is_active"] = True
            result["days_remaining"] = None

            # Update plan type from Stripe if needed
            # Stripe may return items as a ListObject (not a plain dict),
            # so access via .data attribute or .to_dict() to avoid
            # AttributeError: 'get' is a dict method, but a ListObject is not a dict.
            items = stripe_data.get("items")
            if items is None:
                item_data = []
            elif hasattr(items, "data"):
                # Stripe ListObject — use attribute access
                item_data = items.data
            elif isinstance(items, dict):
                item_data = items.get("data") or []
            elif hasattr(items, "to_dict"):
                item_data = items.to_dict().get("data") or []
            else:
                item_data = []

            if item_data:
                first_item = item_data[0]
                price = getattr(first_item, "price", None) or (first_item.get("price") if isinstance(first_item, dict) else {}) or {}
                price_id = price.get("id") if isinstance(price, dict) else getattr(price, "id", None)
                if not price_id:
                    return result
                # Check new tier price IDs first
                plan_info = PRICE_ID_TO_PLAN.get(price_id)
                if plan_info:
                    result["plan_type"] = plan_info[0]
                    result["billing_period"] = plan_info[1]
                    if price_id in LEGACY_TRUSTEE_PRICE_IDS:
                        # 2026-09-08 restructure: this subscriber holds a
                        # pre-restructure Trustee price ($79/mo or $790/yr).
                        # They keep that rate on renewal until they cancel;
                        # changing tier/period ends the legacy rate.
                        result["is_legacy_price"] = True
                        result["price_amount"] = (79.00 if plan_info[1] == "monthly" else 790.00)
                elif price_id in LEGACY_PRICE_MAP:
                    # Legacy price IDs (backward compat)
                    legacy_info = LEGACY_PRICE_MAP[price_id]
                    result["plan_type"] = legacy_info[0]
                    result["billing_period"] = legacy_info[1]
                    result["legacy_trust_limit"] = legacy_info[2]
                    # 2026-09-08 FIX: these are the SAME $79/$790 price objects
                    # the legacy-trustee guard above covers — subscribers holding
                    # them are grandfathered at the legacy rate too. Without this
                    # the billing UI showed them the new $99/$948 rate instead of
                    # their locked price, hiding the grandfathering notice.
                    result["is_legacy_price"] = True
                    result["price_amount"] = (79.00 if legacy_info[1] == "monthly" else 790.00)
                # If price_id doesn't match anything, leave plan_type as-is from DB

            return result
        except stripe.StripeError as e:
            logger.warning(f"Could not fetch Stripe subscription: {e}")

    if sub["status"] == "active":
        return {
            **result,
            "is_active": True,
            "days_remaining": None
        }

    if sub["status"] == "trialing" and sub.get("trial_end_date"):
        return _calc_trial_status(sub, result, now)

    return {
        **result,
        "is_active": sub["status"] == "active",
        "days_remaining": None
    }


# ==================== SUBSCRIPTION ENDPOINTS ====================

@router.get("/subscription", response_model=SubscriptionResponse)
async def get_subscription(user: dict = Depends(get_current_user)):
    """Get current user's subscription details"""
    sub = await get_or_create_subscription(user["user_id"])
    enriched = calculate_subscription_status(sub)
    return SubscriptionResponse(**enriched)


@router.get("/subscription/state")
async def get_subscription_state_endpoint(user: dict = Depends(get_current_user)):
    """
    Get normalized subscription state with all computed fields.
    This endpoint provides the single source of truth for subscription status.

    Returns:
        - plan_type: "trial", "free", "forever_free", "monthly", "annual"
        - status: "trialing", "active", "past_due", "canceled", "expired"
        - is_trial: boolean
        - is_active: boolean
        - is_read_only: boolean (determines if write operations are blocked)
        - trial_days_remaining: int or null
        - is_gifted: boolean (whether admin-gifted account)
        - gift_type: "14day", "monthly", "annual" or null
        - gift_days_remaining: int or null
    """
    # Failsafe: Check if user is primary admin by email
    PRIMARY_ADMIN_EMAIL = "contact@trustoffice.app"
    user_email = user.get("email", "").lower()
    is_primary_admin = user_email == PRIMARY_ADMIN_EMAIL

    if is_primary_admin:
        # Ensure admin has forever_free subscription in database
        await db.subscriptions.update_one(
            {"user_id": user["user_id"]},
            {"$set": {
                "plan_type": "forever_free",
                "status": "active"
            }},
            upsert=True
        )

    state = await get_subscription_state(user["user_id"])
    state_dict = state.model_dump()

    # Enrich with trust count and upgrade status for frontend use.
    # count_billable_trusts: demo trusts never consume capacity (entitlement truth).
    trust_count = await count_billable_trusts(user["user_id"])
    current_limit = get_trust_limit(state.plan_type, state.legacy_trust_limit)
    state_dict["trust_count"] = trust_count
    state_dict["trust_limit"] = current_limit if current_limit != float('inf') else "unlimited"
    state_dict["needs_upgrade"] = trust_count > current_limit if current_limit != float('inf') else False

    return state_dict


@router.get("/subscription/features")
async def get_subscription_features(user: dict = Depends(get_current_user)):
    """
    Get available features for the user's subscription plan.
    Used by frontend to show/hide premium features.

    Returns:
        - plan_type: Current plan
        - is_active: Whether subscription is active
        - is_trial: Whether on trial
        - features: Dict of feature flags (feature_name -> boolean)

    Feature flags:
        - minutes_basic, distributions_basic, governance_basic, single_trust (core)
        - pdf_no_watermark, csv_export, multiple_trusts, benevolence_mode,
          beneficiary_dashboard, trust_units, governance_history, advanced_templates (premium)
    """
    return await get_user_features(user["user_id"])


_PAID_PLAN_TYPES = frozenset({"trustee", "estate", "advisor", "wingpoint",
                              "wingpoint_trustee", "monthly", "annual"})
_PAID_LIVE_STATUSES = frozenset({"active"})


def _has_live_paid_entitlement(sub: dict) -> bool:
    """True only when this subscription is a LIVE, PAID entitlement.

    Deliberately strict. Everything else must fall through to checkout so a
    member can actually pay:
      - `forever_free` / `free` / `none` / empty plan_type -> not paid
      - `past_due`, `expired`, `canceled`, `unpaid`, `incomplete` -> not live
      - a trial that has not converted -> not paid
    `is_active` alone is not enough: prod carries is_active=True rows on
    `none`/expired plans, so the plan must also be a paid tier.
    """
    if not sub:
        return False
    plan = (sub.get("plan_type") or "").strip().lower()
    status = (sub.get("status") or "").strip().lower()
    if plan in ("", "none", "free", "forever_free", "trial"):
        return False
    if plan not in _PAID_PLAN_TYPES:
        return False
    if status not in _PAID_LIVE_STATUSES:
        return False
    if sub.get("is_trial") is True:
        return False
    return True


async def _stripe_customer_id_for_user(user_id: str) -> Optional[str]:
    """Resolve this user's Stripe customer id, tolerating a missing sub row."""
    sub = await db.subscriptions.find_one(
        {"user_id": user_id}, {"_id": 0, "stripe_customer_id": 1}
    )
    if sub and sub.get("stripe_customer_id"):
        return sub["stripe_customer_id"]
    user_doc = await db.users.find_one(
        {"user_id": user_id}, {"_id": 0, "stripe_customer_id": 1}
    )
    if user_doc and user_doc.get("stripe_customer_id"):
        return user_doc["stripe_customer_id"]
    return None


@router.post("/subscription/create-checkout")
async def create_checkout_session(checkout: CheckoutRequest, user: dict = Depends(get_current_user)):
    """Create a Stripe checkout session for subscription"""
    # Support both new 3-tier system and legacy 2-plan system
    valid_new_plans = ["trustee", "estate", "advisor", "wingpoint", "wingpoint_trustee"]
    valid_legacy_plans = ["monthly", "annual"]
    valid_periods = ["monthly", "annual"]

    # Determine billing_period for legacy plan_type values
    if checkout.plan_type in valid_legacy_plans:
        billing_period = checkout.plan_type  # "monthly" or "annual" IS the billing period for legacy
    elif checkout.plan_type in valid_new_plans:
        billing_period = checkout.billing_period or "monthly"
        if billing_period not in valid_periods:
            raise HTTPException(status_code=400, detail="Invalid billing period. Choose 'monthly' or 'annual'.")
    else:
        raise HTTPException(status_code=400, detail="Invalid plan type. Choose 'trustee', 'estate', 'advisor', or 'wingpoint'.")

    # WingPoint eligibility guard — only WingPoint customers can purchase
    # the wingpoint plan. Ordering (2026-10-28, JOB-20261028-TO-WP-PRICING):
    #   1. Doc-based identity (wp_ref / source / created_via) — covers provision
    #      flow, Connect Flow v2, and any stamped account.
    #   2. Checkout-carried wp_ref VERIFIED against the external_provisions
    #      ledger — closes the pricing-page path where a legacy/admin-created
    #      account (no marker fields) arrives via ?wp=1 with their referral in
    #      the URL. Verification is server-side: the ref must match the
    #      account's row in the provisioning ledger, so no client payload can
    #      confer membership by guessing a ref format. On success the ref is
    #      back-stamped onto the user doc so future checkouts skip this probe.
    if checkout.plan_type in ("wingpoint", "wingpoint_trustee"):
        user_doc = await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0})
        is_wingpoint = is_wingpoint_user(user_doc)
        if not is_wingpoint and checkout.wp_ref:
            verified_ref = await wp_ref_belongs_to_referrer(
                db, user["user_id"], checkout.wp_ref
            )
            if verified_ref:
                is_wingpoint = True
                await db.users.update_one(
                    {"user_id": user["user_id"]},
                    {"$set": {"wp_ref": verified_ref}},
                )
        if not is_wingpoint:
            raise HTTPException(
                status_code=403,
                detail="The WingPoint plan is only available to WingPoint customers.",
            )

    # Duplicate-subscription guard — billing integrity, not UX.
    #
    # 2026-12-30 (council 37fc1918802c, defect D5): the only duplicate guard in
    # this module lived in create_guest_checkout_session. The AUTHENTICATED
    # path could mint a Stripe session for a member who already held an active
    # paid plan. The frontend redirect guard (a6b5292) keeps that member from
    # being *shown* a payment page, but a guard that exists only in the client
    # is not a billing control: any direct POST /subscriptions/checkout, any
    # stale bundle, any second tab still creates a second subscription.
    #
    # Scope is deliberately narrow. We refuse only when the member already owns
    # a LIVE entitlement that covers what they are trying to buy. We never
    # refuse a renewal: a lapsed, cancelled, past_due or unpaid subscription
    # falls through, because paying again is exactly what that member needs to
    # do. Trial and free plans are not "paid" and also fall through.
    #
    # Two doors are checked because both are real in prod:
    #   1. The local subscription record (is_active / status active).
    #   2. A live Stripe subscription on the customer, which survives a stale
    #      or missing local row (webhook lag, migration, manual grant).
    current_sub = await db.subscriptions.find_one(
        {"user_id": user["user_id"]},
        {"_id": 0, "plan_type": 1, "status": 1, "is_active": 1, "is_trial": 1,
         "stripe_subscription_id": 1, "current_period_end": 1},
    )
    if current_sub and _has_live_paid_entitlement(current_sub):
        raise HTTPException(
            status_code=409,
            detail=(
                "Your account already has an active subscription. Manage it at "
                "settings/billing instead of starting a new one."
            ),
        )

    # Stripe-side backstop. A live Stripe subscription means entitlement exists
    # even if the local row is stale, so trust Stripe over Mongo here.
    try:
        customer_id = await _stripe_customer_id_for_user(user["user_id"])
        if customer_id:
            live = stripe.Subscription.list(
                customer=customer_id, status="active", limit=1
            )
            if getattr(live, "data", None):
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Your account already has an active subscription. Manage "
                        "it at settings/billing instead of starting a new one."
                    ),
                )
    except HTTPException:
        raise
    except stripe.StripeError as e:
        # Never block a legitimate sale because Stripe hiccuped on a lookup we
        # only use as a backstop; the local check above already ran.
        logger.warning(f"Duplicate-subscription Stripe backstop skipped: {e}")

    # Trust count validation — prevent checkout for plans that can't support
    # the user's existing number of trusts. This check happens BEFORE any
    # Stripe API call so users never reach checkout for an ineligible plan.
    #
    # ENTITLEMENT TRUTH (P1) — the count is the BILLABLE trust count
    # (count_billable_trusts), never an unfiltered count. Demo trusts are
    # sample data that is deleted the moment the first real trust lands and
    # never consume capacity, so a prospect whose account holds ONLY demo
    # trusts must NOT be blocked from buying the Trustee plan (limit 1) — the
    # old unfiltered count turned their own demo data into a paywall.
    #
    # The question this gate answers is: "is the TARGET PLAN permissible for
    # this account's REAL trusts?" — nothing else. It does not weaken any
    # other check: WingPoint eligibility, plan/period validation and Stripe
    # fraud controls above and below are untouched, and this still runs before
    # Stripe is reached.
    #
    # 2026-10-03: comparison is `>` (not `>=`) — the limit is "supports up
    # to N trusts", so a user whose count EQUALS the limit fits the plan.
    # The old `>=` blocked exactly-fitting prospects at checkout (prod
    # 2026-10-03: WingPoint-provisioned prospect, 1 trust, Trustee checkout
    # 400 ×6 in 6 min — paywall bug, not noise).
    trust_count = await count_billable_trusts(user["user_id"])
    trust_limit = get_trust_limit(checkout.plan_type, None)
    if trust_limit != float('inf') and trust_count > trust_limit:
        _plan_display_names = {"trustee": "Trustee", "estate": "Estate", "advisor": "Advisor", "wingpoint": "WingPoint", "wingpoint_trustee": "Trustee", "monthly": "Trustee", "annual": "Trustee"}
        plan_display_name = _plan_display_names.get(checkout.plan_type, checkout.plan_type.title())
        raise HTTPException(
            status_code=400,
            detail=f"Your account has {trust_count} trusts. The {plan_display_name} plan supports up to {int(trust_limit)}. Please select a higher tier."
        )

    # Get price_id from lookup
    if checkout.plan_type in valid_new_plans:
        price_id = PRICE_IDS.get((checkout.plan_type, billing_period))
        if not price_id:
            raise HTTPException(status_code=500, detail=f"Price ID not configured for {checkout.plan_type}/{billing_period}")
    else:
        # Legacy
        price_id = STRIPE_MONTHLY_PRICE_ID if checkout.plan_type == "monthly" else STRIPE_ANNUAL_PRICE_ID

    # Get amount for logging
    # 2026-09-08 restructure: checkout fallbacks reflect current listed prices
    # (new signups always bill at current prices; grandfathered subscribers
    # don't go through checkout — their Stripe price persists). Legacy
    # plan_type identifiers (monthly/annual) still map to legacy price IDs.
    _amount_fallbacks = {"trustee": 99.00, "estate": 189.00, "advisor": 499.00, "wingpoint": 948.00, "wingpoint_trustee": 79.00, "monthly": 79.00, "annual": 790.00}
    amount = PLAN_AMOUNTS.get((checkout.plan_type, billing_period), _amount_fallbacks.get(checkout.plan_type, 99.00))

    # Get or create subscription to get/create stripe customer
    sub = await get_or_create_subscription(user["user_id"])

    try:
        customer_id = None

        # Try to use existing customer if we have one
        if sub.get("stripe_customer_id"):
            try:
                # Verify the customer exists in Stripe (handles test->live mode switch)
                stripe.Customer.retrieve(sub["stripe_customer_id"])
                customer_id = sub["stripe_customer_id"]
            except stripe.InvalidRequestError:
                # Customer doesn't exist (likely switched from test to live mode)
                logger.info(f"Customer {sub['stripe_customer_id']} not found in Stripe, creating new one")
                customer_id = None

        # Create new customer if needed
        if not customer_id:
            customer = stripe.Customer.create(
                email=user["email"],
                name=user.get("name", ""),
                metadata={"user_id": user["user_id"]}
            )
            customer_id = customer.id
            await db.subscriptions.update_one(
                {"user_id": user["user_id"]},
                {"$set": {"stripe_customer_id": customer_id, "updated_at": datetime.now(timezone.utc).isoformat()}}
            )

        # Create checkout session params
        checkout_params = {
            "customer": customer_id,
            "mode": "subscription",
            "line_items": [{"price": price_id, "quantity": 1}],
            "success_url": checkout.success_url,
            "cancel_url": checkout.cancel_url,
            "metadata": {"user_id": user["user_id"], "plan_type": checkout.plan_type, "billing_period": billing_period},
            "allow_promotion_codes": True  # Always allow entering promo codes
        }

        # Carry marketing attribution into Stripe metadata so direct-to-checkout
        # conversions can be attributed to ad campaigns (Google/Meta/etc.).
        for _k, _v in (("utm_source", checkout.utm_source), ("utm_campaign", checkout.utm_campaign),
                       ("utm_medium", checkout.utm_medium), ("referrer", checkout.referrer)):
            if _v:
                checkout_params["metadata"][_k] = str(_v)[:200]

        # Pass Rewardful referral ID as client_reference_id for affiliate tracking
        if checkout.referral_id:
            checkout_params["client_reference_id"] = checkout.referral_id
            logger.info(f"Added Rewardful referral ID: {checkout.referral_id}")

        # Check for referral discount first (50% off for referred users)
        try:
            from routers.referrals import apply_referral_discount_to_checkout, mark_referee_discount_applied
            referral_coupon = await apply_referral_discount_to_checkout(user["user_id"])
            if referral_coupon:
                checkout_params["discounts"] = [{"coupon": referral_coupon}]
                await mark_referee_discount_applied(user["user_id"])
                logger.info(f"Applied referral discount for user {user['user_id']}")
        except Exception as e:
            logger.error(f"Failed to check/apply referral discount: {e}")

        # If no referral discount and a direct coupon is provided, apply it
        if "discounts" not in checkout_params and checkout.coupon:
            try:
                # Verify the coupon exists and is valid
                coupon = stripe.Coupon.retrieve(checkout.coupon)
                if coupon and coupon.valid:
                    checkout_params["discounts"] = [{"coupon": checkout.coupon}]
                    # Remove allow_promotion_codes when applying a coupon directly
                    checkout_params.pop("allow_promotion_codes", None)
                    logger.info(f"Applied coupon: {checkout.coupon}")
                else:
                    logger.warning(f"Coupon {checkout.coupon} is not valid")
            except stripe.InvalidRequestError as coupon_error:
                logger.warning(f"Coupon {checkout.coupon} not found: {coupon_error}")
                # Continue without the coupon - user can still enter codes manually
            except stripe.StripeError as coupon_error:
                logger.warning(f"Could not apply coupon {checkout.coupon}: {coupon_error}")

        # If no referral discount/coupon and a specific promotion code is provided, try to apply it
        if "discounts" not in checkout_params and checkout.promotion_code:
            try:
                # Look up the promotion code in Stripe
                promo_codes = stripe.PromotionCode.list(code=checkout.promotion_code, active=True, limit=1)
                if promo_codes.data:
                    checkout_params["discounts"] = [{"promotion_code": promo_codes.data[0].id}]
                    logger.info(f"Applied promotion code: {checkout.promotion_code}")
            except stripe.StripeError as promo_error:
                logger.warning(f"Could not apply promotion code {checkout.promotion_code}: {promo_error}")
                # Continue without the promo code - user can still enter it manually

        # Create checkout session
        session = stripe.checkout.Session.create(**checkout_params)

        # Record transaction
        await db.payment_transactions.insert_one({
            "transaction_id": f"txn_{uuid.uuid4().hex[:12]}",
            "user_id": user["user_id"],
            "session_id": session.id,
            "amount": amount,
            "currency": "usd",
            "plan_type": checkout.plan_type,
            "billing_period": billing_period,
            "payment_status": "initiated",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        })

        return {"checkout_url": session.url, "session_id": session.id}

    except stripe.StripeError as e:
        # Stripe errors return error_type + detailed messages
        error_msg = str(e)
        if hasattr(e, "error") and e.error:
            error_msg += f" — Error type: {type(e.error)}"
        if hasattr(e, "message"):
            error_msg += f" ({e.message})"

        logger.error(f"Stripe checkout session failed: {error_msg}")

        # Extract specific error codes for tailored messages
        error_dict = getattr(e, "json_body", {})
        stripe_code = error_dict.get("error", {}).get("code")

        if stripe_code == "invalid_request_error":
            raise HTTPException(status_code=400, detail="Invalid payment details. Please check your card information.")
        elif stripe_code == "resource_missing":
            raise HTTPException(status_code=400, detail="The selected plan is unavailable. Please contact support@trustoffice.app.")
        elif stripe_code in ["price_id_invalid", "price_not_found"]:
            raise HTTPException(status_code=400, detail="Invalid pricing configuration. Please try another plan.")
        else:
            raise HTTPException(
                status_code=400 if not stripe_code else 500,
                detail=f"Checkout failed. Error: {error_msg}. Contact support@trustoffice.app for help."
            )


async def _validate_guest_checkout(checkout) -> tuple[str, str]:
    """Shared validation for guest checkout. Returns (email, name)."""
    if checkout.plan_type in ("wingpoint", "wingpoint_trustee"):
        # WingPoint plan requires a provisioned (existing) WingPoint user Ã¢ÂÂ
        # guest checkout cannot verify WP eligibility pre-account, so block it.
        raise HTTPException(
            status_code=403,
            detail="The WingPoint plan is only available to WingPoint customers. Please log in first.",
        )

    email = checkout.email.lower().strip()
    name = (checkout.name or "").strip()

    if not email or "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Please enter a valid email address (e.g., name@example.com).")

    # Privileged emails must never be claimable through checkout
    PRIVILEGED_EMAILS = {"contact@trustoffice.app", "admin@wingpointtrusts.com", "jeff@socialize.video"}
    if email in PRIVILEGED_EMAILS:
        raise HTTPException(status_code=403, detail="This email address is reserved. Please contact support if you believe this is an error.")

    if not name:
        raise HTTPException(status_code=400, detail="Name is required. Please enter your full name and try again.")

    return email, name


@router.post("/subscription/guest/set-password")
async def guest_set_password(
    body: "GuestSetPasswordRequest",
    _rl: None = Depends(rate_limit(6, 60)),
):
    """Post-checkout inline password setup (no forgot-password hoop).

    Jeff directive 2026-12-02: a buyer must be able to enter their
    information, get set up, and set a password WITHOUT a forgot-password
    loop. The Stripe checkout session id (present on the success URL)
    proves a PAID guest checkout; we verify with Stripe, match the guest
    email, then set the password and mint a real session (auto-login).
    """
    email = (body.email or "").lower().strip()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="A valid email address is required.")
    session_id = (body.session_id or "").strip()
    if not session_id.startswith("cs_"):
        raise HTTPException(status_code=400, detail="Invalid checkout session.")
    is_valid, error_msg = validate_password_strength(body.new_password)
    if not is_valid:
        raise HTTPException(status_code=400, detail=error_msg)

    # Verify the checkout session with Stripe — the proof of purchase.
    try:
        session = stripe.checkout.Session.retrieve(session_id)
    except stripe.StripeError:
        raise HTTPException(status_code=400, detail="We couldn't verify your checkout session. Please use the link from your receipt email or contact support.")
    status = getattr(session, "payment_status", None) or getattr(session, "status", "")
    if status != "paid" and getattr(session, "status", "") != "complete":
        raise HTTPException(status_code=400, detail="This checkout hasn't completed yet. Please try again in a moment.")

    raw_metadata = getattr(session, "metadata", None)
    metadata = _stripe_to_dict(raw_metadata)
    guest_email = (metadata.get("guest_email") or "").lower().strip()
    if guest_email != email:
        raise HTTPException(status_code=403, detail="This checkout session doesn't belong to that email address.")

    user_doc = await db.users.find_one({"email": email}, {"_id": 0, "user_id": 1, "password_hash": 1})
    if not user_doc:
        # Webhook lag: the paid session exists but the account isn't provisioned yet.
        try:
            user_id = await _provision_guest_account(session, metadata, metadata.get("plan_type", "monthly"), metadata.get("billing_period"))
        except Exception:
            user_id = None
        if not user_id:
            raise HTTPException(status_code=409, detail="Your account is still being set up — give it about a minute, then try again.")
        user_doc = {"user_id": user_id, "password_hash": None}
    if user_doc.get("password_hash"):
        raise HTTPException(status_code=409, detail="A password is already set for this account. Please log in.")

    new_hash = hash_password(body.new_password)
    user_id = user_doc["user_id"]
    now = datetime.now(timezone.utc).isoformat()
    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"password_hash": new_hash, "password_set_at": now, "updated_at": now}},
    )
    # Lifecycle: mark every provisioned application password_set for webhooks/UI
    try:
        await db.external_provisions.update_many(
            {"user_id": user_id, "trustoffice_status": {"$ne": "first_login"}},
            {"$set": {"trustoffice_status": "password_set", "trustoffice_password_set_at": now}},
        )
    except Exception:
        pass
    # Auto-login: real session, same mechanics as /auth/login
    token = create_jwt_token(user_id, email)
    refresh_raw = await create_refresh_token_record(user_id)
    resp = JSONResponse(status_code=200, content={
        "ok": True,
        "user_id": user_id,
        "token": token,
        "message": "Password set. You're signed in.",
    })
    resp.set_cookie(
        key="session_token", value=token, httponly=True, secure=True,
        samesite="lax", max_age=ACCESS_TOKEN_EXPIRATION_MINUTES * 60, path="/",
    )
    resp.set_cookie(
        key="refresh_token", value=refresh_raw, httponly=True, secure=True,
        samesite="lax", max_age=REFRESH_TOKEN_EXPIRATION_DAYS * 24 * 3600,
        path="/api/auth",
    )
    return resp


@router.post("/subscription/guest-checkout")
async def create_guest_checkout_session(checkout: GuestCheckoutRequest, _rl: None = Depends(rate_limit(10, 60))):
    """Checkout-first signup (no free account creation).

    Creates a Stripe Checkout session WITHOUT any user account. The account
    (user + onboarding + subscription) is provisioned by the Stripe webhook
    on checkout.session.completed. Existing users with an active subscription
    are redirected to log in instead (prevents duplicate accounts).
    """
    email, name = await _validate_guest_checkout(checkout)

    # Existing paying user? Send them to login instead of creating a duplicate.
    existing_user = await db.users.find_one({"email": email}, {"_id": 0, "user_id": 1})
    if existing_user:
        sub = await db.subscriptions.find_one({"user_id": existing_user["user_id"]}, {"_id": 0, "status": 1, "plan_type": 1})
        if sub and sub.get("status") == "active" and sub.get("plan_type") not in (None, "none", "expired"):
            raise HTTPException(
                status_code=409,
                detail="An active account already exists with this email. Please log in to manage your subscription.",
            )

    if checkout.plan_type in ("monthly", "annual"):
        billing_period = checkout.plan_type
        checkout.billing_period = billing_period  # legacy: period IS the plan
    elif checkout.plan_type in ("trustee", "estate", "advisor"):
        billing_period = checkout.billing_period or "monthly"
        if billing_period not in ("monthly", "annual"):
            raise HTTPException(status_code=400, detail="Invalid billing period. Choose 'monthly' or 'annual'.")
    else:
        raise HTTPException(status_code=400, detail="Invalid plan type. Choose 'trustee', 'estate', or 'advisor'.")

    price_id = PRICE_IDS.get((checkout.plan_type, billing_period))
    if not price_id:
        raise HTTPException(status_code=500, detail=f"Price ID not configured for {checkout.plan_type}/{billing_period}")

    # 2026-09-08 restructure: checkout fallbacks reflect current listed prices
    # (new signups always bill at current prices; grandfathered subscribers
    # don't go through checkout — their Stripe price persists). Legacy
    # plan_type identifiers (monthly/annual) still map to legacy price IDs.
    _amount_fallbacks = {"trustee": 99.00, "estate": 189.00, "advisor": 499.00, "wingpoint": 948.00, "wingpoint_trustee": 79.00, "monthly": 79.00, "annual": 790.00}
    amount = PLAN_AMOUNTS.get((checkout.plan_type, billing_period), _amount_fallbacks.get(checkout.plan_type, 99.00))

    try:
        # Reuse the Stripe customer if this email already paid before (test->live safe)
        customer_id = None
        try:
            customers = stripe.Customer.list(email=email, limit=1)
            if customers.data:
                customer_id = customers.data[0].id
        except stripe.StripeError:
            pass

        checkout_params = {
            "mode": "subscription",
            "line_items": [{"price": price_id, "quantity": 1}],
            "success_url": checkout.success_url,
            "cancel_url": checkout.cancel_url,
            "metadata": {
                "guest_checkout": "1",
                "guest_email": email,
                "guest_name": name[:200],
                "plan_type": checkout.plan_type,
                "billing_period": billing_period,
            },
            "allow_promotion_codes": True,
        }
        if customer_id:
            checkout_params["customer"] = customer_id
        else:
            checkout_params["customer_email"] = email  # Stripe pre-fills the email field

        # Marketing attribution
        for _k, _v in (("utm_source", checkout.utm_source), ("utm_campaign", checkout.utm_campaign),
                       ("utm_medium", checkout.utm_medium), ("referrer", checkout.referrer)):
            if _v:
                checkout_params["metadata"][_k] = str(_v)[:200]
        if checkout.wp_ref:
            checkout_params["metadata"]["wp_ref"] = str(checkout.wp_ref)[:200]
        if checkout.referral_id:
            checkout_params["client_reference_id"] = checkout.referral_id

        # Coupons (same logic as logged-in checkout)
        if checkout.coupon:
            try:
                coupon = stripe.Coupon.retrieve(checkout.coupon)
                if coupon and coupon.valid:
                    checkout_params["discounts"] = [{"coupon": checkout.coupon}]
                    checkout_params.pop("allow_promotion_codes", None)
            except stripe.StripeError:
                pass
        if "discounts" not in checkout_params and checkout.promotion_code:
            try:
                promo_codes = stripe.PromotionCode.list(code=checkout.promotion_code, active=True, limit=1)
                if promo_codes.data:
                    checkout_params["discounts"] = [{"promotion_code": promo_codes.data[0].id}]
            except stripe.StripeError:
                pass

        session = stripe.checkout.Session.create(**checkout_params)

        await db.payment_transactions.insert_one({
            "transaction_id": f"txn_{uuid.uuid4().hex[:12]}",
            "guest_email": email,
            "session_id": session.id,
            "amount": amount,
            "currency": "usd",
            "plan_type": checkout.plan_type,
            "billing_period": billing_period,
            "guest_checkout": True,
            "payment_status": "initiated",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat()
        })

        return {"checkout_url": session.url, "session_id": session.id}

    except stripe.StripeError as e:
        logger.error(f"Stripe error (guest checkout): {e}")
        raise HTTPException(status_code=500, detail="Payment service is currently unavailable. Please try again in a few minutes. If this continues, contact support@trustoffice.app.")


@router.get("/subscription/verify-payment")
async def verify_payment(session_id: str, user: dict = Depends(get_current_user)):
    """Verify a checkout session and update subscription"""
    try:
        session = stripe.checkout.Session.retrieve(session_id)

        # Ownership check: ensure the payment session belongs to the calling user.
        # Guest-checkout sessions (checkout-first) have no user_id in metadata —
        # they're verified by matching the session email to the logged-in account.
        session_user_id = session.metadata.get("user_id") if session.metadata else None
        if not session_user_id:
            guest_email = (session.metadata.get("guest_email") or "").lower() if session.metadata else ""
            if guest_email and guest_email == user["email"].lower():
                session_user_id = user["user_id"]
        if not session_user_id:
            raise HTTPException(status_code=403, detail="Payment session missing user identity — cannot verify ownership")
        if session_user_id != user["user_id"]:
            raise HTTPException(status_code=403, detail="This payment session belongs to another account")

        if session.payment_status == "paid":
            plan_type = session.metadata.get("plan_type", "monthly")
            billing_period = session.metadata.get("billing_period")
            # For legacy plans, infer billing_period from plan_type
            if not billing_period and plan_type in ("monthly", "annual"):
                billing_period = plan_type

            # Update subscription
            await db.subscriptions.update_one(
                {"user_id": user["user_id"]},
                {
                    "$set": {
                        "plan_type": plan_type,
                        "billing_period": billing_period,
                        "status": "active",
                        "stripe_subscription_id": session.subscription,
                        "updated_at": datetime.now(timezone.utc).isoformat()
                    },
                    "$unset": {
                        "gifted": "",
                        "gift_type": "",
                        "gift_start_date": "",
                        "gift_end_date": "",
                        "gifted_at": ""
                    }
                },
                upsert=True
            )

            # Update transaction
            await db.payment_transactions.update_one(
                {"session_id": session_id},
                {"$set": {"payment_status": "paid", "updated_at": datetime.now(timezone.utc).isoformat()}}
            )

            return {"status": "success", "plan_type": plan_type}

        return {"status": "pending"}

    except stripe.StripeError as e:
        logger.error(f"Stripe verification error: {e}")
        raise HTTPException(status_code=500, detail="Payment verification failed. Please try again. If the charge appears on your card, contact support@trustoffice.app.")


@router.post("/subscription/create-portal")
async def create_customer_portal(portal: PortalRequest, user: dict = Depends(get_current_user)):
    """Create a Stripe customer portal session for managing subscription"""
    sub = await get_or_create_subscription(user["user_id"])

    if not sub.get("stripe_customer_id"):
        raise HTTPException(status_code=400, detail="No billing account found. Please subscribe first.")

    try:
        session = stripe.billing_portal.Session.create(
            customer=sub["stripe_customer_id"],
            return_url=portal.return_url
        )
        return {"portal_url": session.url}
    except stripe.StripeError as e:
        logger.error(f"Stripe portal error: {e}")
        raise HTTPException(status_code=500, detail="Could not open the billing portal. Please try again. If this continues, contact support@trustoffice.app.")


@router.post("/subscription/cancel")
async def cancel_subscription(user: dict = Depends(get_current_user)):
    """Cancel subscription at end of current billing period"""
    sub = await get_or_create_subscription(user["user_id"])

    if not sub.get("stripe_subscription_id"):
        raise HTTPException(status_code=400, detail="No active subscription found. Please subscribe to a plan first at trustoffice.app/settings/billing.")

    try:
        # Cancel at period end (user keeps access until subscription ends)
        stripe_sub = stripe.Subscription.modify(
            sub["stripe_subscription_id"],
            cancel_at_period_end=True
        )

        # Stripe API 2025-03-31+ moved current_period_end onto the items.
        period_end_ts = _resolve_period_end_ts(stripe_sub)
        if not period_end_ts:
            raise stripe.StripeError(
                "Stripe did not return a billing period end; refusing to confirm a date."
            )

        cancel_date = datetime.fromtimestamp(
            period_end_ts, tz=timezone.utc
        ).strftime('%B %d, %Y')

        # Persist the scheduled cancellation immediately. Webhooks can lag; the
        # account must reflect reality in the same request that made the change.
        await db.subscriptions.update_one(
            {"user_id": user["user_id"]},
            {"$set": {
                "cancel_at_period_end": True,
                "cancel_at": datetime.fromtimestamp(period_end_ts, tz=timezone.utc).isoformat(),
                "current_period_end": datetime.fromtimestamp(period_end_ts, tz=timezone.utc).isoformat(),
                "canceled_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }}
        )

        # Send cancellation email
        await _try_send_email(
            lambda: email_service.send_subscription_canceled(
                to_email=user["email"],
                user_name=user.get("name", ""),
                access_until=cancel_date
            ),
            "cancellation email"
        )

        return {
            "status": "canceled",
            "message": f"Your subscription will be canceled on {cancel_date}. You'll have access until then.",
            "cancel_at": period_end_ts
        }
    except stripe.StripeError as e:
        logger.error(f"Stripe cancel error: {e}")
        raise HTTPException(status_code=500, detail="Could not cancel subscription. Please try again. If this continues, contact support@trustoffice.app.")


@router.post("/subscription/reactivate")
async def reactivate_subscription(user: dict = Depends(get_current_user)):
    """Reactivate a subscription that was set to cancel at period end"""
    sub = await get_or_create_subscription(user["user_id"])

    if not sub.get("stripe_subscription_id"):
        raise HTTPException(status_code=400, detail="No subscription found. Please subscribe to a plan first at trustoffice.app/settings/billing.")

    try:
        stripe.Subscription.modify(
            sub["stripe_subscription_id"],
            cancel_at_period_end=False
        )

        await db.subscriptions.update_one(
            {"user_id": user["user_id"]},
            {"$set": {"updated_at": datetime.now(timezone.utc).isoformat()}}
        )

        return {
            "status": "active",
            "message": "Your subscription has been reactivated."
        }
    except stripe.StripeError as e:
        logger.error(f"Stripe reactivate error: {e}")
        raise HTTPException(status_code=500, detail="Could not reactivate subscription. Please try again. If this continues, contact support@trustoffice.app.")


@router.post("/subscription/upgrade")
async def upgrade_subscription(user: dict = Depends(get_current_user)):
    """Upgrade from monthly to annual plan (legacy endpoint — kept for backward compat).

    New clients should use /subscription/change-plan for 3-tier changes.
    """
    sub = await get_or_create_subscription(user["user_id"])

    if not sub.get("stripe_subscription_id"):
        raise HTTPException(status_code=400, detail="No active subscription found. Please subscribe to a plan first at trustoffice.app/settings/billing.")

    # Determine current plan to find what "annual" means for them
    current_plan = sub.get("plan_type", "monthly")
    current_billing = sub.get("billing_period", "monthly" if current_plan in ("monthly", "trustee") else "annual")

    # Map to new tier system: legacy monthly/annual -> trustee
    if current_plan in ("monthly", "annual"):
        target_tier = "trustee"
    else:
        target_tier = current_plan  # keep same tier, just switch billing period

    target_price = PRICE_IDS.get((target_tier, "annual"))
    if not target_price:
        raise HTTPException(status_code=500, detail="Annual price not configured")

    try:
        stripe_sub = stripe.Subscription.retrieve(sub["stripe_subscription_id"])

        stripe.Subscription.modify(
            sub["stripe_subscription_id"],
            items=[{
                "id": stripe_sub["items"]["data"][0]["id"],
                "price": target_price
            }],
            proration_behavior="create_prorations"
        )

        await db.subscriptions.update_one(
            {"user_id": user["user_id"]},
            {"$set": {
                "plan_type": target_tier,
                "billing_period": "annual",
                "updated_at": datetime.now(timezone.utc).isoformat()
            }}
        )

        # Send upgrade email
        await _try_send_email(
            lambda: email_service.send_subscription_upgraded(
                to_email=user["email"],
                user_name=user.get("name", ""),
                old_plan=f"{current_plan} ({current_billing})",
                new_plan=f"{target_tier} (annual)"
            ),
            "upgrade email"
        )

        return {
            "status": "upgraded",
            "message": "Successfully upgraded to annual billing. You'll be charged the prorated difference.",
            "new_plan": target_tier,
            "billing_period": "annual"
        }
    except stripe.StripeError as e:
        logger.error(f"Stripe upgrade error: {e}")
        raise HTTPException(status_code=500, detail="Could not upgrade subscription. Please try again. If this continues, contact support@trustoffice.app.")


@router.post("/subscription/change-plan")
async def change_plan(request: ChangePlanRequest, user: dict = Depends(get_current_user)):
    """Change plan tier or billing period (3-tier system + WingPoint).

    Supports upgrades and downgrades between trustee/estate/advisor/wingpoint/wingpoint_trustee,
    and switching between monthly/annual billing.
    Uses Stripe proration for mid-cycle changes.
    When a preview_token is provided for same-plan billing-period switches,
    it validates the token and uses the exact proration_date from the preview
    so the charge matches the previewed amount.
    """
    valid_plans = ["trustee", "estate", "advisor", "wingpoint_trustee"]
    valid_periods = ["monthly", "annual"]

    user_doc = await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0})
    is_wingpoint = is_wingpoint_user(user_doc)

    # WingPoint permission: new access requires membership; existing on plan can switch period.
    is_wingpoint_target = request.plan_type in ("wingpoint", "wingpoint_trustee")
    if is_wingpoint_target:
        sub_check = await db.subscriptions.find_one({"user_id": user["user_id"]}, {"_id": 0, "plan_type": 1})
        current_plan = sub_check.get("plan_type", "") if sub_check else ""
        if not is_wingpoint and current_plan != request.plan_type:
            raise HTTPException(status_code=403, detail="The WingPoint plan is only available to WingPoint customers.")
        valid_plans.append("wingpoint")

    if request.plan_type not in valid_plans:
        raise HTTPException(status_code=400, detail="Invalid plan type. Choose 'trustee', 'estate', or 'advisor'.")
    if request.billing_period not in valid_periods:
        raise HTTPException(status_code=400, detail="Invalid billing period. Choose 'monthly' or 'annual'.")

    sub = await get_or_create_subscription(user["user_id"])

    if not sub.get("stripe_subscription_id"):
        raise HTTPException(status_code=400, detail="No active subscription found. Please subscribe at trustoffice.app/settings/billing.")

    # Guard parity with preview
    if sub.get("status") != "active":
        raise HTTPException(status_code=400, detail="Subscription is not active.")
    if sub.get("cancel_at_period_end"):
        raise HTTPException(status_code=400, detail="Subscription is scheduled to cancel.")

    new_price_id = PRICE_IDS.get((request.plan_type, request.billing_period))
    if not new_price_id:
        raise HTTPException(status_code=500, detail=f"Price ID not configured for {request.plan_type}/{request.billing_period}")

    # Check if already on this plan
    current_plan = sub.get("plan_type", "")
    current_billing = sub.get("billing_period", "")
    if current_plan == request.plan_type and current_billing == request.billing_period:
        raise HTTPException(status_code=400, detail=f"You are already on the {request.plan_type} {request.billing_period} plan.")

    # Trust count validation — prevent downgrade to a plan that can't support
    # the user's existing number of trusts. This check happens BEFORE the
    # Stripe Subscription.modify call so the plan change never goes through.
    # Same `>` semantics as create-checkout (2026-10-03 off-by-one fix):
    # a count EQUAL to the limit fits the plan; only exceeding it blocks.
    # count_billable_trusts: demo trusts never count against a plan change.
    trust_count = await count_billable_trusts(user["user_id"])
    trust_limit = get_trust_limit(request.plan_type, None)
    if trust_limit != float('inf') and trust_count > trust_limit:
        _plan_display_names = {"trustee": "Trustee", "estate": "Estate", "advisor": "Advisor", "wingpoint": "WingPoint"}
        plan_display_name = _plan_display_names.get(request.plan_type, request.plan_type.title())
        raise HTTPException(
            status_code=400,
            detail=f"Your account has {trust_count} trusts. The {plan_display_name} plan supports up to {int(trust_limit)}. Please select a higher tier."
        )

    # --- Required preview-token validation (same-plan billing-period switch) ---
    preview_token = getattr(request, "preview_token", None)
    proration_date = None
    if current_plan == request.plan_type:
        if not preview_token:
            raise HTTPException(status_code=400, detail="Preview token required for billing period switches. Please review the plan change again.")
        if not JWT_SECRET:
            raise HTTPException(status_code=503, detail="Service temporarily unavailable. Please try again later.")
        try:
            payload = jwt.decode(preview_token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"require": ["exp"], "verify_iat": False})
            # Verify token belongs to this user and target
            if payload.get("sub") != user["user_id"]:
                raise HTTPException(status_code=400, detail="Preview token mismatch: user.")
            if payload.get("plan") != request.plan_type or payload.get("period") != request.billing_period:
                raise HTTPException(status_code=400, detail="Preview token mismatch: plan/period.")
            # Bind to exact subscription and source plan/period at preview time
            if payload.get("stripe_subscription_id") != sub.get("stripe_subscription_id"):
                raise HTTPException(status_code=400, detail="Preview token mismatch: subscription.")
            if payload.get("from_plan") != current_plan or payload.get("from_period") != current_billing:
                raise HTTPException(status_code=400, detail="Preview token mismatch: source plan changed since preview.")
            # Strict lifetime bounds: iat not in future beyond 5s, total lifetime <=60s
            iat = payload.get("iat")
            exp = payload.get("exp")
            if not isinstance(iat, (int, float)) or not isinstance(exp, (int, float)):
                raise HTTPException(status_code=400, detail="Preview token invalid: missing timestamps.")
            now_ts = datetime.now(timezone.utc).timestamp()
            if iat > now_ts + 5:
                raise HTTPException(status_code=400, detail="Preview token invalid: issued in future.")
            if exp - iat > 60:
                raise HTTPException(status_code=400, detail="Preview token invalid: lifetime exceeds allowed maximum.")
            # Use exact proration_date from preview
            proration_date = payload.get("proration_date")
            if not isinstance(proration_date, int):
                raise HTTPException(status_code=400, detail="Preview token invalid: missing proration_date.")
        except jwt.ExpiredSignatureError:
            raise HTTPException(status_code=400, detail="Preview token has expired. Please review the plan change again.")
        except jwt.InvalidTokenError:
            raise HTTPException(status_code=400, detail="Preview token is invalid. Please review the plan change again.")

    try:
        stripe_sub = stripe.Subscription.retrieve(sub["stripe_subscription_id"])
        old_plan_label = f"{current_plan} ({current_billing})" if current_billing else current_plan
        new_plan_label = f"{request.plan_type} ({request.billing_period})"

        # Multi-item guard
        sub_items = stripe_sub.get("items", {}).get("data", [])
        if len(sub_items) != 1:
            raise HTTPException(
                status_code=400,
                detail="Your subscription has multiple items. Please contact support@trustoffice.app to change your plan."
            )

        # 2026-09-08 restructure: detect whether the CURRENT Stripe price is a
        # legacy (pre-restructure) Trustee price. If so, this change ENDS the
        # legacy rate — surface that in the confirmation response and email.
        current_price_id = None
        try:
            current_price_id = sub_items[0]["price"]["id"]
        except (KeyError, IndexError, TypeError):
            current_price_id = None
        current_plan_info_is_legacy = current_price_id in LEGACY_TRUSTEE_PRICE_IDS if current_price_id else False

        # Verify current Stripe single-item price maps to current DB plan/period (anti-swap)
        # Only relevant when a preview_token is used for same-plan switches
        # The current Stripe price is authoritative for the source state; an
        # unknown/unmapped price must never be accepted for a token-bound switch.
        if preview_token:
            mapped = PRICE_ID_TO_PLAN.get(current_price_id)
            if not mapped:
                raise HTTPException(
                    status_code=400,
                    detail="Your subscription price changed. Please contact support@trustoffice.app before switching."
                )
            mapped_plan, mapped_period = mapped
            if mapped_plan != current_plan or mapped_period != current_billing:
                raise HTTPException(
                    status_code=400,
                    detail="Preview token mismatch: subscription price changed since preview."
                )

        # Deterministic idempotency key (includes token digest for same-plan switches)
        token_digest = hashlib.sha256(preview_token.encode()).hexdigest()[:16] if preview_token else ""
        idempotency_key = f"change_plan_{user['user_id']}_{request.plan_type}_{request.billing_period}_{token_digest}"

        modify_kwargs = {
            "items": [{
                "id": sub_items[0]["id"],
                "price": new_price_id
            }],
            "proration_behavior": "create_prorations",
            "idempotency_key": idempotency_key,
        }
        if proration_date is not None:
            modify_kwargs["proration_date"] = proration_date

        stripe.Subscription.modify(
            sub["stripe_subscription_id"],
            **modify_kwargs
        )

        # Clear grandfathering only when changing to a different tier (not billing period switch within same tier)
        update_set = {
            "plan_type": request.plan_type,
            "billing_period": request.billing_period,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }
        if current_plan != request.plan_type:
            update_set["legacy_trust_limit"] = None

        await db.subscriptions.update_one(
            {"user_id": user["user_id"]},
            {"$set": update_set}
        )

        # Send upgrade/downgrade email
        await _try_send_email(
            lambda: email_service.send_subscription_upgraded(
                to_email=user["email"],
                user_name=user.get("name", ""),
                old_plan=old_plan_label,
                new_plan=new_plan_label,
                legacy_rate_notice=(
                    "Your previous plan carried a legacy rate. Changing plans ends that rate — "
                    "your subscription now bills at the current listed price for this plan."
                ) if current_plan_info_is_legacy else None
            ),
            "plan change email"
        )

        return {
            "status": "changed",
            "message": (
                f"Successfully changed to {request.plan_type} ({request.billing_period}). "
                "Proration is applied immediately and you will be charged/credited now. "
                "Note: if you were on a legacy rate, changing plans ends that rate — "
                "your subscription now bills at the current listed price."
                if current_plan_info_is_legacy else
                f"Successfully changed to {request.plan_type} ({request.billing_period}). "
                "Proration is applied immediately and you will be charged/credited now."
            ),
            "new_plan": request.plan_type,
            "billing_period": request.billing_period
        }
    except stripe.StripeError as e:
        logger.error(f"Stripe plan change error: {e}")
        raise HTTPException(status_code=500, detail="Could not change plan. Please try again or contact support@trustoffice.app.")


@router.post("/subscription/change-plan-preview", response_model=ChangePlanPreviewResponse)
async def change_plan_preview(request: ChangePlanPreviewRequest, user: dict = Depends(get_current_user)):
    """Read-only preview of changing plan tier or billing period (3-tier + WingPoint).

    Uses Stripe Invoice.create_preview with proration_behavior=create_prorations.
    Returns exact amount_due, credits, and next renewal price. Never mutates.
    Uses a short-lived signed preview token to guarantee exact proration at execution.
    """
    # --- Read-only lookup (no upsert) ---
    sub = await db.subscriptions.find_one({"user_id": user["user_id"]}, {"_id": 0})
    if not sub or not sub.get("stripe_subscription_id"):
        raise HTTPException(status_code=400, detail="No active subscription found.")
    if sub.get("status") != "active":
        raise HTTPException(status_code=400, detail="Subscription is not active.")
    if sub.get("cancel_at_period_end"):
        raise HTTPException(status_code=400, detail="Subscription is scheduled to cancel.")

    current_plan = sub.get("plan_type", "")
    current_billing = sub.get("billing_period", "")

    # --- Determine allowed targets ---
    user_doc = await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0})
    is_wingpoint = is_wingpoint_user(user_doc)

    # Allowed: current plan + standard tiers + wingpoint_trustee.
    # WingPoint added only if user is wingpoint member.
    allowed_targets = {current_plan, "trustee", "estate", "advisor", "wingpoint_trustee"}
    if is_wingpoint:
        allowed_targets.add("wingpoint")

    if request.plan_type not in allowed_targets:
        raise HTTPException(status_code=403, detail="Selected plan is not available for this account.")

    # WingPoint target requires membership
    if request.plan_type == "wingpoint" and not is_wingpoint:
        raise HTTPException(status_code=403, detail="The WingPoint plan is only available to WingPoint customers.")

    # WingPoint trustee requires being on it already OR explicit authorization
    if request.plan_type == "wingpoint_trustee" and current_plan != "wingpoint_trustee" and not is_wingpoint:
        raise HTTPException(status_code=403, detail="WingPoint Trustee plan is not available for this account.")

    if request.billing_period not in ("monthly", "annual"):
        raise HTTPException(status_code=400, detail="Invalid billing period. Choose 'monthly' or 'annual'.")

    if current_plan == request.plan_type and current_billing == request.billing_period:
        raise HTTPException(status_code=400, detail="You are already on this plan and billing period.")

    # Trust count validation (billable trusts only — demo trusts never block a
    # plan change).
    trust_count = await count_billable_trusts(user["user_id"])
    trust_limit = get_trust_limit(request.plan_type, None)
    if trust_limit != float('inf') and trust_count > trust_limit:
        _plan_display_names = {"trustee": "Trustee", "estate": "Estate", "advisor": "Advisor", "wingpoint": "WingPoint", "wingpoint_trustee": "Trustee"}
        plan_display_name = _plan_display_names.get(request.plan_type, request.plan_type.title())
        raise HTTPException(
            status_code=400,
            detail=f"Your account has {trust_count} trusts. The {plan_display_name} plan supports up to {int(trust_limit)}. Please select a higher tier."
        )

    new_price_id = PRICE_IDS.get((request.plan_type, request.billing_period))
    if not new_price_id:
        raise HTTPException(status_code=500, detail=f"Price ID not configured for {request.plan_type}/{request.billing_period}")

    try:
        stripe_sub = stripe.Subscription.retrieve(sub["stripe_subscription_id"])

        # Multi-item guard: we only support single-plan-item subscriptions today.
        sub_items = stripe_sub.get("items", {}).get("data", [])
        if len(sub_items) != 1:
            raise HTTPException(
                status_code=400,
                detail="Your subscription has multiple items. Please contact support@trustoffice.app to change your plan."
            )
        item_id = sub_items[0]["id"]

        proration_date = int(datetime.now(timezone.utc).timestamp())

        preview = stripe.Invoice.create_preview(
            customer=sub.get("stripe_customer_id"),
            subscription=sub["stripe_subscription_id"],
            subscription_details={
                "items": [{"id": item_id, "price": new_price_id}],
                "proration_date": proration_date,
                "proration_behavior": "create_prorations",
            },
        )

        preview_dict = _stripe_to_dict(preview)
        lines = preview_dict.get("lines", {}).get("data", [])
        currency = preview_dict.get("currency", "usd")

        amount_due_now = preview_dict.get("amount_due", 0)
        credit_cents = sum(
            int(line.get("amount", 0)) for line in lines
            if int(line.get("amount", 0)) < 0
        )
        next_renewal_cents = 0
        for line in lines:
            if int(line.get("amount", 0)) > 0 and not line.get("proration"):
                next_renewal_cents = int(line.get("amount", 0))
                break
        if next_renewal_cents == 0:
            next_renewal_cents = int(PLAN_AMOUNTS.get((request.plan_type, request.billing_period), 0) * 100)

        period_end = preview_dict.get("period_end")
        next_period_start = None
        if period_end:
            next_period_start = datetime.fromtimestamp(int(period_end), tz=timezone.utc).strftime("%Y-%m-%d")

        is_downgrade = amount_due_now < 0 and abs(credit_cents) > 0

        # --- Mint short-lived preview token for exact-proration execution ---
        preview_jti = str(uuid.uuid4())
        now_utc = datetime.now(timezone.utc)
        token_payload = {
            "jti": preview_jti,
            "sub": user["user_id"],
            "stripe_subscription_id": sub["stripe_subscription_id"],
            "from_plan": current_plan,
            "from_period": current_billing,
            "plan": request.plan_type,
            "period": request.billing_period,
            "proration_date": proration_date,
            "amount": amount_due_now,
            "exp": now_utc + timedelta(seconds=60),
            "iat": now_utc,
        }
        preview_token = jwt.encode(token_payload, JWT_SECRET, algorithm=JWT_ALGORITHM)

        explanation = (
            f"Switching to {request.plan_type} ({request.billing_period}) "
            f"will result in a charge of ${amount_due_now/100:.2f} now "
            f"({'including a $' + str(abs(credit_cents)/100) + ' credit' if credit_cents else 'with no credit'}). "
            f"Your next renewal will be ${next_renewal_cents/100:.2f}."
        )
        if is_downgrade:
            explanation = (
                f"Switching to {request.plan_type} ({request.billing_period}) "
                f"applies a credit of ${abs(credit_cents)/100:.2f}. "
                f"Your next renewal will be ${next_renewal_cents/100:.2f}."
            )

        return ChangePlanPreviewResponse(
            current_plan=current_plan,
            current_billing_period=current_billing or "",
            target_plan=request.plan_type,
            target_billing_period=request.billing_period,
            amount_due_now_cents=amount_due_now,
            currency=currency,
            proration_credit_cents=abs(credit_cents),
            next_renewal_price_cents=next_renewal_cents,
            next_renewal_period_start=next_period_start,
            explanation=explanation,
            is_downgrade=is_downgrade,
            preview_token=preview_token,
        )
    except stripe.StripeError as e:
        logger.error(f"Stripe preview error: {e}")
        raise HTTPException(status_code=500, detail="Could not generate preview. Please try again or contact support@trustoffice.app.")


# ==================== STRIPE WEBHOOK ====================


# ==================== STRIPE WEBHOOK EVENT HANDLERS ====================

def _stripe_get(obj, key, default=None):
    """Safely get a field from a Stripe StripeObject (which lacks .get()).

    Handles dict (via .get), list/tuple (via int index), and StripeObject
    (via getattr). Passing an int key against a list returns the indexed
    element instead of crashing with "attribute name must be string".
    """
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    if isinstance(obj, (list, tuple)) and isinstance(key, int):
        try:
            return obj[key]
        except IndexError:
            return default
    return getattr(obj, key, default)


def _stripe_to_dict(obj) -> dict:
    """Convert a Stripe StripeObject to a plain dict, recursively.

    StripeObject does NOT have .get(), .items(), or .keys(), so calling
    dict() on it fails with KeyError (it iterates integer indices).
    StripeObject.to_dict() returns a proper nested dict.  Falls back to
    {} for None/empty.
    """
    if obj is None:
        return {}
    if isinstance(obj, dict):
        return obj
    # StripeObject has a .to_dict() method that returns a plain dict
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        return obj.to_dict()
    # Last resort — try dict() for ordinary Mapping types
    try:
        return dict(obj)
    except Exception:
        return {}


def _resolve_period_end_ts(stripe_sub) -> Optional[int]:
    """Billing period end for a Stripe Subscription, across API versions.

    Stripe API 2025-03-31+ moved current_period_start/end off the Subscription
    object and onto each subscription ITEM. Older records still expose the
    top-level field. Never let a relocated field turn cancel/renewal into a 500
    (incident 2026-12-15: Jaylan's cancel committed in Stripe, then the route
    crashed on stripe_sub.current_period_end and the user saw a network error).
    """
    sub_dict = _stripe_to_dict(stripe_sub) or {}
    cpe = sub_dict.get("current_period_end")
    if cpe:
        return cpe
    for item in (sub_dict.get("items", {}) or {}).get("data", []) or []:
        if isinstance(item, dict) and item.get("current_period_end"):
            return item["current_period_end"]
    return None


def format_date(timestamp) -> Optional[str]:
    """Format a Unix timestamp (or None) as an ISO date string.

    Used by webhook email handlers to render billing/period dates.
    Returns None when timestamp is falsy (None/0).
    """
    if not timestamp:
        return None
    try:
        return datetime.fromtimestamp(int(timestamp), tz=timezone.utc).strftime("%Y-%m-%d")
    except (ValueError, TypeError, OSError):
        return None


def format_amount(cents) -> str:
    """Format an integer amount in cents as a dollar string (e.g. '79.00')."""
    try:
        return f"{int(cents) / 100:.2f}"
    except (ValueError, TypeError):
        return "0.00"


async def get_user_by_customer_id(customer_id: str):
    """Look up a user and their subscription by Stripe customer ID.

    Returns (user_dict, subscription_dict) or (None, None) if not found.
    Falls back to the subscriptions collection: guest-checkout-provisioned
    users carry stripe_customer_id on the subscription doc (the user doc may
    not have it), and lifecycle webhooks (invoice.paid, subscription.updated,
    payment_failed) MUST resolve them or renewals/dunning silently no-op.
    """
    if not customer_id:
        return None, None
    user = await db.users.find_one({"stripe_customer_id": customer_id}, {"_id": 0})
    if not user:
        # Fallback: resolve via the subscriptions doc (guest checkout path)
        sub_ref = await db.subscriptions.find_one(
            {"stripe_customer_id": customer_id},
            {"_id": 0, "user_id": 1}
        )
        if sub_ref and sub_ref.get("user_id"):
            user = await db.users.find_one({"user_id": sub_ref["user_id"]}, {"_id": 0})
    if not user:
        return None, None
    sub = await db.subscriptions.find_one({"user_id": user.get("user_id")}, {"_id": 0})
    return user, sub or {}


async def _process_referral_conversion_safe(user_id: str) -> None:
    """Process referral conversion — apply reward to referrer."""
    try:
        from routers.referrals import process_referral_conversion
        referral_result = await process_referral_conversion(user_id)
        if referral_result:
            logger.info(f"Referral conversion processed for user {user_id}: {referral_result}")
    except (ImportError, Exception) as e:
        logger.error(f"Failed to process referral conversion: {e}")


async def _provision_guest_account(session, metadata: dict, plan_type: str, billing_period: Optional[str]) -> Optional[str]:
    """Provision a user account after a guest (checkout-first) payment.

    Called from checkout.session.completed when metadata.guest_checkout == "1"
    and no user_id exists yet. Creates user + onboarding + subscription in one
    pass, then returns the new user_id so the normal post-payment flow
    (subscription activation, emails, CRM) runs unchanged.

    Idempotent: if the email already has a user (webhook redelivery), returns
    the existing user_id without duplicating anything.
    """
    email = (metadata.get("guest_email") or "").lower().strip()
    name = (metadata.get("guest_name") or "").strip()
    if not email:
        return None

    # Stripe-side email wins: the payer can EDIT the prefilled email at Stripe
    # Checkout. If they paid with a different address than the modal collected,
    # provision the account (and send the set-password link) to the address
    # that actually completed payment — otherwise receipts and login diverge.
    customer_details = _stripe_to_dict(getattr(session, "customer_details", None))
    stripe_email = (customer_details.get("email") or "").lower().strip()
    if stripe_email and stripe_email != email:
        logger.info(
            f"Guest checkout email mismatch: modal={email} stripe={stripe_email} "
            f"(session {getattr(session, 'id', '?')}) — provisioning with Stripe email"
        )
        email = stripe_email
        if not name:
            name = email.split("@")[0]

    existing = await db.users.find_one({"email": email}, {"_id": 0, "user_id": 1, "password_hash": 1})
    if existing:
        # 2026-12-02 (JOB-20261202-TO-PURCHASE-FORENSICS B1): an existing
        # PASSWORDLESS user (WingPoint-provisioned or prior guest checkout)
        # who just PAID must get a set-password email — otherwise they own an
        # active subscription and no way in (Gavic incident: $1,788 paid,
        # zero viable paths into the account). New users get this below in
        # the provisioning branch; the early return used to skip it.
        if not existing.get("password_hash"):
            import secrets as _secrets
            reset_token = _secrets.token_urlsafe(32)
            _now = datetime.now(timezone.utc)
            # Persist FIRST — a support-handover link must exist even if the
            # email channel is down.
            await db.password_resets.update_one(
                {"user_id": existing["user_id"]},
                {"$set": {
                    "token": reset_token,
                    "expires_at": (_now + timedelta(hours=72)).isoformat(),
                    "created_at": _now.isoformat(),
                }, "$setOnInsert": {"purpose": "set_password"}},
                upsert=True
            )
            frontend_url = os.environ.get("FRONTEND_URL", "")
            if frontend_url and email_service.is_configured:
                try:
                    await email_service.send_password_reset_email(
                        to_email=email,
                        user_name=email.split("@")[0],
                        reset_url=f"{frontend_url}/reset-password?token={reset_token}",
                    )
                    logger.info(f"Set-password email sent to existing passwordless buyer {email}")
                except Exception as e:
                    logger.error(f"Failed to send set-password email to existing user {email}: {e}")
            else:
                logger.error(
                    f"existing passwordless buyer {email} paid but email channel "
                    f"unavailable — set-password token persisted in password_resets "
                    f"(72h). Manual handover required."
                )
        else:
            logger.info(f"Existing user {email} has a password — no set-password email needed")
        logger.info(f"Guest checkout for existing user {email} — skipping provisioning (webhook redelivery or prior account)")
        return existing["user_id"]

    # Privileged emails can never be claimed via checkout (defense in depth —
    # guest-checkout endpoint already blocks these before Stripe sees them)
    PRIVILEGED_EMAILS = {"contact@trustoffice.app", "admin@wingpointtrusts.com", "jeff@socialize.video"}
    if email in PRIVILEGED_EMAILS:
        logger.error(f"Guest checkout attempted for privileged email {email} — blocked")
        return None

    now = datetime.now(timezone.utc).isoformat()
    new_user_id = f"user_{uuid.uuid4().hex[:12]}"
    customer_id = getattr(session, "customer", None)

    await db.users.insert_one({
        "user_id": new_user_id,
        "email": email,
        "name": name or email.split("@")[0],
        # No password yet — user sets one via the welcome email's
        # password-setup link (purpose="set_password") or "forgot password".
        "password_hash": None,
        "created_at": now,
        "created_via": "guest_checkout",
        # Stripe identity on the user doc so lifecycle webhooks resolve directly
        "stripe_customer_id": customer_id,
        # Marketing attribution from checkout metadata
        "utm_source": metadata.get("utm_source"),
        "utm_campaign": metadata.get("utm_campaign"),
        "utm_medium": metadata.get("utm_medium"),
        "referrer": metadata.get("referrer"),
        "wp_ref": metadata.get("wp_ref"),
        # Agent flags default to off; explicit opt-in required for any outbound action
        "agent_enabled": False,
        "agent_consent": False,
    })

    # Attribution stamp #1: link any matching lead to this new account so the
    # Lead -> Registered -> Subscriber funnel is tracked. Backward-compatible:
    # failures are swallowed by stamp_lead_registered (logged warning only).
    try:
        from routers.leads import stamp_lead_registered
        await stamp_lead_registered(email=email, user_id=new_user_id)
    except Exception as e:
        logger.warning(f"Failed to stamp lead as registered for {email}: {e}")

    await db.user_onboarding.insert_one({
        "user_id": new_user_id,
        "formation_date_added": False,
        "ein_entered": False,
        "trust_doc_uploaded": False,
        "ein_doc_uploaded": False,
        "beneficiaries_added": False,
        "assets_added": False,
        "minutes_generated": False,
        "calendar_set": False,
        "checklist_dismissed": False,
        "created_at": now,
        "updated_at": now,
    })

    # Subscription doc — active plan stamped by the caller right after this
    await db.subscriptions.update_one(
        {"user_id": new_user_id},
        {"$setOnInsert": {
            "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
            "user_id": new_user_id,
            "plan_type": plan_type,
            "status": "active",
            "stripe_customer_id": customer_id,
            "created_at": now,
            "updated_at": now,
        }},
        upsert=True
    )

    # Welcome + set-password email (independent of the activation email)
    try:
        frontend_url = os.environ.get("FRONTEND_URL", "")
        if frontend_url and email_service.is_configured:
            import secrets as _secrets
            reset_token = _secrets.token_urlsafe(32)
            expires_at = (datetime.now(timezone.utc) + timedelta(hours=72)).isoformat()
            await db.password_resets.update_one(
                {"user_id": new_user_id},
                {"$set": {
                    "token": reset_token,
                    "expires_at": expires_at,
                    "created_at": now,
                }, "$setOnInsert": {"purpose": "set_password"}},
                upsert=True
            )
            set_password_url = f"{frontend_url}/reset-password?token={reset_token}"
            await email_service.send_password_reset_email(
                to_email=email,
                user_name=name or email.split("@")[0],
                reset_url=set_password_url,
            )
            logger.info(f"Set-password email sent to new paid user {email}")
    except Exception as e:
        logger.error(f"Failed to send set-password email to {email}: {e}")

    logger.info(f"Guest checkout account provisioned: {email} -> {new_user_id} (plan={plan_type}/{billing_period})")
    return new_user_id


async def _send_activation_emails_safe(user: dict, plan_type: str, amount: str, session: dict) -> None:
    """Send activation email and admin purchase notification."""
    if not user or not email_service.is_configured:
        return
    try:
        stripe_sub = stripe.Subscription.retrieve(getattr(session, "subscription", None))
        next_billing = format_date(_resolve_period_end_ts(stripe_sub))
        await email_service.send_subscription_activated(
            to_email=user["email"],
            user_name=user.get("name", ""),
            plan_type=plan_type,
            amount=amount,
            next_billing_date=next_billing,
            legacy_trust_limit=10 if plan_type in ("monthly", "annual") else None
        )
        await email_service.send_admin_new_purchase_notification(
            customer_email=user["email"],
            customer_name=user.get("name", ""),
            plan_type=plan_type,
            amount=amount
        )
    except (stripe.StripeError, Exception) as e:
        logger.error(f"Failed to send activation email: {e}")


async def _mark_lead_subscribed_safe(user: dict, user_id: str) -> None:
    """Mark lead as subscribed in CRM and ensure a contact record exists."""
    if not user:
        return
    try:
        from routers.leads import mark_lead_as_subscribed
        await mark_lead_as_subscribed(email=user["email"], user_id=user_id)
    except (ImportError, Exception) as e:
        logger.error(f"Failed to mark lead as subscribed: {e}")

    # Ensure a contact record exists for the converted customer (covers
    # direct-to-checkout conversions with no lead) and carry UTM attribution
    # so the admin Conversations view can attribute the sale to an ad campaign.
    try:
        from services.contact_memory_service import upsert_contact_from_user
        await upsert_contact_from_user(user=user, user_id=user_id)
        logger.info(f"Contact ensured for converted user {user_id} ({user['email']})")
    except Exception as e:
        logger.warning(f"Failed to ensure contact for converted user {user_id}: {e}")


async def _add_to_mailercloud_safe(user: dict) -> None:
    """Move user from Mailercloud leads list to paid members list."""
    if not user:
        return
    try:
        from mailercloud_service import move_to_paid_list
        mailercloud_result = await move_to_paid_list(
            email=user["email"],
            name=user.get("name", "")
        )
        if mailercloud_result and mailercloud_result.get("success"):
            logger.info(f"Moved {user['email']} to Mailercloud paid list (removed from leads)")
            # 2026-12-03 nurture audit: stamp the lead so the converted-lead
            # sweep (background_tasks.send_nurture_drip_emails) knows the move
            # landed and won't redo it; a missing stamp triggers a retry.
            try:
                from database import db
                await db.leads.update_one(
                    {"email": user["email"]},
                    {"$set": {"mailercloud_moved_at": datetime.now(timezone.utc).isoformat()}},
                )
            except Exception as stamp_err:
                logger.warning(f"Failed to stamp mailercloud_moved_at for {user['email']}: {stamp_err}")
        else:
            logger.warning(f"Could not move {user['email']} to Mailercloud paid: {mailercloud_result}")
    except (Exception,) as e:
        logger.error(f"Failed to move to Mailercloud paid list: {e}")


async def _webhook_checkout_session_completed(event) -> None:
    """Handle Stripe webhook event: checkout.session.completed."""
    session = event.data.object
    # Stripe's StripeObject doesn't have .get() — convert metadata to a plain dict
    raw_metadata = getattr(session, "metadata", None)
    metadata = _stripe_to_dict(raw_metadata)
    user_id = metadata.get("user_id")
    plan_type = metadata.get("plan_type", "monthly")
    billing_period = metadata.get("billing_period")

    # For legacy plans, billing_period wasn't in metadata — infer from plan_type
    if not billing_period and plan_type in ("monthly", "annual"):
        billing_period = plan_type

    # ===== Checkout-first signup: provision account on first payment =====
    if not user_id and metadata.get("guest_checkout") == "1":
        user_id = await _provision_guest_account(session, metadata, plan_type, billing_period)
        if not user_id:
            logger.error(
                f"Guest checkout provisioning failed for session {getattr(session, 'id', '?')} "
                f"(email={metadata.get('guest_email')}). Payment captured but account NOT created — "
                "manual intervention required."
            )
            # Alert the admin inbox so this is visible immediately, not just in logs.
            try:
                await email_service.send_email(
                    to_email="contact@trustoffice.app",
                    subject="URGENT: Paid checkout could not provision an account",
                    html_body=(
                        f"<p>Guest checkout provisioning FAILED.</p>"
                        f"<p>Session: {getattr(session, 'id', '?')}<br>"
                        f"Email: {metadata.get('guest_email')}<br>"
                        f"Plan: {plan_type}/{billing_period}</p>"
                        f"<p>Payment was captured but no account exists. The webhook event "
                        f"was marked failed and Stripe will retry. If retries exhaust, "
                        f"provision manually via admin.</p>"
                    ),
                    tag="provisioning_alert",
                )
            except Exception as alert_err:
                logger.error(f"Failed to send provisioning-failure alert: {alert_err}")
            # Raise so the webhook dispatcher marks this event FAILED and Stripe
            # re-delivers — a paying customer must not be left without an account.
            raise RuntimeError(
                f"guest provisioning failed for session {getattr(session, 'id', '?')} "
                f"email={metadata.get('guest_email')}"
            )

    if not user_id:
        return

    # Determine if this is a legacy plan that needs grandfathering
    update_set = {
        "plan_type": plan_type,
        "billing_period": billing_period,
        "status": "active",
        "stripe_subscription_id": getattr(session, "subscription", None),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    if plan_type in ("monthly", "annual"):
        update_set["legacy_trust_limit"] = 10

    await db.subscriptions.update_one(
        {"user_id": user_id},
        {
            "$set": update_set,
            "$unset": {
                "gifted": "",
                "gift_type": "",
                "gift_start_date": "",
                "gift_end_date": "",
                "gifted_at": ""
            }
        },
        upsert=True
    )

    await db.payment_transactions.update_one(
        {"session_id": getattr(session, "id", None) or str(session)},
        {"$set": {
            "payment_status": "paid",
            # Stamp the (possibly just-provisioned) user so revenue reports and
            # payment-history lookups resolve for guest checkouts.
            "user_id": user_id,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }}
    )

    await _process_referral_conversion_safe(user_id)

    user = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    amount = str(int(PLAN_AMOUNTS.get((plan_type, billing_period), 79.00)))
    await _send_activation_emails_safe(user, plan_type, amount, session)
    await _mark_lead_subscribed_safe(user, user_id)
    await _add_to_mailercloud_safe(user)

    # ========== SUBSCRIPTION UPDATED ==========

    # Records Repository entitlement (F1 Delta, 2026-09-12): when this checkout
    # is for the repository SKU (metadata.purchase_type == "repository"), stamp
    # repository_entitled + plan on the account. Runs after the normal sub
    # grant so a customer who buys both flows in one session resolves cleanly.
    try:
        from routers.repository import handle_repository_checkout_completed
        await handle_repository_checkout_completed(metadata, session)
    except Exception as e:
        logger.error(f"repository entitlement webhook failed: {e}")


def _resolve_plan_from_price(price_id: str) -> tuple:
    """Resolve (plan_type, billing_period) from a Stripe price_id, checking legacy map."""
    plan_info = PRICE_ID_TO_PLAN.get(price_id)
    if plan_info:
        return plan_info
    legacy = LEGACY_PRICE_MAP.get(price_id)
    if legacy:
        return (legacy[0], legacy[1])
    return ("monthly", None)


async def _handle_subscription_plan_change(user: dict, sub: dict, old_price: str, new_price: str) -> None:
    """Handle a plan change in customer.subscription.updated webhook."""
    old_plan_info = _resolve_plan_from_price(old_price)
    new_plan_info = _resolve_plan_from_price(new_price)

    old_plan = old_plan_info[0]
    new_plan = new_plan_info[0]
    new_billing_period = new_plan_info[1]

    update_set = {
        "plan_type": new_plan,
        "billing_period": new_billing_period,
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    if old_price in LEGACY_PRICE_MAP and new_price in LEGACY_PRICE_MAP:
        update_set["legacy_trust_limit"] = 10

    await db.subscriptions.update_one(
        {"user_id": user["user_id"]},
        {"$set": update_set}
    )

    await _try_send_email(
        lambda: email_service.send_subscription_upgraded(
            to_email=user["email"],
            user_name=user.get("name", ""),
            old_plan=old_plan,
            new_plan=new_plan,
            legacy_rate_notice=(
                "Your previous plan carried a legacy rate. Changing plans ends that rate — "
                "your subscription now bills at the current listed price for this plan."
            ) if (old_price in LEGACY_TRUSTEE_PRICE_IDS) else None
        ),
        "upgrade email"
    )


async def _handle_subscription_cancel_scheduled(user: dict, subscription: dict) -> None:
    """Handle cancel_at_period_end change in customer.subscription.updated webhook."""
    access_until = format_date(_resolve_period_end_ts(subscription))
    await _try_send_email(
        lambda: email_service.send_subscription_canceled(
            to_email=user["email"],
            user_name=user.get("name", ""),
            access_until=access_until
        ),
        "cancellation email"
    )


async def _webhook_customer_subscription_updated(event) -> None:
    """Handle Stripe webhook event: customer.subscription.updated."""
    subscription = event.data.object
    # previous_attributes is a StripeObject (no .get()/.items()); convert to dict.
    previous_attributes = _stripe_to_dict(getattr(event.data, "previous_attributes", None))
    customer_id = _stripe_get(subscription, "customer")

    user, sub = await get_user_by_customer_id(customer_id)
    if not user:
        return {"status": "ok", "message": "User not found"}

    # Check if plan changed (upgrade)
    prev_items = (previous_attributes.get("items") or {}).get("data") or [{}]
    old_price = prev_items[0].get("price") or {}
    if isinstance(old_price, dict):
        old_price = old_price.get("id")
    new_price_obj = _stripe_get(_stripe_get(_stripe_get(_stripe_get(subscription, "items"), "data"), 0), "price")
    new_price = _stripe_get(new_price_obj, "id") if new_price_obj else None
    if old_price and new_price and old_price != new_price:
        await _handle_subscription_plan_change(user, sub, old_price, new_price)

    # Check if cancel_at_period_end changed (cancellation scheduled)
    if "cancel_at_period_end" in previous_attributes:
        if _stripe_get(subscription, "cancel_at_period_end") and not _stripe_get(previous_attributes, "cancel_at_period_end"):
            await _handle_subscription_cancel_scheduled(user, subscription)

    # ========== SUBSCRIPTION DELETED (fully canceled) ==========



async def _webhook_customer_subscription_deleted(event) -> None:
    """Handle Stripe webhook event: customer.subscription.deleted."""
    subscription = event.data.object
    customer_id = _stripe_get(subscription, "customer")
    await db.subscriptions.update_one(
        {"stripe_subscription_id": _stripe_get(subscription, "id")},
        {"$set": {
            "status": "canceled",
            "stripe_subscription_id": None,
            "updated_at": datetime.now(timezone.utc).isoformat()
        }}
    )

    # Notify the user that their subscription was canceled due to failed payment.
    # This is a Stripe-initiated deletion (after dunning), distinct from a
    # user-initiated cancellation — reassure them their data is safe.
    user, _ = await get_user_by_customer_id(customer_id)
    if user and email_service.is_configured:
        try:
            await email_service.send_subscription_canceled_payment_failed(
                to_email=user["email"],
                user_name=user.get("name", ""),
            )
        except Exception as e:
            logger.error(f"Failed to send payment-failed cancellation email: {e}")

    # ========== INVOICE PAID (renewal) ==========



def _iso_or_none(value):
    """Stripe timestamp (int) | datetime | ISO string | None -> ISO str | None."""
    from datetime import datetime, timezone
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


async def _webhook_invoice_paid(event) -> None:
    """Handle Stripe webhook event: invoice.paid."""
    invoice = event.data.object
    customer_id = _stripe_get(invoice, "customer")

    # Skip if this is the first invoice (handled by checkout.session.completed)
    if _stripe_get(invoice, "billing_reason") == "subscription_create":
        return {"status": "ok", "message": "Initial invoice, skipping"}

    user, sub = await get_user_by_customer_id(customer_id)
    if not user:
        return {"status": "ok", "message": "User not found"}

    # Ensure subscription is active and persist the freshly retrieved period end.
    # This one-line fix is required by RENEWALS-CARD-DESIGN.md so Mongo
    # current_period_end stays synchronized with Stripe renewal payments.
    # See TrustOfficeApp/docs/RENEWALS-CARD-DESIGN.md § "Verified ground truth".
    current_period_end_from_stripe = None
    try:
        stripe_sub = stripe.Subscription.retrieve(_stripe_get(invoice, "subscription"))
        cpe_ts = _resolve_period_end_ts(stripe_sub)
        current_period_end_from_stripe = _iso_or_none(cpe_ts)
    except Exception as e:
        logger.error(f"Failed to retrieve subscription for period_end update: {e}")

    update_fields = {
        "status": "active",
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    if current_period_end_from_stripe:
        update_fields["current_period_end"] = current_period_end_from_stripe

    await db.subscriptions.update_one(
        {"user_id": user["user_id"]},
        {"$set": update_fields}
    )

    # Record renewal payment transaction (BUG FIX: renewals were never logged, causing revenue undercount)
    billing_reason = _stripe_get(invoice, "billing_reason")
    if billing_reason == "subscription_cycle":
        amount_paid = _stripe_get(invoice, "amount_paid", 0)
        # Stripe stores amounts in cents; payment_transactions stores dollars
        renewal_amount = amount_paid / 100 if amount_paid else 0
        invoice_id = _stripe_get(invoice, "id", None) or str(invoice)
        plan_type = (sub or {}).get("plan_type", "monthly")
        billing_period = (sub or {}).get("billing_period", "monthly")

        # Idempotency: upsert by invoice_id so duplicate webhook deliveries don't double-count
        await db.payment_transactions.update_one(
            {"session_id": invoice_id},
            {"$set": {
                "transaction_id": f"renewal_{invoice_id}",
                "user_id": user["user_id"],
                "session_id": invoice_id,
                "amount": renewal_amount,
                "currency": "usd",
                "plan_type": plan_type,
                "billing_period": billing_period,
                "payment_status": "paid",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )

    # Send renewal email
    if email_service.is_configured and billing_reason == "subscription_cycle":
        try:
            # Reuse already-fetched subscription for next billing date
            next_billing = format_date(_resolve_period_end_ts(stripe_sub))
            amount = format_amount(_stripe_get(invoice, "amount_paid", 0))
            plan_type = sub.get("plan_type", "monthly")

            await email_service.send_subscription_renewed(
                to_email=user["email"],
                user_name=user.get("name", ""),
                plan_type=plan_type,
                amount=amount,
                next_billing_date=next_billing
            )
        except Exception as e:
            logger.error(f"Failed to send renewal email: {e}")

    # ========== INVOICE PAYMENT FAILED ==========



async def _webhook_invoice_payment_failed(event) -> None:
    """Handle Stripe webhook event: invoice.payment_failed."""
    invoice = event.data.object
    customer_id = _stripe_get(invoice, "customer")

    user, sub = await get_user_by_customer_id(customer_id)
    if user:
        # Update subscription status
        await db.subscriptions.update_one(
            {"stripe_customer_id": customer_id},
            {"$set": {
                "status": "past_due",
                "updated_at": datetime.now(timezone.utc).isoformat()
            }}
        )

        # Send payment failed email
        if email_service.is_configured:
            try:
                amount = format_amount(_stripe_get(invoice, "amount_due", 0))
                next_attempt = _stripe_get(invoice, "next_payment_attempt")
                retry_date = format_date(next_attempt) if next_attempt else None

                await email_service.send_payment_failed(
                    to_email=user["email"],
                    user_name=user.get("name", ""),
                    amount=amount,
                    retry_date=retry_date
                )
            except Exception as e:
                logger.error(f"Failed to send payment failed email: {e}")




async def _webhook_invoice_created(event) -> None:
    """Handle Stripe webhook event: invoice.created.
    Apply pending referral credits to the referrer's invoice."""
    from routers.referrals import apply_pending_credits_to_invoice

    invoice = event.data.get("object", {})
    customer_id = invoice.get("customer")
    invoice_id = invoice.get("id")

    if not customer_id or not invoice_id:
        return

    # Skip if this is the first invoice (creation invoice, handled by checkout)
    if invoice.get("billing_reason") == "subscription_create":
        return

    # Find the user by Stripe customer ID
    sub = await db.subscriptions.find_one(
        {"stripe_customer_id": customer_id},
        {"_id": 0, "user_id": 1, "billing_period": 1, "plan_type": 1}
    )

    if not sub:
        return

    user_id = sub["user_id"]
    billing_period = sub.get("billing_period", "monthly")

    try:
        result = await apply_pending_credits_to_invoice(user_id, invoice_id, billing_period)
        if result.get("applied", 0) > 0:
            logger.info(f"Applied {result['applied']} referral credits to invoice {invoice_id} for user {user_id}")
    except Exception as e:
        logger.error(f"Failed to apply referral credits to invoice {invoice_id}: {e}")


async def _webhook_charge_refunded(event) -> None:
    """Handle Stripe webhook event: charge.refunded.
    Claw back referral credits if the refunded charge belongs to a referee."""
    from routers.referrals import clawback_credit

    charge = event.data.get("object", {})
    customer_id = charge.get("customer")

    if not customer_id:
        return

    # Find the user by Stripe customer ID
    sub = await db.subscriptions.find_one(
        {"stripe_customer_id": customer_id},
        {"_id": 0, "user_id": 1}
    )

    if not sub:
        return

    referee_user_id = sub["user_id"]

    try:
        result = await clawback_credit(referee_user_id, reason="referee_refunded")
        if result.get("clawed_back"):
            logger.info(f"Clawed back credit for referee {referee_user_id}: {result}")
    except Exception as e:
        logger.error(f"Failed to claw back referral credit for referee {referee_user_id}: {e}")


WEBHOOK_EVENT_DISPATCH = {
    "checkout.session.completed": _webhook_checkout_session_completed,
    "customer.subscription.updated": _webhook_customer_subscription_updated,
    "customer.subscription.deleted": _webhook_customer_subscription_deleted,
    "invoice.paid": _webhook_invoice_paid,
    "invoice.payment_failed": _webhook_invoice_payment_failed,
    "invoice.created": _webhook_invoice_created,
    "charge.refunded": _webhook_charge_refunded,
}

@router.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    """Handle Stripe webhook events for subscription lifecycle"""
    payload = await request.body()
    sig_header = request.headers.get("stripe-signature")

    try:
        event = stripe.Webhook.construct_event(payload, sig_header, STRIPE_WEBHOOK_SECRET)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid webhook payload. This endpoint is for Stripe webhooks only.")
    except stripe.SignatureVerificationError:
        raise HTTPException(status_code=400, detail="Invalid webhook signature. The request could not be verified as coming from Stripe.")

    # Check if this event was already processed
    event_id = event.id
    if event_id:
        existing = await db.webhook_events.find_one({"event_id": event_id})
        if existing:
            if existing.get("status") == "completed":
                return JSONResponse(content={"status": "already_processed"})
            # "failed"/"processing": retry is real — reset to processing so the
            # handler runs again (a failed guest-provisioning event MUST be
            # retried or a paying customer is left without an account).
            await db.webhook_events.update_one(
                {"event_id": event_id},
                {"$set": {"status": "processing", "retry_count": (existing.get("retry_count") or 0) + 1}}
            )
            logger.info(f"Webhook event {event_id} found in status '{existing.get('status')}' — reprocessing (retry #{existing.get('retry_count', 0) + 1})")
        else:
            await db.webhook_events.insert_one({
                "event_id": event_id,
                "type": event.type,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "status": "processing"
            })

    event_type = event.type
    logger.info(f"Stripe webhook received: {event_type}")
    try:
        handler = WEBHOOK_EVENT_DISPATCH.get(event_type)
        if handler:
            await handler(event)
        else:
            logger.info(f"Unhandled webhook event type: {event_type}")

    except Exception as e:
        if event_id:
            error_msg = f"{type(e).__name__}: {e}\n{traceback.format_exc()}"
            await db.webhook_events.update_one(
                {"event_id": event_id},
                {"$set": {"status": "failed", "error": error_msg[:2000]}}
            )
        raise

    # Mark the event as completed
    if event_id:
        await db.webhook_events.update_one(
            {"event_id": event_id},
            {"$set": {"status": "completed", "processed_at": datetime.now(timezone.utc).isoformat()}}
        )

    return {"status": "ok", "event_type": event_type}

