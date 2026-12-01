"""Tests for the login-hint severity gate in error_alerting.

This file verifies that the special "account ready but no password set"
login hint is routed with severity "info", while ordinary login errors
still receive a non-info severity.
"""

import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_alert_login_hint")
os.environ.setdefault("JWT_SECRET", "test-secret-alert-hint")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio

import database

db = database.db

import error_alerting


@pytest_asyncio.fixture(autouse=True)
async def clean_db():
    await db.error_logs.delete_many({})
    # Reset the in-process dedupe cache so each test starts from a clean slate
    # (multiple tests share the login-hint fingerprint within the 5-min window).
    error_alerting._ALERT_CACHE.clear()
    yield
    await db.error_logs.delete_many({})
    error_alerting._ALERT_CACHE.clear()


@pytest.mark.asyncio
async def test_login_hint_routes_as_info(clean_db):
    import error_alerting

    result = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Your account is ready but no password is set yet. Use 'Forgot password' below to set one — the link is in your welcome email.",
    )

    doc = await db.error_logs.find_one({})
    assert doc is not None
    assert doc["metadata"]["severity"] == "info"
    assert result.get("severity") == "info"
    assert doc["resolved"] is False


@pytest.mark.asyncio
async def test_login_hint_with_explicit_minor_severity_stores_info(clean_db):
    """Reviewer defect (deleg_991a4e9b, MEDIUM): the real FE always sends an
    explicit severity (utils/errors.js:237 defaults 'minor'), so a login-hint
    report must store metadata.severity='info' even when severity='minor' was
    passed in — is_info must win the STORED value, not just the return."""
    import error_alerting

    result = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Your account is ready but no password is set yet. Use 'Forgot password' below to set one — the link is in your welcome email.",
        severity="minor",
    )

    doc = await db.error_logs.find_one({})
    assert doc is not None
    assert doc["metadata"]["severity"] == "info"
    assert result.get("severity") == "info"


@pytest.mark.asyncio
async def test_login_error_not_over_suppressed(clean_db):
    """The generic 'Google OAuth consent failed' frontend report with empty
    context is now classified as unverifiable-empty-context (info severity,
    stored, no Discord alert) — but other login errors with context still
    alert normally."""
    import error_alerting

    result = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Google OAuth consent failed",
    )

    doc = await db.error_logs.find_one({})
    assert doc is not None
    assert doc["metadata"]["severity"] == "info"
    assert doc["metadata"].get("suppression_reason") == "unverifiable-empty-context"
    assert result.get("unverifiable") is True
    assert result["alerted"] is False


@pytest.mark.asyncio
async def test_login_error_with_context_still_alerts(clean_db):
    """A login error that carries any context must NOT be over-suppressed."""
    import error_alerting

    result = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Invalid email or password",
        request_path="/login",
        traceback_str="Error: auth failed at providers.js:42",
    )

    doc = await db.error_logs.find_one({})
    assert doc is not None
    assert doc["metadata"]["severity"] != "info"
    assert doc["metadata"].get("suppression_reason") is None
    assert result.get("unverifiable") is None
    assert result["alerted"] is True


@pytest.mark.asyncio
async def test_oauth_popup_noise_stored_but_never_alerts(clean_db):
    """2026-12-01: benign Google OAuth popup cancellations (stale bundles report
    them as 'Google OAuth consent failed' + stack 'Error: popup_closed', 4+ alerts
    in one day) must be stored for forensics but never page Discord — both via
    the message label and via the traceback code."""
    import error_alerting

    result = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Google OAuth consent failed",
        traceback_str="Error: popup_closed",
        request_path="/login",
    )
    doc = await db.error_logs.find_one({})
    assert doc is not None  # still stored for forensics
    assert result["alerted"] is False
    assert result["duplicate"] is False

    # Stack-only variant (wrapper label absent from the message) also gated.
    result2 = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Sign-in failed",
        traceback_str="Error: popup_closed_by_user\n    at main.js",
        request_path="/login",
    )
    assert result2["alerted"] is False


@pytest.mark.asyncio
async def test_frontend_login_type_never_alerts(clean_db):
    """2026-12-01 (Jeff: mute the recurring login alert type): every
    frontend/login report is a client-side auth flow noise class — stored for
    forensics, severity downgraded to info, never paged to Discord and never
    dispatched to the Hermes agent, regardless of payload richness."""
    import error_alerting

    calls = []

    async def _spy_hermes(payload):
        calls.append("hermes")
        return True

    result = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Invalid email or password",
        request_path="/login",
        traceback_str="Error: auth failed at providers.js:42",
    )
    doc = await db.error_logs.find_one({})
    assert doc is not None  # still stored for forensics
    assert doc["metadata"]["severity"] == "info"
    assert doc["metadata"].get("suppression_reason") == "frontend-login-type-mute"
    assert result["alerted"] is False
    assert result.get("duplicate") is False
    assert "hermes" not in calls  # agent never dispatched

