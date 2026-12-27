"""Tests for the TrustOffice lead-pipeline fixes (2026-09-17 council audit).

Covers all 6 items:
  1. Drip throughput fix (per-run cap + all-due-fire)
  2. Booking reminders (day-before + 1-hour, idempotent)
  3. Post-drip re-engagement
  4. Monitor asserts (nurture + booking-reminder RED alerts)
  5. lead_activities.created_at string -> BSON Date (backfill + read-compat)
  6. Welcome double-send dedupe (Postmark vs MailerCloud step-1)

Uses an in-memory mongomock shim exposing the motor-style async API the code
expects, so no real DB or network is touched. All email sends are mocked.
"""
import logging
import os

# routers.leads / database.py read MONGO_URL at import time.
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_database")
os.environ.setdefault("JWT_SECRET", "test-secret-for-tests")

from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock

import mongomock
import pytest

from background_tasks import (
    BackgroundTaskRunner,
    DRIP_MAX_PER_RUN,
    _as_dt,
)
import email_service as email_service_module
import mailercloud_service as mailercloud_module
import discord_service as discord_module
import leads_monitor


# --------------------------------------------------------------------------- #
# Async mongomock shim (motor-style API over sync mongomock)
# --------------------------------------------------------------------------- #
class _AsyncCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._cursor)
        except StopIteration:
            raise StopAsyncIteration

    async def to_list(self, length=None):
        return list(self._cursor)


class _AsyncCollection:
    def __init__(self, coll):
        self._coll = coll

    def find(self, *a, **k):
        return _AsyncCursor(self._coll.find(*a, **k))

    async def find_one(self, *a, **k):
        return self._coll.find_one(*a, **k)

    async def insert_one(self, doc, *a, **k):
        return self._coll.insert_one(doc, *a, **k)

    async def update_one(self, *a, **k):
        return self._coll.update_one(*a, **k)

    async def delete_one(self, *a, **k):
        return self._coll.delete_one(*a, **k)

    async def count_documents(self, *a, **k):
        return self._coll.count_documents(*a, **k)


class _AsyncDB:
    def __init__(self, client_db):
        self._db = client_db
        self._cols = {}

    def __getattr__(self, name):
        if name.startswith("_"):
            return object.__getattribute__(self, name)
        if name not in self._cols:
            self._cols[name] = _AsyncCollection(self._db[name])
        return self._cols[name]


def make_async_db(db_name="test_database"):
    client = mongomock.MongoClient()
    return _AsyncDB(client[db_name])


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
EMAIL_METHODS = [
    "send_booking_reminder_day_before",
    "send_booking_reminder_1h",
    "send_post_drip_reengagement",
    "send_lead_welcome",
    "send_lead_reengagement",
]


@pytest.fixture
def db():
    return make_async_db()


@pytest.fixture
def runner(db):
    r = BackgroundTaskRunner()
    r.db = db
    return r


@pytest.fixture(autouse=True)
def mock_services(monkeypatch):
    # Email service: configured + every send succeeds.
    email_service_module.email_service.server_token = "test-token"  # makes is_configured True
    for meth in EMAIL_METHODS:
        setattr(
            email_service_module.email_service,
            meth,
            AsyncMock(return_value={"success": True}),
        )
    # MailerCloud: configured + every call succeeds.
    mailercloud_module.MAILERCLOUD_API_KEY = "test-key"
    mailercloud_module.send_nurture_email_via_mailercloud = AsyncMock(
        return_value={"success": True}
    )
    mailercloud_module.add_to_lead_list = AsyncMock(return_value={"success": True})
    # Discord RED alert capture (monitor late-imports from discord_service).
    monkeypatch.setattr(
        discord_module,
        "notify_pipeline_alert",
        AsyncMock(return_value={"success": True}),
    )
    # Two-strike retry delay: collapse to 0. `check_leads_pipeline_health`
    # sleeps ALERT_RETRY_DELAY_S (90.0) before the confirming snapshot, so every
    # test that exercises the RED path slept 90 real seconds. Nothing patched
    # this despite the docstring saying tests do, which is why the full suite
    # appeared to "hang" at 45% for minutes at a time: it was five tests each
    # sitting in a real asyncio.sleep(90). The injection point exists for
    # exactly this purpose, so collapse it for the whole module.
    monkeypatch.setattr(leads_monitor, "_recheck_delay", lambda result: 0)
    yield


