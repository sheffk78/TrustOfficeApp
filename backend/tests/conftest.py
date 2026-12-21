"""Production-safety gate for TrustOffice backend tests.

Background (2026-09-04 incident): test_auth_router.py / test_referrals.py /
test_password_reset.py were run against the LIVE prod API
(REACT_APP_BACKEND_URL=https://api.trustoffice.app), registering 14 throwaway
@example.com accounts in the production user list that Kenneth then saw in the
admin panel.

Rule: the ONLY suites allowed to run against production are the two sanctioned
nightly-suite files, which use the 3 designated QA accounts
(test.qa1/2/3@trustoffice.app) and self-clean any throwaways:
  - test_api_smoke.py
  - test_data_isolation.py

Every other test file is blocked from collection when the target URL is a
production host. Running against localhost / staging / no URL is unaffected.

Env vars checked (mirrors what the suites themselves read):
  REACT_APP_BACKEND_URL, BACKEND_URL, TEST_BASE_URL
"""

import os
import sys

import pytest
import pytest_asyncio

# PRISTINE motor capture (2026-10-07, class-members integration suites): any
# suite that mongomock-patches motor.motor_asyncio.AsyncIOMotorClient does it
# at MODULE IMPORT (pytest collection order) — a later suite's own capture then
# gets the MOCK and its replica-set fixture silently runs against an in-memory
# fake. conftest is imported before every test module, so this capture is the
# pristine real client class. Suites needing real motor MUST import it from
# here instead of re-capturing (fixes the admin-customers/... contamination).
from motor import motor_asyncio as _motor_aio
REAL_MOTOR_CLIENT_CLASS = _motor_aio.AsyncIOMotorClient

# ---------------------------------------------------------------------------
# Central unit-test Mongo isolation (2026-12-21).
#
# Root cause of 391 order-dependent setup errors: ~20 suites patch
# motor.motor_asyncio.AsyncIOMotorClient at MODULE IMPORT time, and
# database.py builds client/db at module level, so whichever file pytest
# imported first decided the client for every later suite. Routers that did
# `from database import db` held a permanent stale binding. Effect: suites
# that pass 156/157 in isolation produced ~157 setup errors in the combined
# run, incl. "got Future attached to a different loop" and
# "module 'routers' has no attribute 'trusts'".
#
# Fix: choose the client ONCE, before any test module imports, and clear the
# shared mock DB between tests so suites cannot leak documents into each
# other.
#
# OPT-IN via TO_UNIT_MONGO=1 so default CI behaviour is unchanged. Must be
# combined with --ignore=tests/golden: golden is the real-Mongo contract gate
# (84/84 standalone) and it resets database.client to real Motor, which
# deliberately makes this guard trip instead of silently faking it.
#
# MEASURED (pytest tests/ + select_unit_tests.sh + --ignore=tests/golden):
#   before: 391 errors, 107 failed, 2256 passed
#   after:    0 errors,  36 failed, 2633 passed
# ---------------------------------------------------------------------------
_UNIT_MONGO = os.environ.get("TO_UNIT_MONGO") == "1"

if _UNIT_MONGO:
    from mongomock_motor import AsyncMongoMockClient as _MockClient

    _motor_aio.AsyncIOMotorClient = _MockClient
    UNIT_MOCK_CLIENT_CLASS = _MockClient

    # If `database` was imported before this point (possible when a plugin or
    # an earlier conftest pulled it in), its module-level client/db are real
    # Motor objects. Rebind them to the mock rather than aborting: the whole
    # point of this mode is that client identity must not depend on import
    # order, and aborting would just move the order-dependency somewhere else.
    _db_mod = sys.modules.get("database")
    if _db_mod is not None:
        _mock_client = _MockClient(
            os.environ.get("MONGO_URL", "mongodb://localhost:27017")
        )
        _db_mod.client = _mock_client
        _db_mod.db = _mock_client[os.environ.get("DB_NAME", "test_database")]

    # REAL_MOTOR_CLIENT_CLASS is captured above as the genuine class and is used
    # by suites that need a replica set. In shared-mock mode it must also be the
    # mock, otherwise those suites build a REAL client against localhost and we
    # reintroduce exactly the order-dependent split this mode exists to remove.
    # Measured: leaving it real costs ~109 extra failures (36 -> 145).
    REAL_MOTOR_CLIENT_CLASS = _MockClient
