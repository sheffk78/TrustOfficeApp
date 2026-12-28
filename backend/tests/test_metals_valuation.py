"""Tests for live metals valuation (Jeff directive 2026-12-28).

The directive: Trust Assistant SHOULD help members value metals holdings from
live market data, with a note that the figure is an estimate the trustee must
independently verify.

The council wanted this deferred, fearing model-hallucinated prices in a legal
document. That fear is correct and these tests encode the distinction:
a price RETRIEVED from a named source with a timestamp is a citation, not a
guess. The non-negotiable rule is that we never invent one.
"""
import asyncio

import pytest

from services import metals_prices as mp

TRUST_ID = "trust_3f8a1c92"


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------- price fetch

def test_live_gold_price_is_real_and_sourced():
    spot = run(mp.fetch_spot("gold", use_cache=False))
    assert spot["usd_per_troy_ounce"] > 100
    assert spot["usd_per_troy_ounce"] < 100_000
    assert spot["source"] == "gold-api.com"
    assert spot["as_of"]  # must never be empty — provenance is the point
    assert spot["symbol"] == "XAU"


def test_all_supported_metals_return_prices():
    for metal in ("gold", "silver", "platinum", "palladium"):
        spot = run(mp.fetch_spot(metal, use_cache=False))
        assert spot["usd_per_troy_ounce"] > 0, metal
        assert spot["source"] == "gold-api.com"


def test_unknown_metal_refuses_instead_of_inventing():
    """The single most important test in this file. A fabricated price would
    end up in signed minutes."""
    with pytest.raises(mp.MetalsPriceError) as ei:
        run(mp.fetch_spot("unobtanium"))
    assert "No live price source" in str(ei.value)


def test_fetch_failure_raises_rather_than_returning_stale_or_guessed():
    """Simulate a dead endpoint: must raise, never fall back to a number."""
    orig = mp._PRIMARY
    mp._PRIMARY = "https://127.0.0.1:9/nope/{symbol}"
    mp._cache.clear()
    try:
        with pytest.raises(mp.MetalsPriceError):
            run(mp.fetch_spot("gold", use_cache=False))
    finally:
        mp._PRIMARY = orig
        mp._cache.clear()


# ------------------------------------------------------------- calculations

def test_quantity_times_price_arithmetic():
    est = run(mp.estimate_holding("gold", troy_ounces=10, price_override=2000))
    assert est["quantity_troy_ounces"] == 10
    assert est["usd_per_troy_ounce"] == 2000
    assert est["estimated_value_usd"] == 20_000


def test_grams_convert_at_the_correct_troy_rate():
    """100g of gold is 3.2151 troy oz. Using 28.35 (avoirdupois) or 31.25
    (a common sloppy figure) would misvalue the holding."""
    est = run(mp.estimate_holding("gold", grams=100, price_override=2000))
    assert abs(est["quantity_troy_ounces"] - 3.2151) < 0.001
    assert abs(est["estimated_value_usd"] - 6430.2) < 1.0


def test_member_supplied_price_is_labelled_as_such():
    est = run(mp.estimate_holding("silver", troy_ounces=100, price_override=35))
    assert est["price_basis"] == "member_supplied_price"
    assert est["price_source"] == "member"
    assert est["estimated_value_usd"] == 3500


def test_live_price_is_labelled_as_live():
    est = run(mp.estimate_holding("gold", troy_ounces=1))
    assert est["price_basis"] == "live_spot"
    assert est["price_source"] == "gold-api.com"


def test_zero_or_negative_quantity_rejected():
    for bad in (0, -5):
        with pytest.raises(mp.MetalsPriceError):
            run(mp.estimate_holding("gold", troy_ounces=bad))


def test_missing_quantity_rejected():
    with pytest.raises(mp.MetalsPriceError):
        run(mp.estimate_holding("gold"))


# ----------------------------------------------------------- disclaimer text

def test_disclaimer_names_source_and_denies_appraisal_status():
    est = run(mp.estimate_holding("gold", troy_ounces=1))
    d = est["disclaimer"].lower()
    assert "not an appraisal" in d
    assert "estimate" in d
    assert "trustee" in d          # the decision is the trustee's
    assert est["price_source"] in est["disclaimer"]


