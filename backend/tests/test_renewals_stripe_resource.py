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


def test_plain_dict_is_copied_faithfully():
    """A dict input must come back equal — with the same values, no field loss.

    Identity is deliberately NOT asserted: input is re-walked by _deep_plain so any
    Stripe resource nested inside it gets converted too. Callers only read the
    result, so a faithful copy is the contract; returning the caller's own object
    was how the raw-resource leak got in.
    """
    payload = {"id": "sub_dict", "customer": "cus_dict"}
    out = _stripe_sub_to_dict(payload)
    assert out == payload
    assert out is not payload


def test_a_dict_holding_a_nested_resource_is_still_converted():
    """The concrete leak: a plain dict wrapping a raw Stripe resource."""
    sub = {"id": "sub_wrap", "items": Stripe17Subscription({
        "data": [Stripe17Subscription({"id": "si_1", "current_period_end": 1798761600})],
    })}
    out = _stripe_sub_to_dict(sub)
    assert isinstance(out["items"], dict)
    assert out["items"]["data"][0].get("current_period_end") == 1798761600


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


# --------------------------------------------------------------------------- #
# Hostile Mappings. An independent review of the first deep-conversion version
# found `for k, v in list(obj.items())` unpacked OUTSIDE the try, so a Mapping
# whose items() yields junk let ValueError escape to the endpoint — i.e. the
# recursion meant to stop 500s could itself 500. These pin the closed hole.
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("junk", [
    [(1, 2, 3)],              # 3-tuple -> "too many values to unpack"
    [(1,)],                   # 1-tuple -> "not enough values"
    ["ab"],                   # a bare string unpacks into two chars
    [None],                   # not iterable
    [42],                     # not iterable
])
def test_junk_items_never_escape_as_an_exception(junk):
    class JunkMapping(dict):
        def items(self):
            return iter(junk)

        # keep keyed access meaningful so the guard's fallback is exercisable
        def keys(self):
            return ["id"]

        def __getitem__(self, k):
            return "sub_fallback" if k == "id" else None

    out = _stripe_sub_to_dict(JunkMapping())
    # Whatever it decides, it must not raise. A dict or None are both acceptable;
    # the caller guards with `or {}`.
    assert out is None or isinstance(out, dict)


def test_junk_items_falls_back_to_keyed_access():
    """The guard must still recover usable data when items() is unusable."""

    class JunkMapping(dict):
        def items(self):
            return iter([object()])

        def keys(self):
            return ["id", "customer"]

        def __getitem__(self, k):
            return {"id": "sub_recovered", "customer": "cus_1"}.get(k)

    out = _stripe_sub_to_dict(JunkMapping())
    assert isinstance(out, dict)
    assert out.get("id") == "sub_recovered"


def test_same_object_under_two_sibling_keys_is_not_dropped():
    """Stripe expands one object under several keys (customer + customer_details).

    A globally-shared seen-set silently dropped the second occurrence — data loss
    inside the function written to prevent data loss. Independence of siblings is
    the contract.
    """
    customer = Stripe17Subscription({"id": "cus_shared", "email": "a@b.c"})
    sub = Stripe17Subscription({
        "id": "sub_sib", "customer": customer, "customer_details": customer,
    })
    out = _stripe_sub_to_dict(sub)
    assert out["customer"]["id"] == "cus_shared"
    assert out["customer_details"]["id"] == "cus_shared", \
        "second reference to the same object was dropped as if it were a cycle"


def test_deeply_expanded_stripe_object_is_not_truncated():
    """The depth cap is a stack guard, not a shaping tool.

    An adversarial review showed a cap of 6 silently dropped
    product.default_price.recurring.interval — depth 8 on a real expansion chain.
    Losing the billing interval off a renewal row is exactly the kind of quiet
    wrongness this endpoint cannot afford.
    """
    interval = Stripe17Subscription({"interval": "year"})
    default_price = Stripe17Subscription({"id": "dp", "recurring": interval})
    product = Stripe17Subscription({"id": "prod", "default_price": default_price})
    price = Stripe17Subscription({"id": "price_d", "product": product})
    item = Stripe17Subscription({"id": "si_d", "price": price})
    sub = Stripe17Subscription({
        "id": "sub_dep", "items": Stripe17Subscription({"data": [item]}),
    })
    out = _stripe_sub_to_dict(sub)
    assert out["items"]["data"][0]["price"]["product"]["default_price"][
        "recurring"]["interval"] == "year"


def test_a_real_cycle_is_still_cut():
    """Path-tracking must not weaken the cycle guard it replaced."""
    payload = {"id": "sub_cycle2"}
    sub = Stripe17Subscription(payload)
    payload["self"] = sub
    out = _stripe_sub_to_dict(sub)
    assert isinstance(out, dict) and out["id"] == "sub_cycle2"


def test_renewal_row_fields_survive_a_deep_stripe_shaped_resource():
    """Every field _build_renewal_row reads must come through the conversion."""
    sub = Stripe17Subscription({
        "id": "sub_live", "customer": "cus_live", "status": "active",
        "trial_end": 1798761600, "cancel_at_period_end": True,
        "current_period_end": 1798761600,
        "items": Stripe17Subscription({
            "data": [Stripe17Subscription({
                "id": "si_1",
                "price": Stripe17Subscription({
                    "id": "price_x", "unit_amount": 1900,
                    "recurring": Stripe17Subscription({"interval": "month"}),
                }),
            })],
        }),
    })
    out = _stripe_sub_to_dict(sub)
    for field in ("id", "customer", "status", "trial_end",
                  "current_period_end", "cancel_at_period_end"):
        assert field in out, f"{field} lost by conversion"
    # 4 levels of nesting: sub -> items -> data[] -> price -> recurring
    assert out["items"]["data"][0]["price"]["recurring"]["interval"] == "month"