def _make_lead(lead_id, **over):
    doc = {
        "lead_id": lead_id,
        "email": f"{lead_id}@example.com",
        "name": "Test Lead",
        "stage": "new",
        "created_at": (datetime.now(timezone.utc) - timedelta(days=30)),
    }
    doc.update(over)
    return doc


# --------------------------------------------------------------------------- #
# Item 1: Drip throughput fix
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_drip_sends_all_due_within_cap(runner, db):
    # 200 catch-up leads (step 0) -> all due; cap should clamp per run.
    for i in range(200):
        await db.leads.insert_one(_make_lead(f"L{i}"))
    n1 = await runner.send_nurture_drip_emails()
    n2 = await runner.send_nurture_drip_emails()
    n3 = await runner.send_nurture_drip_emails()
    assert n1 == DRIP_MAX_PER_RUN
    assert n2 == DRIP_MAX_PER_RUN
    assert n3 == 200 - 2 * DRIP_MAX_PER_RUN
    # All 200 eventually fire across runs.
    total = await db.leads.count_documents({"nurture_step_sent": 1})
    assert total == 200


@pytest.mark.asyncio
async def test_drip_sends_every_due_when_under_cap(runner, db, caplog):
    for i in range(30):
        await db.leads.insert_one(_make_lead(f"M{i}"))
    with caplog.at_level(logging.INFO):
        sent = await runner.send_nurture_drip_emails()
    assert sent == 30
    # Metric log line present.
    assert any("[drip-metric]" in r.message for r in caplog.records)
    # Activity rows written with BSON Date created_at (not string).
    act = await db.lead_activities.find_one({"action_type": "email"})
    assert act is not None
    assert isinstance(act["created_at"], datetime)
    assert not isinstance(act["created_at"], str)


@pytest.mark.asyncio
async def test_drip_excludes_booked_and_converted(runner, db):
    await db.leads.insert_one(_make_lead("B1", booked_call=True,
                                         booked_call_at=datetime.now(timezone.utc)))
    await db.leads.insert_one(_make_lead("B2", stage="converted"))
    sent = await runner.send_nurture_drip_emails()
    assert sent == 0


@pytest.mark.asyncio
async def test_reengagement_excludes_lost(runner, db):
    """2026-09-18 fix: the 3-day re-engagement nudge must skip lost leads —
    Jeff marks bad/wrong-number leads lost from the admin."""
    await db.leads.insert_one(_make_lead("RE1", lessons_watched=0))                     # eligible
    await db.leads.insert_one(_make_lead("RE2", stage="lost", lessons_watched=0))       # excluded
    await db.leads.insert_one(_make_lead("RE3", stage="converted", lessons_watched=0))  # excluded
    sent = await runner.send_lead_reengagement_emails()
    assert sent == 1
    lost = await db.leads.find_one({"lead_id": "RE2"})
    assert not lost.get("reengagement_sent_at")


@pytest.mark.asyncio
async def test_drip_excludes_lost(runner, db):
    """2026-09-18 fix: leads marked lost (bad number / wrong number / closed)
    must not receive further nurture emails — Jeff closed that lane manually."""
    await db.leads.insert_one(_make_lead("LOST1", stage="lost", manual_stage_override=True))
    await db.leads.insert_one(_make_lead("OK1"))  # control: new lead still enrolled
    sent = await runner.send_nurture_drip_emails()
    assert sent == 1  # only the control
    lost = await db.leads.find_one({"lead_id": "LOST1"})
    ok = await db.leads.find_one({"lead_id": "OK1"})
    assert lost.get("nurture_step_sent", 0) in (0, None)  # untouched
    assert ok["nurture_step_sent"] == 1


