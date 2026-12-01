"""Tests for the unverifiable-empty-context alert suppression gate.

Background (2026-11-30): frontend reports like "Google OAuth consent failed" arrive
with user_id=None, stack='', url='', bundle_hash=''. They cannot be tied to a
deployed bundle and cannot be localized, so they page Discord ~5x/day for noise.

Gate semantics: a frontend (or any-source) report whose stack, url/path,
user_id, and bundle_hash are ALL empty is suppressed — stored in error_logs
with severity='info' + suppression_reason='unverifiable-empty-context', never
dispatched to Discord/Hermes. Any one of those fields present keeps normal alerting.
"""

import os

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_alert_unverifiable")
os.environ.setdefault("JWT_SECRET", "test-secret-alert-unverifiable")
# Prod-like alerting: the test-env gate must NOT mask this gate's own semantics.
os.environ["ENVIRONMENT"] = "production"
os.environ.pop("HERMES_WEBHOOK_URL", None)

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio

import database
import error_alerting

db = database.db


@pytest_asyncio.fixture(autouse=True)
async def clean_db():
    await db.error_logs.delete_many({})
    # Reset the in-process dedupe cache so each test starts from a clean slate.
    error_alerting._ALERT_CACHE.clear()
    yield
    await db.error_logs.delete_many({})
    error_alerting._ALERT_CACHE.clear()


@pytest.fixture(autouse=True)
def _restore_env(monkeypatch):
    """Undo any FRONTEND_BUNDLE_HASH monkeypatch between tests."""
    yield
    monkeypatch.undo()


# ---------------------------------------------------------------------------
# Predicate unit tests
# ---------------------------------------------------------------------------


def test_is_unverifiable_all_empty_true():
    assert error_alerting._is_unverifiable_report("", "", "", "") is True
    assert error_alerting._is_unverifiable_report(None, None, None, "") is True


def test_is_unverifiable_any_present_false():
    # stack present
    assert error_alerting._is_unverifiable_report("TypeError", "", "", "") is False
    # url present
    assert error_alerting._is_unverifiable_report("", "/login", "", "") is False
    # user_id present
    assert error_alerting._is_unverifiable_report("", "", "u1", "") is False
    # bundle_hash present
    assert error_alerting._is_unverifiable_report("", "", "", "abc123") is False


# ---------------------------------------------------------------------------
# Gate behavior inside report_error()
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unverifiable_empty_context_report_suppressed(monkeypatch):
    """Payload with empty quartet -> no Discord/Hermes, stored with marker."""
    called = {"notify": 0, "hermes": 0}

    async def _no_notify(**kwargs):
        called["notify"] += 1
        return True

    async def _no_hermes(payload):
        called["hermes"] += 1
        return True

    monkeypatch.setattr(error_alerting, "notify_alert", _no_notify)
    monkeypatch.setattr(error_alerting, "_trigger_hermes_agent", _no_hermes)

    result = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Google OAuth consent failed",
        traceback_str="",
        request_path="",
        user_id=None,
    )

    assert result["alerted"] is False
    assert result["duplicate"] is False
    assert result.get("unverifiable") is True
    assert result.get("severity") == "info"
    assert called["notify"] == 0 and called["hermes"] == 0

    doc = await db.error_logs.find_one({})
    assert doc is not None
    assert doc["error_message"] == "Google OAuth consent failed"
    assert doc["metadata"]["severity"] == "info"
    assert doc["metadata"].get("suppression_reason") in (
        "unverifiable-empty-context", "frontend-login-type-mute"
    )
    assert doc["resolved"] is False

    # Second identical report within the dedupe window: storage still writes,
    # but report_error marks it duplicate via the cache. The duplicate return
    # short-circuits before adding the unverifiable marker; callers only need
    # duplicate=True to know no alert was sent.
    result2 = await error_alerting.report_error(
        source="frontend",
        error_type="login",
        error_message="Google OAuth consent failed",
        traceback_str="",
        request_path="",
        user_id=None,
    )
    assert result2["duplicate"] is True
    assert result2["alerted"] is False
    # Two documents stored (storage is not deduped; only Discord alerting is).
    assert await db.error_logs.count_documents({}) == 2


