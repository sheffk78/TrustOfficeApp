#!/usr/bin/env python3
"""
Real AI usage metering (2026-12-20).

WHY THIS EXISTS
---------------
Before this module, every AI call was costed with a flat guess:

    COST_PER_CALL_CENTS = {"chat": 0.05, "minutes-draft": 0.5, ...}

and the OpenRouter client threw away the `usage` block from every response.
`check_monthly_budget()` then summed those invented numbers, so the monthly
kill-switch fired on an estimate with no relationship to the actual invoice.
A subscriber could also drive very different spend per call — a 12-message
history with a long trust context costs many times a one-line question — while
being recorded identically.

WHAT THIS DOES
--------------
Records the token counts the provider actually reports, prices them, and keeps a
platform-wide daily spend total that a global ceiling can enforce.

Two records per call:
  * per-user  -> ai_usage_tracking  (existing collection, now carries real tokens)
  * platform  -> ai_platform_usage  (one row per UTC day, summed across all users)

Pricing is per million tokens, in cents, defaulting to the TrustOffice default
model. Anything unknown falls back to conservative values rather than zero —
under-counting is the failure mode that lets a runaway bill through.
"""
import logging
import os
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# ==================== PRICING ====================
# USD per 1M tokens, from the OpenRouter catalog (verified 2026-12-20):
#   deepseek/deepseek-v4.1-flash  $0.05 in / $0.48 out
#   google/gemini-3.8-flash       $0.825 in / $4.125 out
# Stored as USD/Mtok so it can be compared against the catalog directly, then
# converted to cents on write.
PRICE_USD_PER_MTOK = {
    "deepseek/deepseek-v4.1-flash": (0.05, 0.48),
    "google/gemini-3.8-flash": (0.825, 4.125),
    "google/gemini-2.5-pro": (1.25, 10.00),
    "deepseek/deepseek-v3.2": (0.26, 0.38),
}
# Unknown model: assume the pricier of the configured models. Guessing low is how
# you get a surprise invoice.
_FALLBACK_PRICE_USD_PER_MTOK = (0.825, 4.125)

DEFAULT_MODEL = os.environ.get(
    "OPENROUTER_DEFAULT_MODEL", "deepseek/deepseek-v4.1-flash"
)


def price_cents(model: Optional[str], prompt_tokens: int, completion_tokens: int) -> float:
    """Cost in cents for one call. Never returns negative; never silently zero
    for a call that carried tokens."""
    pin, pout = PRICE_USD_PER_MTOK.get(model or "", _FALLBACK_PRICE_USD_PER_MTOK)
    usd = (max(0, prompt_tokens) / 1_000_000.0) * pin + (
        max(0, completion_tokens) / 1_000_000.0
    ) * pout
    return usd * 100.0


# ==================== RECORDING ====================


def _today_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


async def record_real_usage(
    db,
    user_id: str,
    endpoint: str,
    model: Optional[str],
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> float:
    """Record one call's real token usage. Returns the cost in cents.

    Best-effort: metering must never break a user's request, so every failure is
    logged and swallowed. The caller already got a successful model response.
    """
    cost_cents = price_cents(model, prompt_tokens, completion_tokens)
    now = datetime.now(timezone.utc)
    today = _today_start().isoformat()

    try:
        await db.ai_usage_tracking.update_one(
            {"user_id": user_id, "endpoint": endpoint, "date": today},
            {
                "$inc": {
                    "count": 1,
                    "estimated_cost_cents": cost_cents,
                    "prompt_tokens": int(prompt_tokens or 0),
                    "completion_tokens": int(completion_tokens or 0),
                },
                "$set": {"last_request_at": now.isoformat(), "model": model},
            },
            upsert=True,
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(f"per-user usage record failed (non-fatal): {exc}")

    try:
        await db.ai_platform_usage.update_one(
            {"date": today},
            {
                "$inc": {
                    "calls": 1,
                    "prompt_tokens": int(prompt_tokens or 0),
                    "completion_tokens": int(completion_tokens or 0),
                    "cost_cents": cost_cents,
                },
                "$set": {"last_request_at": now.isoformat()},
            },
            upsert=True,
        )
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(f"platform usage record failed (non-fatal): {exc}")

    return cost_cents


# ==================== GLOBAL DAILY CEILING ====================

# Default platform-wide daily AI spend ceiling, in cents. $2.00/day.
# At deepseek-v4.1-flash rates ($0.05 in / $0.48 out per Mtok) that is roughly
# 4 million output tokens — far above legitimate usage for a small subscriber
# base, but it stops a runaway loop in well under an hour.
DEFAULT_DAILY_SPEND_CAP_CENTS = 200


def daily_spend_cap_cents() -> int:
    try:
        return int(os.environ.get("AI_DAILY_SPEND_CAP_CENTS", DEFAULT_DAILY_SPEND_CAP_CENTS))
    except (TypeError, ValueError):
        return DEFAULT_DAILY_SPEND_CAP_CENTS


async def platform_spend_today_cents(db) -> float:
    """Total platform AI spend so far today, in cents."""
    try:
        doc = await db.ai_platform_usage.find_one({"_id": 0, "date": _today_start().isoformat()})
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning(f"platform spend read failed (non-fatal): {exc}")
        return 0.0
    try:
        return float((doc or {}).get("cost_cents", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


async def check_platform_daily_ceiling(db):
    """Raise 503 when the platform has spent its daily AI allowance.

    This is the backstop that per-user caps cannot provide: it does not care how
    many accounts exist. Per-user limits bound what one subscriber can do; this
    bounds what the whole day can cost.
    """
    from fastapi import HTTPException

    cap = daily_spend_cap_cents()
    if cap <= 0:
        return  # explicitly disabled (cap of zero = no ceiling)
    spent = await platform_spend_today_cents(db)
    if spent >= cap:
        logger.error(
            f"AI_DAILY_SPEND_CAP tripped: spent {spent:.2f}c of {cap}c today — "
            f"denying AI calls until UTC midnight"
        )
        raise HTTPException(
            status_code=503,
            detail=(
                "The Trust Assistant has reached its daily usage allowance. "
                "It will be available again tomorrow. If you need help now, "
                "please contact support."
            ),
        )