@pytest.mark.asyncio
async def test_drip_sweep_removes_lost_from_mailercloud(runner, db, monkeypatch):
    """2026-09-18 fix: the standing sweep drops lost leads from the MailerCloud
    Leads list (idempotent via mailercloud_removed_at) and logs an activity."""
    mailercloud_module.remove_contact_from_list = AsyncMock(
        return_value={"success": True}
    )
    await db.leads.insert_one(_make_lead("SWEEP1", stage="lost"))
    await db.leads.insert_one(_make_lead("SWEEP2", stage="new"))
    sent = await runner.send_nurture_drip_emails()
    assert mailercloud_module.remove_contact_from_list.call_count == 1
    lost = await db.leads.find_one({"lead_id": "SWEEP1"})
    assert lost["mailercloud_removed_at"]
    act = await db.lead_activities.find_one({"lead_id": "SWEEP1",
                                             "action_type": "mailercloud_removed"})
    assert act is not None
    # Idempotent: second run makes no further remove calls.
    await runner.send_nurture_drip_emails()
    assert mailercloud_module.remove_contact_from_list.call_count == 1


# ---------------------------------------------------------------------------
# Item 2: Booking reminders
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_booking_day_before_reminder(runner, db):
    at = datetime.now(timezone.utc) + timedelta(hours=24)
    await db.leads.insert_one(_make_lead("K1", booked_call=True, booked_call_at=at))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 1, "one_hour": 0}
    lead = await db.leads.find_one({"lead_id": "K1"})
    assert lead["reminder_day_before_sent_at"]
    assert not lead.get("reminder_1h_sent_at")
    # Idempotent: second run sends nothing.
    res2 = await runner.send_booking_reminder_emails()
    assert res2 == {"day_before": 0, "one_hour": 0}


@pytest.mark.asyncio
async def test_booking_1h_reminder(runner, db):
    at = datetime.now(timezone.utc) + timedelta(minutes=60)
    await db.leads.insert_one(_make_lead("K2", booked_call=True, booked_call_at=at))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 0, "one_hour": 1}
    lead = await db.leads.find_one({"lead_id": "K2"})
    assert lead["reminder_1h_sent_at"]


@pytest.mark.asyncio
async def test_booking_window_boundaries(runner, db):
    # Just inside day-before window (24h, safely > 23h lower bound to avoid
    # clock-skew flakiness at the exact boundary).
    await db.leads.insert_one(_make_lead("K3", booked_call=True,
                                         booked_call_at=datetime.now(timezone.utc) + timedelta(hours=24)))
    # Far future (10d) -> nothing.
    await db.leads.insert_one(_make_lead("K4", booked_call=True,
                                         booked_call_at=datetime.now(timezone.utc) + timedelta(days=10)))
    # Past call -> nothing.
    await db.leads.insert_one(_make_lead("K5", booked_call=True,
                                         booked_call_at=datetime.now(timezone.utc) - timedelta(hours=2)))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 1, "one_hour": 0}


# --------------------------------------------------------------------------- #
# Item 3: Post-drip re-engagement
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_post_drip_reengagement_sends_and_marks(runner, db):
    for i in range(5):
        await db.leads.insert_one(_make_lead(f"P{i}", nurture_step_sent=12, stage="new"))
    # Excluded: converted, step 11, already re-engaged.
    await db.leads.insert_one(_make_lead("PX", nurture_step_sent=12, stage="converted"))
    await db.leads.insert_one(_make_lead("PY", nurture_step_sent=11, stage="new"))
    await db.leads.insert_one(_make_lead("PZ", nurture_step_sent=12, stage="new",
                                         post_drip_reengaged_at="2026-09-01T00:00:00+00:00"))
    sent = await runner.send_post_drip_reengagement()
    assert sent == 5
    for i in range(5):
        lead = await db.leads.find_one({"lead_id": f"P{i}"})
        assert lead["stage"] == "post_drip"
        assert lead["post_drip_reengaged_at"]
    # Idempotent.
    assert await runner.send_post_drip_reengagement() == 0


