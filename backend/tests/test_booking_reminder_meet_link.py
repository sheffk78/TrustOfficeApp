"""2026-12-10 Kenneth data-hygiene directive — reminder emails carry the REAL
per-booking Meet link.

The runner already prefers lead.meeting_url over the booking-page fallback;
the gap was upstream (nothing stored meeting_url). These tests lock the
reminder-side contract now that the booking webhook stores it:
  - lead.meeting_url set → reminder email contains the real Meet link
  - lead.meeting_url absent → booking-page fallback (unchanged behavior)
"""
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

import email_service as email_service_module  # noqa: E402
from background_tasks import BackgroundTaskRunner  # noqa: E402
from tests.test_lead_pipeline_fixes import make_async_db, _make_lead  # noqa: E402

MEET = "https://meet.google.com/real-link-xyz"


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
    email_service_module.email_service.server_token = "test-token"  # is_configured True
    email_service_module.email_service.send_booking_reminder_day_before = AsyncMock(
        return_value={"success": True}
    )
    email_service_module.email_service.send_booking_reminder_1h = AsyncMock(
        return_value={"success": True}
    )


@pytest.mark.asyncio
async def test_1h_reminder_uses_real_meet_link(runner, db):
    at = datetime.now(timezone.utc) + timedelta(minutes=58)
    await db.leads.insert_one(
        _make_lead("ML1", booked_call=True, booked_call_at=at, meeting_url=MEET)
    )
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 0, "one_hour": 1}
    email_service_module.email_service.send_booking_reminder_1h.assert_called_once()
    kw = email_service_module.email_service.send_booking_reminder_1h.call_args.kwargs
    assert kw["meeting_url"] == MEET, "1h reminder must carry the REAL Meet link"


@pytest.mark.asyncio
async def test_1h_reminder_falls_back_without_meeting_url(runner, db):
    at = datetime.now(timezone.utc) + timedelta(minutes=58)
    await db.leads.insert_one(_make_lead("ML2", booked_call=True, booked_call_at=at))
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 0, "one_hour": 1}
    kw = email_service_module.email_service.send_booking_reminder_1h.call_args.kwargs
    assert kw["meeting_url"] == "https://trustoffice.app/book-a-call/"


@pytest.mark.asyncio
async def test_day_before_reminder_uses_real_meet_link(runner, db):
    at = datetime.now(timezone.utc) + timedelta(hours=24)
    await db.leads.insert_one(
        _make_lead("ML3", booked_call=True, booked_call_at=at, meeting_url=MEET)
    )
    res = await runner.send_booking_reminder_emails()
    assert res == {"day_before": 1, "one_hour": 0}
    kw = email_service_module.email_service.send_booking_reminder_day_before.call_args.kwargs
    assert kw["meeting_url"] == MEET, "day-before reminder must carry the REAL Meet link"