else:
    UNIT_MOCK_CLIENT_CLASS = None


def _client_is_mock(client) -> bool:
    if client is None:
        return False
    module = type(client).__module__
    return "mongomock" in module or "Mock" in type(client).__name__


def pytest_collectreport(report):
    """Fail loudly if a suite swaps the client CLASS back to real Motor.

    Only the class is checked here: individual suites legitimately reassign
    database.client during collection (that is the contamination being fixed),
    so instance state during collection is not a valid assertion point. The
    per-test fixture asserts instance state at execution time instead.
    """
    if not _UNIT_MONGO:
        return
    if _motor_aio.AsyncIOMotorClient is not UNIT_MOCK_CLIENT_CLASS:
        pytest.exit(
            f"TO_UNIT_MONGO: client class replaced mid-collection at "
            f"{report.nodeid}. A suite re-patched AsyncIOMotorClient at import; "
            f"that suite cannot participate in a shared-mock run.",
            returncode=3,
        )


@pytest_asyncio.fixture(autouse=True)
async def _clear_unit_mock_db():
    """Clear every collection between tests so suites cannot leak documents.

    Must be async: mongomock-motor's list_collection_names() returns a
    coroutine, so a sync fixture silently clears nothing (measured: sync
    version 145 failed vs async 36 failed on the same selection).

    Fails closed: does nothing unless the client is provably an in-memory
    mock, so a real database can never be wiped by this fixture.
    """
    if not _UNIT_MONGO:
        yield
        return

    database_mod = sys.modules.get("database")
    db = getattr(database_mod, "db", None) if database_mod is not None else None
    client = getattr(database_mod, "client", None) if database_mod is not None else None
    if db is None or not _client_is_mock(client):
        yield
        return

    try:
        for name in await db.list_collection_names():
            await db[name].delete_many({})
    except Exception:  # pragma: no cover - best effort isolation
        pass
    yield

# Tier price IDs are read at module import in routers/subscriptions.py. CI never sets
# them, giving PRICE_IDS entries = None and 500s ("Price ID not configured") that fire
# BEFORE Stripe — which broke tests/test_trust_cap_checkout.py's pass-path detection
# (2026-10-07 CI emails: Backend Tests red since Oct 3). Placeholders make the
# pass-path deterministic in any env: placeholder key/price → Stripe error path.
# setdefault preserves real values in local/prod-shaped envs.
for _env in (
    "STRIPE_TRUSTEE_MONTHLY_PRICE_ID", "STRIPE_TRUSTEE_ANNUAL_PRICE_ID",
    "STRIPE_ESTATE_MONTHLY_PRICE_ID", "STRIPE_ESTATE_ANNUAL_PRICE_ID",
    "STRIPE_ADVISOR_MONTHLY_PRICE_ID", "STRIPE_ADVISOR_ANNUAL_PRICE_ID",
    "STRIPE_WINGPOINT_MONTHLY_PRICE_ID", "STRIPE_WINGPOINT_ANNUAL_PRICE_ID",
    "STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID", "STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID",
):
    os.environ.setdefault(_env, "price_test_placeholder")

PROD_HOST_MARKERS = ("api.trustoffice.app", "app.trustoffice.app", "trustoffice.app")

URL_ENV_VARS = ("REACT_APP_BACKEND_URL", "BACKEND_URL", "TEST_BASE_URL")