# --------------------------------------------------------------------------- #
# Item 4: Monitor asserts
# --------------------------------------------------------------------------- #
def _eligible_lead(lead_id, anchor_days=25):
    """A lead in the monitor's eligible cohort (step 5, stage new).

    2026-10-23: the monitor's throughput floor is now DEMAND-based - it is
    measured against the number of sends that were due in the window, not a
    flat 10% of the cohort. `anchor_days` therefore decides whether the
    lead's next scheduled step (step 6, due on day 25 after the anchor) is
    DUE now (25) or still in the future (1).
    """
    anchor = datetime.now(timezone.utc) - timedelta(days=anchor_days)
    return _make_lead(
        lead_id,
        nurture_step_sent=5,
        stage="new",
        created_at=anchor.isoformat(),
        nurture_step1_sent_at=anchor.isoformat(),
    )


@pytest.mark.asyncio
async def test_monitor_pass_when_sends_present(db, monkeypatch):
    # anchor_days=1 -> next step is 24 days out, so nothing is due: a quiet
    # day with a send present must be GREEN.
    for i in range(4):
        await db.leads.insert_one(_eligible_lead(f"E{i}", anchor_days=1))
    await db.lead_activities.insert_one({
        "activity_id": "a1",
        "lead_id": "E0",
        "action_type": "email",
        "content": "Sent nurture email 5/12 via MailerCloud",
        "created_at": datetime.now(timezone.utc),
    })
    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["all_ok"] is True
    discord_module.notify_pipeline_alert.assert_not_called()


@pytest.mark.asyncio
async def test_monitor_red_alert_when_no_sends(db):
    # anchor_days=25 -> step 6 is due now, and no send went out: RED.
    for i in range(4):
        await db.leads.insert_one(_eligible_lead(f"E{i}", anchor_days=25))
    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["all_ok"] is False
    assert any("nurture" in f.lower() for f in result["failures"])
    discord_module.notify_pipeline_alert.assert_called_once()
    kwargs = discord_module.notify_pipeline_alert.call_args.kwargs
    assert kwargs.get("alert_level") == "red"
    assert "RED" in kwargs.get("title", "")


@pytest.mark.asyncio
async def test_monitor_booking_reminder_violation(db):
    # Booked call within 36h, no reminder logged -> violation.
    at = datetime.now(timezone.utc) + timedelta(hours=20)
    await db.leads.insert_one(_make_lead("KX", booked_call=True, booked_call_at=at))
    # No nurture activity, so nurture assert also fails; we only check the
    # booking-reminder violation is reported.
    result = await leads_monitor.check_leads_pipeline_health(db)
    assert any("booking" in f.lower() for f in result["failures"])
    discord_module.notify_pipeline_alert.assert_called_once()


@pytest.mark.asyncio
async def test_monitor_booking_reminder_ok_when_flagged(db):
    at = datetime.now(timezone.utc) + timedelta(hours=20)
    await db.leads.insert_one(_make_lead("KX", booked_call=True, booked_call_at=at,
                                         reminder_day_before_sent_at="2026-09-17T00:00:00+00:00"))
    await db.lead_activities.insert_one({
        "activity_id": "a2",
        "lead_id": "KX",
        "action_type": "email",
        "content": "Sent nurture email 5/12 via MailerCloud",
        "created_at": datetime.now(timezone.utc),
    })
    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["all_ok"] is True


# --------------------------------------------------------------------------- #
# Item 5: lead_activities.created_at string -> Date
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_backfill_string_created_at_to_date(runner, db):
    for i in range(3):
        await db.lead_activities.insert_one({
            "activity_id": f"old{i}",
            "lead_id": f"L{i}",
            "action_type": "email",
            "content": "legacy",
            "created_at": "2026-09-10T12:00:00+00:00",  # string
        })
    converted = await runner.backfill_lead_activities_dates()
    assert converted >= 3
    for i in range(3):
        doc = await db.lead_activities.find_one({"activity_id": f"old{i}"})
        assert isinstance(doc["created_at"], datetime)
        assert not isinstance(doc["created_at"], str)


