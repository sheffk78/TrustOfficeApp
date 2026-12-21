"""Regression: cancel/renewal must not 500 on Stripe API 2025-03-31+ shapes.

Incident 2026-12-15 (jaylan.haley@gmail.com, user_22d525cf301c):
POST /api/subscription/cancel applied cancel_at_period_end=True in Stripe,
then crashed at subscriptions.py `stripe_sub.current_period_end` — the live
API version returns that field on each subscription ITEM, not the Subscription.
Three attempts in 12s = three Stripe mutations, three 500s, zero confirmation
emails, user-facing "Network error". The cancel itself had succeeded.

Pins:
  1. period-end resolver handles old (top-level) and new (item-level) shapes,
     plus StripeObject / ListObject rather than plain dicts.
  2. cancel route returns 200 with the correct human-readable end date and
     persists the scheduled cancellation in the same request.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from routers import subscriptions as subs


TS = 1799267027  # 2027-01-06T20:23:47Z — Jaylan's actual period end


class TestResolvePeriodEnd:
    def test_top_level_legacy_shape(self):
        assert subs._resolve_period_end_ts({"current_period_end": TS}) == TS

    def test_item_level_new_shape(self):
        sub = {"items": {"data": [{"current_period_end": TS}]}}
        assert subs._resolve_period_end_ts(sub) == TS

    def test_item_level_multiple_items(self):
        sub = {"items": {"data": [{"current_period_end": None}, {"current_period_end": TS}]}}
        assert subs._resolve_period_end_ts(sub) == TS

    def test_stripeobject_not_plain_dict(self):
        # StripeObject has to_dict(); items is a ListObject. .get() on it raises.
        obj = MagicMock()
        obj.to_dict.return_value = {"items": {"data": [{"current_period_end": TS}]}}
        assert subs._resolve_period_end_ts(obj) == TS

    def test_missing_returns_none(self):
        assert subs._resolve_period_end_ts({}) is None
        assert subs._resolve_period_end_ts({"items": {"data": []}}) is None
        assert subs._resolve_period_end_ts(None) is None

    def test_top_level_wins_when_both(self):
        sub = {"current_period_end": 1, "items": {"data": [{"current_period_end": TS}]}}
        assert subs._resolve_period_end_ts(sub) == 1


def _new_api_sub():
    """Exact live shape: no top-level current_period_end."""
    return SimpleNamespace(to_dict=lambda: {
        "id": "sub_x",
        "cancel_at_period_end": True,
        "items": {"data": [{"current_period_end": TS}]},
    })


class TestCancelRouteNewApiShape:
    @pytest.mark.asyncio
    async def test_cancel_returns_200_and_date(self):
        fake_db = MagicMock()
        fake_db.subscriptions.update_one = AsyncMock()
        user = {"user_id": "user_22d525cf301c", "email": "jaylan.haley@gmail.com", "name": "HAJO Junction Trust"}
        sub = {"stripe_subscription_id": "sub_1U1XpTJE7N1BszdfaAJcjzIn", "status": "active"}
        email = MagicMock()
        email.send_subscription_canceled = AsyncMock()

        with patch.object(subs.stripe.Subscription, "modify", return_value=_new_api_sub()), \
             patch.object(subs, "db", fake_db), \
             patch.object(subs, "email_service", email), \
             patch.object(subs, "get_or_create_subscription", AsyncMock(return_value=sub)):
            result = await subs.cancel_subscription(user)

        assert result["status"] == "canceled"
        assert result["cancel_at"] == TS
        assert "January 06, 2027" in result["message"]
        # cancellation persisted in-request (webhook lag must not hide it)
        fields = fake_db.subscriptions.update_one.call_args[0][1]["$set"]
        assert fields["cancel_at_period_end"] is True
        assert fields["cancel_at"].startswith("2027-01-06")
        # confirmation email actually requested with the right date
        kwargs = email.send_subscription_canceled.call_args.kwargs
        assert kwargs["access_until"] == "January 06, 2027"
        assert kwargs["to_email"] == "jaylan.haley@gmail.com"

    @pytest.mark.asyncio
    async def test_missing_period_end_does_not_crash_with_attributeerror(self):
        fake_db = MagicMock()
        fake_db.subscriptions.update_one = AsyncMock()
        sub = {"stripe_subscription_id": "sub_x", "status": "active"}
        empty = SimpleNamespace(to_dict=lambda: {"id": "sub_x", "items": {"data": []}})
        with patch.object(subs.stripe.Subscription, "modify", return_value=empty), \
             patch.object(subs, "db", fake_db), \
             patch.object(subs, "get_or_create_subscription", AsyncMock(return_value=sub)):
            with pytest.raises(Exception) as exc:
                await subs.cancel_subscription({"user_id": "u1", "email": "a@b.com"})
        # must be a controlled HTTP error, not AttributeError
        assert not isinstance(exc.value, AttributeError)
        assert getattr(exc.value, "status_code", None) == 500
