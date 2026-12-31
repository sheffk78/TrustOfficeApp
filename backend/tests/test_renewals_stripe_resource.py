"""Regression: the renewals card must survive a Stripe resource that has no converter.

Production failure (6 occurrences, first 2026-11-23):
  AttributeError: 'get' is a dict method, but a Subscription is not a dict.
  Use .to_dict() to convert it.
at routers/admin_api.py -> _build_renewal_row -> sub_dict.get("customer")

_stripe_sub_to_dict() returned the RAW Stripe resource when every conversion path
failed. stripe 17+ raises AttributeError on .get() rather than returning None, so
the whole /api/admin-api/subscriptions/renewals endpoint 500'd.

The stub below mimics stripe 17 exactly: .get() raises the same AttributeError,
and no convert_to_dict/to_dict helper exists.
"""
import os
import sys
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.admin_api import _stripe_sub_to_dict  # noqa: E402


class Stripe17Subscription:
    """Stripe 17 resource: dict-like by key, but .get() is not a data method."""

    def __init__(self, data):
        self._data = data

    def __getitem__(self, key):
        return self._data[key]

    def __getattr__(self, name):
        if name == "get":
            raise AttributeError(
                "'get' is a dict method, but a Subscription is not a dict. "
                "Use .to_dict() to convert it. Docs: "
                "https://github.com/stripe/stripe-python#working-with-api-resources")
        raise AttributeError(name)

    def keys(self):
        return self._data.keys()


def test_raw_resource_never_escapes_as_an_object():
    """The defect: a raw resource reaching a .get() call."""
    sub = Stripe17Subscription({"id": "sub_123", "customer": "cus_abc", "status": "active"})
    result = _stripe_sub_to_dict(sub)
    assert isinstance(result, dict), f"expected a dict, got {type(result).__name__}"
    # And the failing call from production now works:
    assert result.get("customer") == "cus_abc"


def test_preserves_fields_the_renewals_row_needs():
    sub = Stripe17Subscription({
        "id": "sub_123", "customer": "cus_abc", "status": "past_due",
        "current_period_end": 1798761600, "cancel_at_period_end": False,
    })
    row_dict = _stripe_sub_to_dict(sub)
    assert row_dict["id"] == "sub_123"
    assert row_dict["status"] == "past_due"
    assert row_dict.get("cancel_at_period_end") is False


def test_converter_is_preferred_when_available():
    """If .to_dict() works, use it — don't hand-roll the attribute copy."""

    class Convertible:
        def to_dict(self):
            return {"id": "sub_ok", "customer": "cus_ok"}

    assert _stripe_sub_to_dict(Convertible()) == {"id": "sub_ok", "customer": "cus_ok"}


def test_plain_dict_passes_through_untouched():
    payload = {"id": "sub_dict", "customer": "cus_dict"}
    assert _stripe_sub_to_dict(payload) is payload


def test_none_stays_none():
    assert _stripe_sub_to_dict(None) is None


def test_unusable_object_degrades_to_none_not_an_object():
    """Nothing readable at all -> None, so callers' `or {}` guard applies."""

    class Opaque:
        def keys(self):
            raise TypeError("not a mapping")

        def __getitem__(self, k):
            raise KeyError(k)

    assert _stripe_sub_to_dict(Opaque()) is None


# --------------------------------------------------------------------------- #
# Nested resources. An independent review found these were NOT covered, and the
# first version of the fix (a SHALLOW attribute copy) still raised the same
# production AttributeError one level deeper: `items` survived as a raw resource,
# so items.get("data") blew up in _resolve_period_end_ts and again in the
# plan_type/billing_period derivation. These tests pin the deep conversion.
# --------------------------------------------------------------------------- #

def test_nested_items_are_converted_not_copied_raw():
    """`items` must be a real dict/list, not another Stripe resource.

    Faithful to production: the nested items and price are themselves Stripe
    RESOURCES, not plain dicts. A shallow copy passes them through raw and
    items.get("data") raises the same AttributeError as the original 500 — which
    is exactly what an independent review reproduced against the first fix.
    """
    sub = Stripe17Subscription({
        "id": "sub_nested", "customer": "cus_nested", "status": "active",
        "items": Stripe17Subscription({
            "object": "list",
            "data": [Stripe17Subscription({
                "id": "si_1",
                "current_period_end": 1798761600,
                "price": Stripe17Subscription({"id": "price_abc", "unit_amount": 1900}),
            })],
        }),
    })
    out = _stripe_sub_to_dict(sub)
    assert isinstance(out["items"], dict), type(out["items"])
    assert isinstance(out["items"]["data"], list)
    item = out["items"]["data"][0]
    assert isinstance(item, dict), "nested item must be a plain dict"
    # the exact call sites that raised in review
    assert item.get("current_period_end") == 1798761600
    assert item.get("price", {}).get("id") == "price_abc"


def test_resolve_period_end_survives_resource_with_only_items():
    """Newer Stripe (2025-03-31+) moved current_period_end to the item level.
    _resolve_period_end_ts must read it without a .get() AttributeError."""
    from routers.admin_api import _resolve_period_end_ts

    sub = Stripe17Subscription({
        "id": "sub_item_level", "customer": "cus_x", "status": "active",
        "items": Stripe17Subscription({
            "data": [Stripe17Subscription({"id": "si_1", "current_period_end": 1798761600})],
        }),
    })
    sub_dict = _stripe_sub_to_dict(sub)
    assert _resolve_period_end_ts(sub_dict) == 1798761600


def test_deep_conversion_does_not_recurse_forever():
    """A self-referential structure must terminate, not hang the endpoint."""
    payload = {"id": "sub_cycle", "customer": "cus_y"}
    sub = Stripe17Subscription(payload)
    payload["self"] = sub  # cycle
    out = _stripe_sub_to_dict(sub)
    assert isinstance(out, dict)
    assert out["id"] == "sub_cycle"