@pytest.mark.asyncio
async def test_new_activity_write_is_date(runner, db):
    await runner._log_drip_activity("LT", "email", "x")
    doc = await db.lead_activities.find_one({"lead_id": "LT"})
    assert isinstance(doc["created_at"], datetime)
    assert not isinstance(doc["created_at"], str)


def test_as_dt_read_compat():
    d = datetime(2026, 9, 10, 12, 0, 0, tzinfo=timezone.utc)
    assert _as_dt(d) is d
    assert isinstance(_as_dt("2026-09-10T12:00:00+00:00"), datetime)
    assert _as_dt("not-a-date") is None
    assert _as_dt(None) is None


@pytest.mark.asyncio
async def test_monitor_counts_string_created_at_activities(db):
    await db.leads.insert_one(_eligible_lead("EZ", anchor_days=1))
    await db.lead_activities.insert_one({
        "activity_id": "sz",
        "lead_id": "EZ",
        "action_type": "email",
        "content": "Sent nurture email 5/12 via MailerCloud",
        "created_at": datetime.now(timezone.utc).isoformat(),  # legacy string
    })
    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["all_ok"] is True  # string activity still counted


# --------------------------------------------------------------------------- #
# Item 6: Welcome double-send dedupe
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_welcome_dedupe_prefers_mailercloud(runner, db, monkeypatch):
    from routers.leads import _welcome_with_dedupe

    leads_module_db = db  # module-global db used by _log_activity
    import routers.leads as leads_module
    monkeypatch.setattr(leads_module, "db", leads_module_db)

    await db.leads.insert_one(_make_lead("W1"))
    await _welcome_with_dedupe(db, "w1@example.com", "Test", "W1")

    mailercloud_module.send_nurture_email_via_mailercloud.assert_called_once()
    email_service_module.email_service.send_lead_welcome.assert_not_called()
    lead = await db.leads.find_one({"lead_id": "W1"})
    assert lead["nurture_step_sent"] == 1


@pytest.mark.asyncio
async def test_welcome_dedupe_postmark_fallback_when_mailercloud_fails(runner, db, monkeypatch):
    from routers.leads import _welcome_with_dedupe
    import routers.leads as leads_module
    monkeypatch.setattr(leads_module, "db", db)

    mailercloud_module.send_nurture_email_via_mailercloud = AsyncMock(
        return_value={"success": False, "error": "boom"}
    )
    await db.leads.insert_one(_make_lead("W2"))
    await _welcome_with_dedupe(db, "w2@example.com", "Test", "W2")

    mailercloud_module.send_nurture_email_via_mailercloud.assert_called_once()
    email_service_module.email_service.send_lead_welcome.assert_called_once()
    # 2026-12-03 nurture audit: when the Postmark fallback delivers, step 1 is
    # stamped as handled — otherwise the drip's step-0 catch-up re-sends
    # MailerCloud step-1 hours later and the lead gets TWO welcomes.
    lead = await db.leads.find_one({"lead_id": "W2"})
    assert lead["nurture_step_sent"] == 1
    assert lead.get("nurture_step1_sent_at")
    assert lead.get("welcome_channel") == "postmark_fallback"


