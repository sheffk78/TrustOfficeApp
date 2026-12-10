"""2026-12-10 Kenneth data-hygiene directive — CRM booking webhook contract:

1. meet_link from the booking app lands on the lead doc (meeting_url) so the
   reminder emails hand the client a REAL join link.
2. A booking by an email with an existing user/subscription account stamps
   customer_status + customer_user_id and moves the lead to customer_booked
   (converted leads are never demoted).
3. Existing-lead updates keep working unchanged otherwise.
"""
import sys
import types
import importlib.util
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# Same CLEANUP CONTRACT as test_booking_lead_push.py: stubs are REPLACED in
# sys.modules and restored at file end so full-suite collection stays safe.
_saved_modules = {k: sys.modules.get(k) for k in ('routers', 'routers.admin', 'email_service')}

_routers_pkg = types.ModuleType("routers")
_routers_pkg.__path__ = [str(BACKEND / "routers")]
_admin_stub = types.ModuleType("routers.admin")
_admin_stub.require_admin = lambda *a, **k: None
sys.modules["routers"] = _routers_pkg
sys.modules["routers.admin"] = _admin_stub

_email_svc_mod = types.ModuleType("email_service")
_email_svc_mod.email_service = types.SimpleNamespace(send_email=lambda *a, **k: None)
sys.modules["email_service"] = _email_svc_mod

_SPEC = importlib.util.spec_from_file_location(
    "leads_isolated_hygiene",
    BACKEND / "routers" / "leads.py",
)
leads_mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(leads_mod)


async def _noop(*a, **k):
    return None


def _fake_request(body):
    class _Req:
        async def json(self):
            return body

    return _Req()


def _make_db(existing=None, user=None, sub=None, inserted=None, updated=None):
    """Fake db: leads, users, subscriptions, lead_activities."""

    class _Leads:
        async def find_one(self, q):
            if existing is not None and (q.get("email") or q.get("lead_id")):
                return existing
            return None

        async def insert_one(self, doc):
            if inserted is not None:
                inserted.append(doc)

        async def update_one(self, q, update):
            if updated is not None:
                updated["q"], updated["set"] = q, update.get("$set", {})

    class _Users:
        async def find_one(self, q, projection=None):
            return user

    class _Subs:
        async def find_one(self, q, projection=None):
            if q.get("user_id") and sub and sub.get("user_id") == q.get("user_id"):
                return sub
            if "email" in q and sub and sub.get("email") == q.get("email"):
                return sub
            return None

    class _Acts:
        async def insert_one(self, doc):
            pass

    class _DB:
        leads = _Leads()
        users = _Users()
        subscriptions = _Subs()
        lead_activities = _Acts()

    return _DB()


def _booking_body(extra=None):
    body = {
        "event": "booked_call",
        "brand": "trustoffice",
        "email": "hygiene@test.io",
        "name": "Hygiene Test",
        "start": "2026-10-05T16:00:00+00:00",
        "event_type": "governance-consultation",
        "event_id": "bh-hygiene-1",
        "booking_confirmed": False,
        "phone": "8125551234",
        "notes": "irrevocable trust approvals",
    }
    body.update(extra or {})
    return body


@pytest.mark.asyncio
async def test_meet_link_stored_and_forwarded(monkeypatch):
    """New lead from booking app with meet_link → meeting_url on the doc."""
    inserted = []
    monkeypatch.setattr(leads_mod, "db", _make_db(inserted=inserted))
    monkeypatch.setattr(leads_mod, "notify_new_lead", _noop)
    monkeypatch.setattr(leads_mod, "record_lead_capture", _noop)

    res = await leads_mod.booking_webhook(
        _fake_request(_booking_body({"meet_link": "https://meet.google.com/xyz-abcd-efg"}))
    )
    assert res["success"] is True
    doc = inserted[0]
    assert doc["meeting_url"] == "https://meet.google.com/xyz-abcd-efg"
    # Lead without an account behind it stays a plain booked lead.
    assert doc["stage"] == "booked"
    assert "customer_status" not in doc