def test_market_note_never_prints_a_number_without_its_basis():
    """Every figure must carry source + date, so a member cannot read a bare
    dollar amount with no provenance."""
    est = run(mp.estimate_holding("gold", troy_ounces=2, price_override=1500))
    note = mp.market_note(est)
    assert "$3,000.00" in note or "3,000.00" in note
    assert "member supplied price" in note
    assert "trustee must verify and decide" in note


# ------------------------------------------------------------ action handler

def _ctx():
    class Ctx:
        user_id = "u_test"
        trust_id = TRUST_ID
        user = None
    return Ctx()


@pytest.fixture(scope="module")
def handler():
    import actions_seed
    return actions_seed._chat_value_metals


def test_action_returns_estimate_with_next_step(handler):
    r = run(handler({"metal": "gold", "troy_ounces": 12}, _ctx()))
    assert r["success"] is True
    assert r["estimate"]["estimated_value_usd"] > 12 * 100
    assert "update-schedule-a-asset" in r["next_step"]
    assert "Do not record without explicit confirmation" in r["next_step"]


def test_action_reports_failure_for_unsupported_metal(handler):
    r = run(handler({"metal": "copper", "troy_ounces": 1}, _ctx()))
    assert r["success"] is False
    assert "No live price source" in r["error"]
    assert "price you supply" in r["hint"]


def test_action_requires_a_metal(handler):
    r = run(handler({}, _ctx()))
    assert r["success"] is False
    assert "Which metal" in r["error"]


# ---------------------------------------------------------- registry wiring

def test_intent_registered_as_read_only():
    """If this ever becomes a write intent, a price lookup would raise an
    approval card — wrong UX and wrong semantics."""
    from action_registry import ACTION_REGISTRY, get_action
    a = get_action("value_metals")
    assert a is not None, "value_metals missing from ACTION_REGISTRY"
    assert a["requires_write"] is False
    assert a["confirmation_required"] is False
    names = [f["name"] for f in a["fields"]]
    assert "metal" in names


def test_handler_registered_in_action_layer():
    import actions_seed  # noqa: F401  (import registers the action)
    from action_layer import ACTIONS
    assert "value-metals-holding" in ACTIONS


def test_intent_is_read_only_in_chat_service_sets():
    import chat_service as cs
    assert "value_metals" in cs.ACTION_INTENTS
    assert "value_metals" in cs.SAFE_INTENTS


# ------------------------------------------------- message parsing (fallback)

@pytest.mark.parametrize(
    "message,metal,oz,grams",
    [
        ("What is my gold worth right now?", "gold", None, None),
        ("I have 12 one-ounce gold bars, what are they worth?", "gold", 12, None),
        ("How much are 200 ounces of silver worth?", "silver", 200, None),
        ("How much would 100 grams of gold be worth?", "gold", None, 100),
        ("1 kilo of silver", "silver", None, 1000),
        ("gold 2 kg", "gold", None, 2000),
        ("I own five troy ounces of palladium", "palladium", 5, None),
        ("silver 40 oz", "silver", 40, None),
        ("Price my platinum", "platinum", None, None),
    ],
)
def test_parse_extracts_metal_and_quantity(message, metal, oz, grams):
    got = mp.parse_metals_request(message)
    assert got.get("metal") == metal
    assert got.get("troy_ounces") == (float(oz) if oz is not None else None)
    assert got.get("grams") == (float(grams) if grams is not None else None)


def test_parse_never_invents_a_quantity():
    """"a dozen gold eagles" states a count but no weight or fineness. Guessing
    12 troy oz would be a fabricated valuation input."""
    got = mp.parse_metals_request("a dozen gold eagles")
    assert got.get("metal") == "gold"
    assert "troy_ounces" not in got
    assert "grams" not in got


def test_parse_ignores_non_metals_questions():
    assert mp.parse_metals_request("What is my rental property worth?") == {}


def test_parse_does_not_read_a_stated_valuation_as_a_quantity():
    """'gold is worth 45000' is a value to RECORD, not 45000 oz. Treating it as
    a quantity would produce an absurd billion-dollar estimate."""
    got = mp.parse_metals_request("My gold is worth 45000, update my Schedule A")
    assert "troy_ounces" not in got
    assert "grams" not in got