# --------------------------------------------------------------------------- #
# Item 4 (regression): real notify_pipeline_alert must accept alert_level kw.
# The autouse mock_services fixture replaces notify_pipeline_alert with a
# MagicMock (which accepts anything), so it cannot catch a signature mismatch
# in the REAL function. If the real function ever rejects `alert_level`, every
# RED monitor alert would raise TypeError and be swallowed (silent failure).
# We load the real module fresh and out-of-band to lock the contract.
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_real_notify_pipeline_alert_accepts_alert_level_kw(monkeypatch):
    import importlib.util
    import os

    real_path = os.path.join(os.path.dirname(__file__), "..", "discord_service.py")
    spec = importlib.util.spec_from_file_location("discord_service_real_check", real_path)
    real_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real_mod)

    # 2026-10-29 incident gate: this test loads the REAL module OUT-OF-BAND,
    # so conftest's env scrub cannot be relied on (module-level webhook
    # resolution ran at exec_module time). The contract under test is the
    # SIGNATURE, not delivery — force the "no webhook configured" branch and
    # capture the dropped call explicitly. A lane that runs the suite with
    # Railway parity env vars set must NEVER page Kenneth with test data again
    # (7 fake "RED eligible=12 sends=0" pages went to the live channel).
    captured: list[dict] = []

    async def _capture_send(webhook_url, *a, **k):
        captured.append({"webhook_url": webhook_url})
        return {"success": False, "dropped": True}

    monkeypatch.setattr(real_mod, "DISCORD_TRUSTOFFICE_MAIN_WEBHOOK_URL", None)
    monkeypatch.setattr(real_mod, "DISCORD_ALERTS_WEBHOOK_URL", None)
    monkeypatch.setattr(real_mod, "DISCORD_ALERT_FALLBACK_WEBHOOK_URL", None)
    monkeypatch.setattr(real_mod, "send_discord_message", _capture_send)

    # No webhook configured -> returns gracefully, no network.
    res = await real_mod.notify_pipeline_alert(
        title="Lead pipeline health check FAILED (RED)",
        message="nurture throughput floor missed",
        details={"eligible_cohort": 12, "sends_last_24h": 0},
        alert_level="red",
    )
    assert isinstance(res, dict)
    assert res.get("dropped") is True, (
        "with all webhooks unset the real module must report the alert as dropped"
    )
    assert captured == [], (
        "real notify_pipeline_alert attempted a Discord POST in a test env"
    )
    # And calling without alert_level must still work (backward compatible).
    res2 = await real_mod.notify_pipeline_alert(title="t", message="m")
    assert isinstance(res2, dict)


# --------------------------------------------------------------------------- #
# 2026-11-18: false-RED fix — internal test leads + late-booking waivers.
#
# Production evidence (JOB-20261118-PIPELINE-REDIS): kit-bland-test@
# trustoffice.app (Bland console probe) booked a call 17.7h out — inside the
# day-before band — and the 10-minute 1h window caught no hourly tick, so the
# monitor paged a false RED on 2026-11-18. Real lead lead_9d0390f5f50d ALSO
# missed its 1h reminder to the same tick-phase bug.
# --------------------------------------------------------------------------- #
def _insert_booking_event(db, lead_id, at):
    """Insert the lead_activities 'booked_call' row the monitor reads to
    compute the booking EVENT time (gap = booked_call_at - event time)."""
    return db.lead_activities.insert_one({
        "activity_id": f"bk-{lead_id}",
        "lead_id": lead_id,
        "action_type": "booked_call",
        "created_at": at,
    })


def test_is_internal_test_lead_detection():
    # Exact suffix match (lowercased) for both internal domains; real
    # customer emails never match.
    assert leads_monitor._is_internal_test_lead("kit-bland-test@trustoffice.app") is True
    assert leads_monitor._is_internal_test_lead("kit-bland-test@AGENTICtrust.APP") is True
    assert leads_monitor._is_internal_test_lead("julio@gmail.com") is False
    assert leads_monitor._is_internal_test_lead(None) is False
    assert leads_monitor._is_internal_test_lead("trustoffice.app@gmail.com") is False


@pytest.mark.asyncio
async def test_monitor_internal_test_lead_never_books_a_violation(db):
    """(i) Internal probe leads (@trustoffice.app AND @agentictrust.app) with
    an un-reminded booked call produce NO booking_violations — the exact
    kit-bland-test@trustoffice.app shape that paged false RED 2026-11-18."""
    # Call 18h out (day-before window open), booking event 0.3h before the
    # call — inside scope, nothing sent: without the internal-lead skip this
    # was a guaranteed violation.
    now = datetime.now(timezone.utc)
    call_at = now + timedelta(hours=18)
    await db.leads.insert_one(_make_lead(
        "IT1", booked_call=True, booked_call_at=call_at,
        email="kit-bland-test@trustoffice.app",
    ))
    await db.leads.insert_one(_make_lead(
        "IT2", booked_call=True, booked_call_at=call_at,
        email="probe@agentictrust.app",
    ))
    await _insert_booking_event(db, "IT1", now - timedelta(hours=17.7))
    await _insert_booking_event(db, "IT2", now - timedelta(hours=17.7))

    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["booking_violations"] == 0
    assert not any("booking" in f.lower() for f in result["failures"])


