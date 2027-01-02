#!/usr/bin/env python3
"""
Acceptance-session regression tests (2026-12-23, kit).

These four defects were all found by driving the LIVE assistant on a freshly
seeded disposable trust — none were covered by the existing suite, which is
why 2699 green tests coexisted with a broken approve button.

1. `_validate_type` raised bare TypeError; every caller catches only
   ActionError → an LLM-shaped type mismatch escaped as HTTP 500.
2. `contribute_asset_preview` / `asset_preview` mapped the card's numeric
   `ownership_pct` into `notes` (declared string) → TypeError on approve.
3. `AssetCategory("Financial Account")` raised ValueError and both chat
   handlers silently fell back to `other_property`, so contributed bank
   accounts were filed under "other".
4. `confirm_action` flipped the card to "approved" BEFORE executing, and an
   exception escaping the executor left the card stuck "approved" with no
   record and no retry path.

Pure-unit where possible so these run without a live server.
Run: .venv/bin/python -m pytest tests/test_acceptance_session_20261223.py -q
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("JWT_SECRET", "acceptance-regression-secret-not-prod")
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27999")
os.environ.setdefault("DB_NAME", "trustoffice_acceptance_regression")
os.environ["RATE_LIMIT_DISABLED"] = "1"
os.environ["MAILERCLOUD_API_KEY"] = ""
os.environ["DISCORD_WEBHOOK_URL"] = ""
os.environ["POSTMARK_SERVER_TOKEN"] = ""

import pytest

from action_layer import (
    Action,
    ActionError,
    F,
    validate_params,
)
from models import AssetCategory

# The action registry is populated by importing actions_seed (the @action
# decorator registers on import). Without this, get_action() returns None and
# the assertions test nothing.
import actions_seed  # noqa: F401


# ---------------------------------------------------------------- defect 1

def _action(**fields):
    return Action(
        name="test-action",
        description="test",
        write=False,
        trust_scoped=False,
        surfaces=("chat",),
        fields=list(fields.values()),
        handler=None,
    )


def test_type_mismatch_raises_action_error_not_typeerror():
    """A bad type must surface as ActionError (400), never bare TypeError (500)."""
    act = _action(notes=F("notes", "string"))
    with pytest.raises(ActionError) as exc:
        validate_params(act, {"notes": 100})
    assert exc.value.code == "action_params_invalid"
    assert "notes" in exc.value.detail


def test_type_mismatch_is_not_a_typeerror():
    """The regression was specifically 'catch ActionError misses it'."""
    act = _action(notes=F("notes", "string"))
    try:
        validate_params(act, {"notes": 100})
    except ActionError:
        pass
    except TypeError:  # pragma: no cover - this is the bug
        pytest.fail("validate_params leaked bare TypeError; callers 500")


# ---------------------------------------------------------------- defect 2

@pytest.mark.parametrize("card_type", ["contribute_asset_preview", "asset_preview"])
def test_ownership_pct_maps_to_number_field_not_notes(card_type):
    """ownership_pct must not be routed into the string `notes` field."""
    from routers.chat import ACTION_EXECUTION_MAP

    field_map = ACTION_EXECUTION_MAP[card_type]["field_map"]
    assert field_map.get("ownership_pct") == "ownership_pct", (
        f"{card_type} still maps ownership_pct to {field_map.get('ownership_pct')}"
    )


@pytest.mark.parametrize("action_name", ["contribute-property-to-trust", "add-schedule-a-asset"])
def test_asset_actions_declare_ownership_pct_as_number(action_name):
    from action_layer import get_action

    act = get_action(action_name)
    assert act is not None, f"{action_name} not registered"
    spec = {f.name: f for f in act.fields}
    assert "ownership_pct" in spec, f"{action_name} drops ownership_pct"
    assert spec["ownership_pct"].type == "number"


def test_ownership_pct_survives_validation_as_number():
    from action_layer import get_action

    act = get_action("contribute-property-to-trust")
    out = validate_params(act, {"description": "Chase savings", "ownership_pct": 100})
    assert out["ownership_pct"] == 100


# ---------------------------------------------------------------- defect 3

@pytest.mark.parametrize(
    "label,expected",
    [
        ("Financial Account", "financial_accounts"),
        ("financial_account", "financial_accounts"),
        ("Financial", "financial_accounts"),
        ("bank account", "financial_accounts"),
        ("Chase savings", "financial_accounts"),
        ("Real Property", "real_property"),
        ("real_estate", "real_property"),
        ("business_interests", "business_interests"),
        ("Business Interest", "business_interests"),
        ("Digital Assets", "digital_assets"),
        ("Intellectual Property", "intellectual_property"),
        ("Notes Receivable", "notes_receivable"),
        ("Other", "other_property"),
    ],
)
def test_asset_category_coerces_display_labels(label, expected):
    got = AssetCategory.coerce(label)
    assert got is not None, f"{label!r} was not recognized"
    assert got.value == expected


def test_asset_category_coerce_passthrough_and_empty():
    assert AssetCategory.coerce(AssetCategory.real_property) is AssetCategory.real_property
    assert AssetCategory.coerce(None) is None
    assert AssetCategory.coerce("") is None


def test_unrecognized_category_still_falls_back_not_crashes():
    """coerce() returns None for junk; callers keep the other_property default."""
    assert AssetCategory.coerce("banana hammock") is None


# ---------------------------------------------------------------- defect 4

def test_confirm_action_rolls_card_back_when_executor_raises():
    """
    The executor is wrapped so an escaping exception becomes a clean failure
    and the card returns to pending. Verified structurally: the source must
    contain the guard, since the alternative is a 500 with a stranded card.
    """
    import inspect

    from routers import chat as chat_router

    src = inspect.getsource(chat_router.confirm_action)
    assert "_execute_approved_action" in src
    # the executor call must sit inside a try/except
    call_idx = src.index("execution_result = await _execute_approved_action")
    pre = src[:call_idx]
    assert pre.rstrip().endswith("try:"), (
        "confirm_action calls the executor outside a try block — an exception "
        "will strand the card at 'approved' with no record"
    )
    assert "except Exception" in src[call_idx:], "no guard after the executor call"
    # and the failure envelope must be success=False so the rollback fires
    tail = src[call_idx:]
    assert '"success": False' in tail


# ---------------------------------------------------------------- defect 5

def test_every_underscored_minutes_type_resolves_to_itself():
    """
    normalize_minutes_type_value() collapses underscores to spaces, so
    "acceptance_of_property" became "acceptance of property", missed the
    valid-enum check, missed the alias table, and was reported unresolvable —
    every underscored MinutesType therefore silently fell back to "general".
    A valid enum value must round-trip to itself.
    """
    from minutes_type_normalizer import resolve_minutes_type
    from models import MinutesType

    valid = tuple(m.value for m in MinutesType)
    failures = []
    for member in MinutesType:
        resolved, caveat = resolve_minutes_type(member.value, valid_types=valid)
        if resolved is None:
            failures.append((member.value, resolved))
        elif resolved != member.value and not caveat:
            # A substitution is acceptable ONLY when the normalizer reports it
            # (the documented aliases annual_review/quarterly_review -> the
            # member-facing type). A silent change is the bug.
            failures.append((member.value, resolved))
    assert not failures, f"valid enum values did not resolve: {failures}"


def test_acceptance_of_property_is_not_downgraded_to_general():
    """The exact value the seeded asset-contribution card emits."""
    from minutes_type_normalizer import resolve_minutes_type
    from models import MinutesType

    valid = tuple(m.value for m in MinutesType)
    for raw in ("acceptance_of_property", "Acceptance of Property"):
        resolved, caveat = resolve_minutes_type(raw, valid_types=valid)
        assert resolved == "acceptance_of_property", f"{raw!r} -> {resolved!r}"
        assert caveat is None


# ---------------------------------------------------------------- defect 7

def test_document_templates_resolve_from_human_phrasing():
    """
    Twelve minutes templates were declared, specced and field-gated but had no
    alias, so a member asking for one resolved to None (refused) or to a
    general shell. The template existed; there was no way to ask for it.

    Each case is a phrase a trustee would actually type, not the enum value.
    """
    from minutes_type_normalizer import resolve_minutes_type
    from models import MinutesType

    valid = tuple(m.value for m in MinutesType)
    cases = {
        "acceptance_of_property": "accept the property into trust",
        "change_of_situs": "change the trust situs",
        "designation_of_beneficiaries": "designate beneficiaries",
        "investment_policy": "adopt an investment policy",
        "power_of_attorney": "grant power of attorney",
        "real_estate_lease": "lease trust property",
        "business_interest_acquisition": "buy a business interest",
        "fiscal_year_election": "elect a fiscal year",
        "tax_filing_authorization": "authorize a tax preparer",
        "emergency_ratification": "ratify an emergency action",
        "disposition_of_asset": "sell trust property",
        "appointment_additional_trustee": "appoint an additional trustee",
    }
    for expected, phrase in cases.items():
        resolved, _ = resolve_minutes_type(phrase, valid_types=valid)
        assert resolved == expected, f"{phrase!r} -> {resolved!r}, wanted {expected!r}"


def test_article_variants_resolve_without_an_alias_per_sentence():
    """"the"/"a"/"an" are stripped on a second pass, so phrasing variants hit
    the same alias instead of needing a table entry per sentence."""
    from minutes_type_normalizer import resolve_minutes_type
    from models import MinutesType

    valid = tuple(m.value for m in MinutesType)
    for phrase, expected in [
        ("change the trust situs", "change_of_situs"),
        ("accept the property into trust", "acceptance_of_property"),
        ("appoint a additional trustee", "appointment_additional_trustee"),
    ]:
        resolved, _ = resolve_minutes_type(phrase, valid_types=valid)
        assert resolved == expected, f"{phrase!r} -> {resolved!r}"


def test_article_stripping_cannot_collide():
    """The article-insensitive index is a plain dict, so two aliases that
    differ only by "the"/"a"/"an" would silently overwrite each other and
    route a document type to the wrong template. Assert that cannot happen."""
    from minutes_type_normalizer import MINUTES_TYPE_ALIASES, _strip_articles

    seen: dict[str, set[str]] = {}
    for key, target in MINUTES_TYPE_ALIASES.items():
        seen.setdefault(_strip_articles(key), set()).add(target)
    collisions = {k: v for k, v in seen.items() if len(v) > 1}
    assert not collisions, f"article-stripped alias collision: {collisions}"


def test_unrecognized_type_still_refuses_rather_than_downgrading():
    """The alias work must not turn the resolver permissive: gibberish has to
    keep returning None so chat.py can surface the unresolved-type caveat
    instead of quietly producing a general shell."""
    from minutes_type_normalizer import resolve_minutes_type
    from models import MinutesType

    valid = tuple(m.value for m in MinutesType)
    resolved, _ = resolve_minutes_type("banana meeting", valid_types=valid)
    assert resolved is None


def test_underscore_fallback_does_not_shadow_documented_aliases():
    """
    The underscore fallback was briefly placed before the alias table, which
    made "Quarterly Review" resolve to quarterly_review instead of the
    documented "quarterly". Aliases must win.
    """
    from minutes_type_normalizer import resolve_minutes_type
    from models import MinutesType

    valid = tuple(m.value for m in MinutesType)
    resolved, caveat = resolve_minutes_type("Quarterly Review", valid_types=valid)
    assert resolved == "quarterly"
    assert caveat and "quarterly" in caveat


# ---------------------------------------------------------------- defect 6

def test_confirm_response_reports_pending_when_execution_failed():
    """
    The confirm endpoint rolled the card back to "pending" in Mongo when the
    write failed, but the HTTP response still said action_status="approved".
    Live prod 2026-12-23: 9 cards carried confirmation_status="approved" with
    execution_result.success=false, and clients that trusted the response
    rendered them as approved.

    Source-level guard: the response must correct action_status on failure.
    """
    import pathlib

    src = pathlib.Path(__file__).resolve().parents[1].joinpath("routers/chat.py").read_text()
    marker = 'response["execution_result"] = execution_result'
    idx = src.index(marker)
    window = src[idx:idx + 900]
    assert 'execution_result.get("success") is False' in window, (
        "failure path does not correct action_status in the HTTP response"
    )
    assert 'response["action_status"] = "pending"' in window, (
        "failed execution still reports action_status=approved"
    )