@pytest.mark.asyncio
async def test_attributable_report_still_alerts(monkeypatch):
    """Same message with full context (neutral error type) -> dispatch IS called."""
    called = {"notify": 0, "hermes": 0}

    async def _count_notify(**kwargs):
        called["notify"] += 1
        return True

    async def _yes_hermes(payload):
        called["hermes"] += 1
        return True

    monkeypatch.setattr(error_alerting, "notify_alert", _count_notify)
    monkeypatch.setattr(error_alerting, "_trigger_hermes_agent", _yes_hermes)

    result = await error_alerting.report_error(
        source="frontend",
        error_type="oauth_state",
        error_message="OAuth state validation failed",
        traceback_str="TypeError: x",
        request_path="https://app.trustoffice.app/login",
        user_id="u1",
    )

    assert result["alerted"] is True
    assert result.get("hermes_triggered") is True
    assert called["hermes"] == 1
    # notify_alert is called once as the silent Discord log after Hermes triggers.
    assert called["notify"] == 1

    doc = await db.error_logs.find_one({})
    assert doc["metadata"].get("suppression_reason") is None
    assert doc["metadata"]["severity"] != "info"


@pytest.mark.asyncio
async def test_missing_bundle_hash_with_stack_and_url_not_suppressed(monkeypatch):
    """bundle_hash empty but stack+url present -> debuggable, alert."""
    called = {"hermes": 0}

    async def _yes_hermes(payload):
        called["hermes"] += 1
        return True

    async def _no_notify(**kwargs):
        return True

    monkeypatch.setattr(error_alerting, "notify_alert", _no_notify)
    monkeypatch.setattr(error_alerting, "_trigger_hermes_agent", _yes_hermes)

    result = await error_alerting.report_error(
        source="frontend",
        error_type="oauth_state",
        error_message="OAuth state validation failed",
        traceback_str="TypeError: cannot read property 'x' of undefined",
        request_path="https://app.trustoffice.app/login",
        user_id=None,
    )

    assert result["alerted"] is True
    assert result.get("unverifiable") is None
    assert called["hermes"] == 1


@pytest.mark.asyncio
async def test_missing_stack_with_url_and_hash_and_user_not_suppressed(monkeypatch):
    """stack empty but url+hash+user present -> attributable, alert."""
    called = {"hermes": 0}

    async def _yes_hermes(payload):
        called["hermes"] += 1
        return True

    async def _no_notify(**kwargs):
        return True

    # Make the current bundle match the extracted hash so stale-bundle gate
    # doesn't also suppress.
    monkeypatch.setenv("FRONTEND_BUNDLE_HASH", "abc123")
    import importlib

    importlib.reload(error_alerting)

    monkeypatch.setattr(error_alerting, "notify_alert", _no_notify)
    monkeypatch.setattr(error_alerting, "_trigger_hermes_agent", _yes_hermes)

    stack_with_hash = (
        "Error: boom\n"
        "    at main.abc123.js:1:1"
    )

    result = await error_alerting.report_error(
        source="frontend",
        error_type="oauth_state",
        error_message="OAuth state validation failed",
        traceback_str=stack_with_hash,
        request_path="https://app.trustoffice.app/login",
        user_id="u1",
    )

    assert result["alerted"] is True
    assert result.get("unverifiable") is None
    assert called["hermes"] == 1


@pytest.mark.asyncio
async def test_user_id_present_empty_bundle_hash_not_suppressed(monkeypatch):
    """Logged-in session with empty bundle_hash is still attributable."""
    called = {"hermes": 0}

    async def _yes_hermes(payload):
        called["hermes"] += 1
        return True

    async def _no_notify(**kwargs):
        return True

    monkeypatch.setattr(error_alerting, "notify_alert", _no_notify)
    monkeypatch.setattr(error_alerting, "_trigger_hermes_agent", _yes_hermes)

    result = await error_alerting.report_error(
        source="frontend",
        error_type="oauth_state",
        error_message="OAuth state validation failed",
        traceback_str="",
        request_path="https://app.trustoffice.app/login",
        user_id="u1",
    )

    assert result["alerted"] is True
    assert result.get("unverifiable") is None
    assert called["hermes"] == 1


@pytest.mark.asyncio
async def test_stack_and_url_present_bundle_hash_anything_not_suppressed(monkeypatch):
    """stack && url present suppresses only when nothing else is present."""
    called = {"hermes": 0}

    async def _yes_hermes(payload):
        called["hermes"] += 1
        return True

    async def _no_notify(**kwargs):
        return True

    monkeypatch.setattr(error_alerting, "notify_alert", _no_notify)
    monkeypatch.setattr(error_alerting, "_trigger_hermes_agent", _yes_hermes)

    result = await error_alerting.report_error(
        source="frontend",
        error_type="oauth_state",
        error_message="OAuth state validation failed",
        traceback_str="ReferenceError: gapi is not defined",
        request_path="https://app.trustoffice.app/login",
        user_id=None,
        extra_context={"bundle_hash": "def456"},
    )

    # Note: bundle_hash in extra_context does NOT enter the unverifiable gate;
    # the gate uses _extract_bundle_hash(traceback_str). The report is still
    # debuggable because stack and url are present.
    assert result["alerted"] is True
    assert result.get("unverifiable") is None
    assert called["hermes"] == 1