@pytest.mark.asyncio
async def test_monitor_day_before_waiver_when_booking_inside_band(db):
    """(ii) A REAL lead that books < 14h before the call can never have had a
    day-before reminder (13-25h band, hourly ticks) — waived, not RED."""
    now = datetime.now(timezone.utc)
    call_at = now + timedelta(hours=12)  # day-before window has opened (< 23h)
    await db.leads.insert_one(_make_lead(
        "LATE1", booked_call=True, booked_call_at=call_at,
        email="real.late.booking@example.com",
    ))
    # Booking event 2h before the call -> gap = 2h < 14h waiver.
    await _insert_booking_event(db, "LATE1", call_at - timedelta(hours=2))

    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["booking_violations"] == 0
    assert not any("booking" in f.lower() for f in result["failures"])


@pytest.mark.asyncio
async def test_monitor_1h_waiver_when_booking_inside_last_hour(db):
    """(iii) A booking made < 75min before the call lands inside (or adjacent
    to) the 1h send window with no tick opportunity — waived, not RED."""
    now = datetime.now(timezone.utc)
    call_at = now + timedelta(minutes=50)  # 1h window has opened (< 55min)
    await db.leads.insert_one(_make_lead(
        "LATE2", booked_call=True, booked_call_at=call_at,
        email="real.last.minute@example.com",
        reminder_day_before_sent_at=now.isoformat(),  # day-before covered
    ))
    # Booking event 30min before the call -> gap = 30min < 75min waiver.
    await _insert_booking_event(db, "LATE2", call_at - timedelta(minutes=30))

    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["booking_violations"] == 0
    assert not any("booking" in f.lower() for f in result["failures"])


@pytest.mark.asyncio
async def test_monitor_real_lead_with_both_reminders_stays_green(db):
    """(iv) Regression guard: a REAL lead, booked >= waiver out, with both
    reminders logged, must stay green (no false positives from the waivers)."""
    now = datetime.now(timezone.utc)
    call_at = now + timedelta(hours=20)
    await db.leads.insert_one(_make_lead(
        "REALOK", booked_call=True, booked_call_at=call_at,
        email="real.customer@example.com",
        reminder_day_before_sent_at=now.isoformat(),
        reminder_1h_sent_at=now.isoformat(),
    ))
    await _insert_booking_event(db, "REALOK", call_at - timedelta(days=2))
    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["booking_violations"] == 0
    assert result["all_ok"] is True
    discord_module.notify_pipeline_alert.assert_not_called()


@pytest.mark.asyncio
async def test_monitor_real_late_booking_without_reminders_still_violates(db):
    """(iv) Regression guard the other way: a REAL lead booked >= 14h out
    (waiver does NOT apply) with no reminder logged must still go RED —
    the waivers must not swallow genuine missed-reminder failures."""
    now = datetime.now(timezone.utc)
    call_at = now + timedelta(hours=20)  # inside 36h, day-before window open
    await db.leads.insert_one(_make_lead(
        "REALBAD", booked_call=True, booked_call_at=call_at,
        email="genuine.miss@example.com",
    ))
    # Booking event 2 DAYS before the call -> gap 48h >= 14h: no waiver.
    await _insert_booking_event(db, "REALBAD", call_at - timedelta(days=2))

    result = await leads_monitor.check_leads_pipeline_health(db)
    assert result["booking_violations"] >= 1
    assert any("booking" in f.lower() for f in result["failures"])