@pytest.mark.asyncio
async def test_customer_stamped_on_new_lead(monkeypatch):
    """Booker's email already has a registered account → customer_booked."""
    inserted = []
    monkeypatch.setattr(
        leads_mod, "db",
        _make_db(
            inserted=inserted,
            user={"user_id": "usr_1", "email": "hygiene@test.io"},
            sub={"user_id": "usr_1", "status": "active"},
        ),
    )
    monkeypatch.setattr(leads_mod, "notify_new_lead", _noop)
    monkeypatch.setattr(leads_mod, "record_lead_capture", _noop)
    # create_notification binds the real shared db at module import; the test
    # fake never provides `.notifications`, so stub the hook like the others.
    monkeypatch.setattr(leads_mod, "create_notification", _noop)

    res = await leads_mod.booking_webhook(_fake_request(_booking_body()))
    assert res["success"] is True
    doc = inserted[0]
    assert doc["customer_status"] == "active"
    assert doc["customer_user_id"] == "usr_1"
    assert doc["stage"] == "customer_booked"


@pytest.mark.asyncio
async def test_registered_not_active_still_customer_flag(monkeypatch):
    """Account exists but no active sub → status 'registered'."""
    inserted = []
    monkeypatch.setattr(
        leads_mod, "db",
        _make_db(inserted=inserted, user={"user_id": "usr_2", "email": "hygiene@test.io"}),
    )
    monkeypatch.setattr(leads_mod, "notify_new_lead", _noop)
    monkeypatch.setattr(leads_mod, "record_lead_capture", _noop)
    monkeypatch.setattr(leads_mod, "create_notification", _noop)

    await leads_mod.booking_webhook(_fake_request(_booking_body()))
    doc = inserted[0]
    assert doc["customer_status"] == "registered"
    assert doc["customer_user_id"] == "usr_2"
    assert doc["stage"] == "customer_booked"


@pytest.mark.asyncio
async def test_customer_stamped_on_existing_lead_not_demoted(monkeypatch):
    """Returning booker who is a converted customer: flagged, NOT demoted."""
    updated = {}
    existing = {
        "lead_id": "lead_existing",
        "email": "hygiene@test.io",
        "stage": "converted",
        "score": 90,
        "subscription_status": "active",
    }
    monkeypatch.setattr(
        leads_mod, "db",
        _make_db(
            existing=existing, updated=updated,
            user={"user_id": "usr_1", "email": "hygiene@test.io"},
            sub={"user_id": "usr_1", "status": "active"},
        ),
    )
    monkeypatch.setattr(leads_mod, "_log_activity", _noop)
    monkeypatch.setattr(leads_mod, "record_lead_capture", _noop)

    res = await leads_mod.booking_webhook(_fake_request(_booking_body({"booking_confirmed": False})))
    assert res["success"] is True
    assert res["is_returning"] is True
    s = updated["set"]
    assert s["customer_status"] == "active"
    assert s["customer_user_id"] == "usr_1"
    assert "stage" not in s, "converted stage must never be demoted"


@pytest.mark.asyncio
async def test_meet_link_update_overrides_never_blank(monkeypatch):
    """meet_link on the wire updates meeting_url; empty string must not blank it."""
    updated = {}
    existing = {
        "lead_id": "lead_existing",
        "email": "hygiene@test.io",
        "stage": "booked",
        "meeting_url": "https://meet.google.com/keep-this",
    }
    monkeypatch.setattr(
        leads_mod, "db",
        _make_db(existing=existing, updated=updated),
    )
    monkeypatch.setattr(leads_mod, "_log_activity", _noop)
    monkeypatch.setattr(leads_mod, "record_lead_capture", _noop)

    # Empty meet_link (Meet creation failed on the booking app) → no overwrite.
    await leads_mod.booking_webhook(_fake_request(_booking_body({"meet_link": ""})))
    assert "meeting_url" not in updated["set"]

    # A fresh link gets stored.
    await leads_mod.booking_webhook(
        _fake_request(_booking_body({"meet_link": "https://meet.google.com/new-link"}))
    )
    assert updated["set"]["meeting_url"] == "https://meet.google.com/new-link"


# ---- Restore sys.modules (see CLEANUP CONTRACT above) ----
for _k, _v in _saved_modules.items():
    if _v is None:
        sys.modules.pop(_k, None)
    else:
        sys.modules[_k] = _v
