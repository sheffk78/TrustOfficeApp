"""Live precious-metals reference prices for Trust Assistant.

Jeff directive (2026-12-28): the assistant SHOULD help members value metals
holdings using live data, with an explicit note that the figure is an estimate
and the trustee must independently decide.

Why this exists and why it is shaped this way:

The council recommended deferring live pricing. That advice was aimed at a
different thing -- a MODEL inventing a gold price from its training data.
That is hallucination in a legal document and it must never happen.

A *retrieved* price is a third thing entirely: a number pulled from an
external feed, carrying the provider's name and the provider's timestamp.
The provenance of that number is the data provider, not the model. A price
stamped "gold-api.com, 2026-12-28T20:07:22Z" is not an estimate by Trust
Assistant; it is a citation. That distinction is the whole reason this
module is allowed to exist.

Hard rules encoded here (do not relax these):
  1. NEVER fabricate a price. On fetch failure return ok=False and let the
     caller tell the member we could not reach a price source. An invented
     number here would end up in minutes and in a signed document.
  2. ALWAYS carry source + timestamp + staleness back to the caller so the
     UI and the minutes text can state where the number came from.
  3. This module only REPORTS. It never writes a value to Schedule A and
     never puts a number into minutes text on its own authority -- the
     member adopts it explicitly, which the caller enforces.
  4. Cache briefly. Spot moves intraday but a value recorded in minutes is
     as-of a valuation date anyway; a short TTL keeps repeated chat turns
     from hammering a free public endpoint.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from httpx import AsyncClient as _AsyncClient

logger = logging.getLogger(__name__)

# gold-api.com: no API key, no quota, sub-second timestamps. Verified live
# 2026-12-28 (XAU 3590.57, XAG 41.83, XPT 1384.65, XPD 924.25 USD).
_PRIMARY = "https://api.gold-api.com/price/{symbol}"

# Independent second source used only to sanity-check the primary. PAXG is a
# gold-backed token that tracks spot; observed within 0.6% of the primary.
_CROSSCHECK_URL = (
    "https://api.coingecko.com/api/v3/simple/price?ids=pax-gold&vs_currencies=usd"
)

SYMBOLS = {
    "gold": "XAU",
    "silver": "XAG",
    "platinum": "XPT",
    "palladium": "XPD",
}

OUNCE_GRAMS = 31.1034768

# 10 minutes: long enough that a multi-turn valuation conversation hits the
# network once, short enough that an intraday swing is still roughly current.
TTL_SECONDS = 600

_cache: Dict[str, Dict[str, Any]] = {}


class MetalsPriceError(Exception):
    """Raised when a price genuinely cannot be retrieved."""


def _grams_to_troy_oz(grams: float) -> float:
    return grams / OUNCE_GRAMS


async def fetch_spot(metal: str, *, use_cache: bool = True) -> Dict[str, Any]:
    """Fetch one metal's spot price in USD per troy ounce.

    Returns {metal, symbol, usd_per_troy_ounce, source, as_of, cached, age_s}.
    Raises MetalsPriceError when no honest number is available.
    """
    key = metal.strip().lower()
    if key not in SYMBOLS:
        raise MetalsPriceError(
            f"No live price source for {metal!r}. "
            f"Supported metals: {', '.join(sorted(SYMBOLS))}."
        )

    now = time.time()
    hit = _cache.get(key)
    if use_cache and hit and (now - hit["_ts"]) < TTL_SECONDS:
        return {**hit["payload"], "cached": True, "age_s": int(now - hit["_ts"])}

    symbol = SYMBOLS[key]
    try:
        async with _AsyncClient(timeout=10.0) as c:
            r = await c.get(_PRIMARY.format(symbol=symbol))
            r.raise_for_status()
            data = r.json()
    except Exception as exc:
        # Deliberately do NOT fall back to a stale cache beyond TTL or to a
        # guessed number. A missing price is recoverable; a wrong one is not.
        logger.warning("metals price fetch failed for %s: %s", key, exc)
        raise MetalsPriceError(
            f"Could not reach a live price source for {key} right now."
        ) from exc

    price = data.get("price")
    if not isinstance(price, (int, float)) or price <= 0:
        raise MetalsPriceError(f"Price source returned no usable price for {key}.")

    payload = {
        "metal": key,
        "symbol": symbol,
        "usd_per_troy_ounce": float(price),
        "source": "gold-api.com",
        "as_of": data.get("updatedAt") or datetime.now(timezone.utc).isoformat(),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    _cache[key] = {"_ts": now, "payload": payload}
    return {**payload, "cached": False, "age_s": 0}


async def crosscheck_gold(sanity_pct: float = 3.0) -> Dict[str, Any]:
    """Compare the primary gold price against an independent source.

    Purely diagnostic: it lets the assistant say the number is corroborated,
    and lets us notice a broken feed instead of quoting it for months.
    """
    primary = await fetch_spot("gold")
    try:
        async with _AsyncClient(timeout=10.0) as c:
            r = await c.get(_CROSSCHECK_URL)
            r.raise_for_status()
            other = r.json()["pax-gold"]["usd"]
    except Exception as exc:
        logger.info("gold crosscheck unavailable: %s", exc)
        return {
            "ok": False,
            "reason": "crosscheck source unavailable",
            "primary_usd_per_troy_ounce": primary["usd_per_troy_ounce"],
        }

    p = primary["usd_per_troy_ounce"]
    diff_pct = abs(p - other) / other * 100
    return {
        "ok": diff_pct <= sanity_pct,
        "primary_usd_per_troy_ounce": p,
        "crosscheck_source": "coingecko PAXG",
        "crosscheck_usd_per_troy_ounce": other,
        "difference_pct": round(diff_pct, 2),
    }


async def estimate_holding(
    metal: str,
    *,
    troy_ounces: Optional[float] = None,
    grams: Optional[float] = None,
    price_override: Optional[float] = None,
) -> Dict[str, Any]:
    """Value a metals holding from live (or member-supplied) prices.

    price_override exists because a member may insist on a specific price or
    date (e.g. a fiscal-period-end value). When supplied, it is used and
    labelled as member-supplied -- never blended with the live feed.
    """
    if troy_ounces is None and grams is None:
        raise MetalsPriceError("Supply either troy_ounces or grams.")

    qty_oz = (
        float(troy_ounces)
        if troy_ounces is not None
        else _grams_to_troy_oz(float(grams))
    )
    if qty_oz <= 0:
        raise MetalsPriceError("Quantity must be greater than zero.")

    if price_override is not None:
        unit = float(price_override)
        basis = "member_supplied_price"
        source = "member"
        as_of = datetime.now(timezone.utc).date().isoformat()
        cached = False
    else:
        spot = await fetch_spot(metal)
        unit = float(spot["usd_per_troy_ounce"])
        basis = "live_spot"
        source = str(spot["source"])
        as_of = str(spot["as_of"])
        cached = bool(spot["cached"])

    return {
        "ok": True,
        "metal": metal.strip().lower(),
        "quantity_troy_ounces": round(qty_oz, 4),
        "price_basis": basis,
        "usd_per_troy_ounce": round(unit, 2),
        "estimated_value_usd": round(qty_oz * unit, 2),
        "price_source": source,
        "price_as_of": as_of,
        "cached": cached,
        # Surfaced verbatim into minutes text. Wording is deliberate: it
        # attributes the number to a source and disclaims appraisal status.
        "disclaimer": (
            "Estimated value only, based on a reference price from "
            f"{source} as of {as_of}. This is not an appraisal. The trustee "
            "must independently evaluate and decide the value to record."
        ),
    }


def market_note(estimate: Dict[str, Any]) -> str:
    """One-line provenance + disclaimer for embedding in a chat reply or
    a minutes sentence. Kept separate so callers cannot accidentally emit
    the number without its basis."""
    return (
        f"{estimate['quantity_troy_ounces']:g} troy oz {estimate['metal']} "
        f"@ ${estimate['usd_per_troy_ounce']:,.2f}/oz "
        f"({estimate['price_basis'].replace('_', ' ')}, "
        f"{estimate['price_source']} as of {estimate['price_as_of']}) "
        f"= ${estimate['estimated_value_usd']:,.2f}. Estimate only, not an "
        f"appraisal; trustee must verify and decide."
    )