# --------------------------------------------------------------------------- #
# 2026-11-18: catch-up send bands in background_tasks.send_booking_reminder_emails
# (the monitor waivers mirror these — internal probe booking + tick-phase miss
# paged false RED).
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_day_before_sends_for_booking_20h_out(runner, db):
    """The old 23h lower bound permanently skipped a booking made 20h out.
    The 13h lower bound must catch it on the first tick inside the band."""
    at = datetime.now(timezone.utc) + timedelta(hours=20)
    await db.leads.insert_one(_make_lead("CB1", booked_call=True, booked_call_at=at))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 1, "one_hour": 0}
    lead = await db.leads.find_one({"lead_id": "CB1"})
    assert lead["reminder_day_before_sent_at"]
    # Idempotent: second run sends nothing.
    res2 = await runner.send_booking_reminder_emails()
    assert res2 == {"day_before": 0, "one_hour": 0}


@pytest.mark.asyncio
async def test_day_before_still_skips_12h_out_booking(runner, db):
    """Below the 13h lower bound there is no day-before (it would arrive
    same-day, not day-before) — the boundary is still respected."""
    at = datetime.now(timezone.utc) + timedelta(hours=12)
    await db.leads.insert_one(_make_lead("CB2", booked_call=True, booked_call_at=at))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 0, "one_hour": 0}


@pytest.mark.asyncio
async def test_1h_sends_on_first_tick_inside_last_hour(runner, db):
    """The old 55-65min window (10 min wide vs hourly ticks) phase-missed ~83%
    of bookings. A call 40min out must now get its 1h reminder."""
    at = datetime.now(timezone.utc) + timedelta(minutes=40)
    await db.leads.insert_one(_make_lead("CB3", booked_call=True, booked_call_at=at))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 0, "one_hour": 1}
    lead = await db.leads.find_one({"lead_id": "CB3"})
    assert lead["reminder_1h_sent_at"]
    # Idempotent: second run sends nothing.
    res2 = await runner.send_booking_reminder_emails()
    assert res2 == {"day_before": 0, "one_hour": 0}


@pytest.mark.asyncio
async def test_1h_never_sends_for_past_call(runner, db):
    """The catch-up band must stop at the call start (0 < bca - now) — a
    past call must never receive a 'your call is in an hour' email."""
    at = datetime.now(timezone.utc) - timedelta(minutes=10)
    await db.leads.insert_one(_make_lead("CB4", booked_call=True, booked_call_at=at))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 0, "one_hour": 0}


# --------------------------------------------------------------------------- #
# 2026-12-03 nurture audit: move_to_paid_list must delete-then-recreate.
# MailerCloud DELETE /v1/contacts/{id} deletes the contact from ALL lists, so
# the old add-to-paid-then-delete order stripped the paid-list membership too
# (live: converted lead johnkmatthews1950@gmail.com ended on neither list).
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_move_to_paid_list_deletes_contact_before_recreating_on_paid(monkeypatch):
    order = []

    async def fake_remove(email, list_id, list_name="list"):
        order.append("remove")
        return {"success": True, "email": email}

    async def fake_add(email, name=None):
        order.append("add")
        return {"success": True, "email": email}

    monkeypatch.setattr(mailercloud_module, "remove_contact_from_list", fake_remove)
    monkeypatch.setattr(mailercloud_module, "add_to_paid_list", fake_add)

    res = await mailercloud_module.move_to_paid_list("mover@example.com", "Mover")
    assert res.get("success") is True
    assert order == ["remove", "add"], (
        "DELETE /v1/contacts/{id} is contact-level (all lists) — add-then-delete "
        "removes the member from the Active Members list too; remove must come first"
    )


@pytest.mark.asyncio
async def test_move_to_paid_list_aborts_when_removal_fails(monkeypatch):
    calls = []

    async def fake_remove(email, list_id, list_name="list"):
        calls.append("remove")
        return {"success": False, "error": "boom"}

    async def fake_add(email, name=None):
        calls.append("add")
        return {"success": True, "email": email}

    monkeypatch.setattr(mailercloud_module, "remove_contact_from_list", fake_remove)
    monkeypatch.setattr(mailercloud_module, "add_to_paid_list", fake_add)

    res = await mailercloud_module.move_to_paid_list("keep@example.com", "Keep")
    assert res.get("success") is False
    assert calls == ["remove"], "must not recreate on paid when the removal failed"