# Sanctioned prod suites (designated QA accounts, self-cleaning).
PROD_SANCTIONED_FILES = {"test_api_smoke.py", "test_data_isolation.py"}


def _target_url() -> str:
    for var in URL_ENV_VARS:
        val = (os.environ.get(var) or "").strip()
        if val:
            return val
    return ""


def _is_prod_url(url: str) -> bool:
    if not url:
        return False
    lowered = url.lower()
    return any(marker in lowered for marker in PROD_HOST_MARKERS)


def pytest_collection_modifyitems(config, items):
    """Block non-sanctioned suites from collecting when pointed at prod."""
    url = _target_url()
    if not _is_prod_url(url):
        return

    offending = set()
    for item in items:
        filename = os.path.basename(str(item.fspath))
        if filename not in PROD_SANCTIONED_FILES:
            offending.add(filename)

    if not offending:
        return

    pytest.exit(
        (
            "\n\n*** BLOCKED: PRODUCTION URL + NON-SANCTIONED TEST SUITE ***\n"
            f"Target URL: {url}\n"
            f"Non-sanctioned files in this run: {', '.join(sorted(offending))}\n\n"
            "Only these suites may run against production (they reuse the 3\n"
            "designated QA accounts and self-clean throwaways):\n"
            "  - test_api_smoke.py\n"
            "  - test_data_isolation.py\n\n"
            "All other suites create throwaway accounts in the production user\n"
            "list. Run them against a local/staging backend instead:\n"
            "  REACT_APP_BACKEND_URL=http://localhost:8001 pytest backend/tests/<file>\n"
            "(Unset the URL env vars entirely if your local backend is the default.)\n"
        ),
        returncode=3,
    )


# ---------------------------------------------------------------------------
# Test-environment Discord scrub (2026-10-29 incident gate).
#
# The 2026-10-29 overnight storm paged Kenneth with FAKE alerts from unit
# tests: test_lead_pipeline_fixes.py ran the REAL discord_service
# notify_pipeline_alert via importlib (title "Lead pipeline health check
# FAILED (RED)", details eligible=12/sends=0) and the exec_readback suite
# fired 7 real "removal read-back MISS" pages (user_test_harden /
# dist_still_here) — both because the lane running the suite had Railway
# parity webhook env vars set, so discord_service's "unconfigured → drop"
# branch never triggered.
#
# Gate: unit-test collection MUST start with every Discord webhook var
# unset. Any suite that genuinely needs a webhook URL monkeypatches one;
# nothing may inherit the host's real webhooks into a test process.
# ---------------------------------------------------------------------------
_DISCORD_WEBHOOK_ENV_VARS = (
    "DISCORD_ALERTS_WEBHOOK_URL",
    "DISCORD_TRUSTOFFICE_MAIN_WEBHOOK_URL",
    "DISCORD_ALERT_FALLBACK_WEBHOOK_URL",
    "DISCORD_LEADS_WEBHOOK_URL",
)


def pytest_configure(config):
    for _var in _DISCORD_WEBHOOK_ENV_VARS:
        os.environ.pop(_var, None)


# ---------------------------------------------------------------------------
# TA replay suite (Phase 0.2, ta-reliability-program-2026-12): in-memory Mongo
# + stubbed LLM harness. Opt-in via TA_REPLAY=1 so the combined CI run is
# unaffected; standalone `TA_REPLAY=1 pytest tests/replay` exercises the real
# chat router against mongomock-motor. Merged from tests/replay/conftest.py
# (standalone pytest.ini removed — nested ini broke combined collection).
# ---------------------------------------------------------------------------
if os.environ.get("TA_REPLAY") == "1":
    os.environ.setdefault("MONGO_URL", "mongodb://localhost:27999")
    os.environ.setdefault("DB_NAME", "ta_replay_test")
    os.environ.setdefault("JWT_SECRET", "ta-replay-test-secret")

    import mongomock_motor
    import motor.motor_asyncio as _replay_motor

    _replay_motor.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient