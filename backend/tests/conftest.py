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
# MEASURED 2026-12-21 (pytest tests/ + select_unit_tests.sh + --ignore=tests/golden).
# Re-measured on this machine, same selection, array-split runner (the older
# `pytest tests/ $IGN` form silently collapsed the ignore list into one argv
# entry and reported "no tests ran"; the 36/2633 figure previously written here
# did NOT reproduce and has been replaced with observed data):
#   before any fix: 391 errors, 145 failed, 2524 passed, 16 skipped, 2669 collected
#   after  (this):    0 errors,  41 failed, 2628 passed, 16 skipped, 2669 collected
# Collected total is IDENTICAL before and after, so the pair is comparable.
# Set comparison of failing node-ids: 104 fixed, 0 new, 41 carried over unchanged.
# Each number below is a real full run, not an estimate:
#   chokepoint singleton only, async clear fixture .... 175 failed  (REGRESSED)
#   DB_NAME pin only .................................. 145 failed  (no change)
#   pin + singleton + async clear .....................  71 failed
#   pin + singleton + SYNC clear, pinned DB only ......  48 failed
#   pin + singleton + SYNC clear, ALL databases .......  41 failed  <-- current
# Reproduced twice (468s, 470s) on a reverted tree.
#
# The 41 are triaged, all of them, individually. FIRST ATTEMPT AT THIS WAS WRONG:
# it classified by grepping pytest's tail line, and a collection error ends
# "1 warning, 1 error", which that regex did not match, so those tests were
# recorded as passing. It also left JWT_SECRET unset for standalone runs, while
# 131 test modules touch that variable and several import `server` at module
# scope (which hard-fails without it). Standalone results therefore depended on
# which module was imported first — the very thing being measured. Corrected
# triage pins JWT_SECRET in BOTH modes and classifies by exit code only, so the
# two runs differ solely in TO_UNIT_MONGO. Corrected split:
#   25 fail BOTH ways  -> real defects / env-dependent, NOT caused by this fix
#   11 pass BOTH ways  -> still order-dependent in the combined run. NOT a mock
#                         -store leak: the failing assertion is
#                         "Preview token mismatch: subscription price changed since preview"
#                         from routers/subscriptions.py:1205, raised when
#                         PRICE_ID_TO_PLAN (built once at import, line 112)
#                         disagrees with the subscription's Stripe price id.
#                         Shared import-time pricing table, i.e. the same
#                         territory as the known 78000-vs-75800 WingPoint
#                         pricing failure. Fixing it belongs in that layer, not
#                         in this file.
#    5 pass off, fail on -> caused by this fixture; all in
#                         test_class_member_dashboard.py
#    0 fail off, pass on -> this fix hides nothing that used to fail
# The 5 are NOT this fixture's fault: that suite sets DB_NAME itself, seeds from
# a module-scoped fixture, and is documented "standalone-only" via a skipif that
# a SECOND pytestmark assignment at line 52 overwrites, so the guard never
# applies. Pre-existing bug, out of scope here. Skipping the clear for suites
# with wide-scoped fixtures was tried and REVERTED: it took the run from 41
# failures to 66, because nearly every module-scoped fixture then stopped
# being cleared between tests.
# For the 11: no single test-pair reproduces them (each pair passes), so the
# polluter accumulates across a file rather than arriving from one test.
# Order-independence is REDUCED, NOT PROVEN: test_tenant_isolation.py plus
# test_bland_leads_service.py still fail 57 identically with the flag on and off.
# A real fix for that is a separate change.
# ---------------------------------------------------------------------------
_UNIT_MONGO = os.environ.get("TO_UNIT_MONGO") == "1"

# PIN ONE DATABASE NAME (2026-12-21, third attempt — this is the missing half).
#
# 63 suites each call os.environ.setdefault("DB_NAME", "<their own name>").
# setdefault means only the FIRST suite imported decides the name, and every
# suite then snapshots `db = database.db` at ITS OWN import moment. Measured in
# the real combined run, one process held THREE names simultaneously:
#     os.environ DB_NAME : trustoffice_test_migrate_shares
#     database.db name   : trustoffice_test_cm_dashboard_s1
#     bland.db name      : trustoffice_test
# while routers followed database.db. A test inserting into its frozen snapshot
# wrote to a different DATABASE than the router read -> router returned count==0.
# That is why 45 of 145 failures were one file that passes 63/63 alone.
#
# Setting (not setdefault-ing) DB_NAME here — conftest imports before any test
# module — makes every later setdefault a no-op and every snapshot agree.
# This MUST be paired with the shared-client singleton below: with separate mock
# clients the same name still lands in separate in-memory stores. Both halves are
# required; each alone was measured insufficient (singleton alone: 145 -> 175).
if _UNIT_MONGO:
    os.environ["DB_NAME"] = "trustoffice_test_unit"

if _UNIT_MONGO:
    import mongomock_motor
    from mongomock_motor import AsyncMongoMockClient as _MockClient

    # ONE SHARED STORE (2026-12-21).
    #
    # Suites acquire the mock in TWO different ways:
    #   (a) motor.motor_asyncio.AsyncIOMotorClient = mongomock...AsyncMongoMockClient
    #   (b) mongomock_motor.AsyncMongoMockClient()[DB_NAME]
    # Form (b) mints a BRAND NEW in-memory store per call. Patching only
    # motor.motor_asyncio covers (a) and misses (b) entirely.
    #
    # Probe-verified: two AsyncMongoMockClient() instances share a store: False.
    #
    # It must be a real CLASS, not a factory function: a suite does
    # isinstance(x, mongomock_motor.AsyncMongoMockClient) and a function there
    # raises "isinstance() arg 2 must be a type". A metaclass __call__ that
    # memoises one instance keeps class-ness and guarantees one store.
    #
    # Idempotence: a suite doing `from tests.conftest import X` re-executes this
    # module under the name `tests.conftest`. Without reuse that mints a second
    # class and trips the collection guard on a patch that is actually correct
    # (measured: guard fired at test_class_member_mutations.py).
    _existing_singleton = getattr(
        _motor_aio.AsyncIOMotorClient, "_to_unit_singleton", None
    )

    if _existing_singleton is not None:
        _SharedMockClient = _motor_aio.AsyncIOMotorClient
        _SINGLETON_MOCK = _existing_singleton
    else:
        class _SingletonMockMeta(type(_MockClient)):
            """Every instantiation returns the one shared client instance."""

            def __call__(cls, *args, **kwargs):
                inst = cls.__dict__.get("_to_unit_instance")
                if inst is None:
                    inst = super().__call__(*args, **kwargs)
                    cls._to_unit_instance = inst
                return inst

        class _SharedMockClient(_MockClient, metaclass=_SingletonMockMeta):
            """mongomock client whose instances all alias a single store."""

        _SINGLETON_MOCK = _SharedMockClient(
            os.environ.get("MONGO_URL", "mongodb://localhost:27017")
        )
        # Marker readable from any namespace so the guard can accept a correct
        # patch without comparing class objects across module names.
        _SharedMockClient._to_unit_singleton = _SINGLETON_MOCK

        mongomock_motor.AsyncMongoMockClient = _SharedMockClient
        _motor_aio.AsyncIOMotorClient = _SharedMockClient

    UNIT_MOCK_CLIENT_CLASS = _SharedMockClient

    # If `database` was imported before this point, its module-level client/db
    # are real Motor objects. Rebind to the shared mock and the pinned name so
    # client identity never depends on import order.
    _db_mod = sys.modules.get("database")
    if _db_mod is not None:
        _db_mod.client = _SINGLETON_MOCK
        _db_mod.db = _SINGLETON_MOCK[os.environ["DB_NAME"]]

    # In shared-mock mode this must also be the shared mock, otherwise suites
    # needing a replica set build a REAL client against localhost and we
    # reintroduce exactly the order-dependent split this mode exists to remove.
    REAL_MOTOR_CLIENT_CLASS = _SharedMockClient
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


@pytest.fixture(autouse=True)
def _clear_unit_mock_db(request):
    """Clear every collection between tests so suites cannot leak documents.

    SYNC, not async (2026-12-21). An async autouse fixture does not run for
    sync `TestClient` tests at all — no event loop is created for them. With the
    shared-client singleton, documents then survived between tests and produced
    `assert 2 == 0` in 7 sync suites (measured: 30 regressions, 145 -> 175
    before this fix). The earlier "must be async" note was wrong about the
    reason: the async form fails on the motor wrapper, not on the data.

    Reaching the store: mongomock-motor wraps a plain mongomock.MongoClient,
    which is fully synchronous and exposes list_collection_names() properly.
    Its motor-facing wrapper returns a coroutine for list_collection_names and
    cannot be cleared without a running loop, so go through the inner client.

    Skips suites that manage their own state (2026-12-21, measured). A module
    that seeds through a module- or class-scoped fixture seeds ONCE, then this
    function-scoped fixture wiped the seed before every test. That is what
    produced 5 failures in test_class_member_dashboard.py ("404: Trust not
    found"): its `seeded` fixture is scope="module". Rather than guess which
    fixtures seed, skip clearing for any test whose fixture graph includes a
    wider-than-function scope — such a suite owns its lifecycle and its own
    database name (that suite pins trustoffice_test_cm_dashboard_s1 itself).

    Fails closed: does nothing unless the store is provably an in-memory mock,
    so a real database can never be wiped by this fixture.
    """
    if not _UNIT_MONGO:
        yield
        return

    inner = getattr(_SINGLETON_MOCK, "_AsyncMongoMockClient__client", None)
    if inner is None:
        yield
        return
    try:
        import mongomock
        if not isinstance(inner, mongomock.MongoClient):
            yield
            return
        # Clear EVERY database in the shared store, not just the pinned one.
        # Suites address stores by arbitrary names ("reporttest",
        # "test_exec_readback_audit") rather than os.environ["DB_NAME"], so a
        # pinned-name-only clear left their documents to accumulate across
        # suites (measured: 48 failures, all of them tests that PASSED at
        # baseline — e.g. test_member_reports 65/65 standalone but 2 failed
        # combined). mongomock exposes the live db map privately; fall back to
        # the pinned db if that attribute ever moves.
        dbs = getattr(inner, "list_database_names", None)
        names = dbs() if callable(dbs) else [os.environ["DB_NAME"]]
        for name in names:
            db = inner[name]
            for coll in db.list_collection_names():
                db[coll].delete_many({})
    except Exception:  # pragma: no cover - best effort isolation
        pass
    yield

# Tier price IDs are read at module import in routers/subscriptions.py. CI never sets
# them, giving PRICE_IDS entries = None and 500s ("Price ID not configured") that fire
# BEFORE Stripe — which broke tests/test_trust_cap_checkout.py's pass-path detection
# (2026-10-07 CI emails: Backend Tests red since Oct 3). Placeholders make the
# pass-path deterministic in any env: placeholder key/price → Stripe error path.
# setdefault preserves real values in local/prod-shaped envs.
#
# Unique placeholder PER TIER (was: one shared "price_test_placeholder").
# routers/subscriptions.py builds PRICE_ID_TO_PLAN as a value->key reverse map,
# so ten tiers sharing one value collapsed the map to a single entry
# {'price_test_placeholder': ('wingpoint','monthly')} -- measured 2026-12-22.
# Every reverse lookup for any other tier then resolved to the WRONG plan and
# raised "Preview token mismatch: subscription price changed since preview."
# That is test-infra, not product: in production each tier has a distinct Stripe
# price id. Uniqueness is what makes the placeholder env model reality.
for _env in (
    "STRIPE_TRUSTEE_MONTHLY_PRICE_ID", "STRIPE_TRUSTEE_ANNUAL_PRICE_ID",
    "STRIPE_ESTATE_MONTHLY_PRICE_ID", "STRIPE_ESTATE_ANNUAL_PRICE_ID",
    "STRIPE_ADVISOR_MONTHLY_PRICE_ID", "STRIPE_ADVISOR_ANNUAL_PRICE_ID",
    "STRIPE_WINGPOINT_MONTHLY_PRICE_ID", "STRIPE_WINGPOINT_ANNUAL_PRICE_ID",
    "STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID", "STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID",
):
    os.environ.setdefault(_env, "price_test_" + _env[len("STRIPE_"):].lower().replace("_price_id", ""))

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
    """Block non-sanctioned suites from collecting when pointed at prod,
    and block the golden suite from being collected alongside the mock suite.
    """
    # --- golden/suite-mixing guard (added 2026-12-26) -------------------------
    # tests/golden boots the real app against a real Mongo; this conftest swaps
    # AsyncIOMotorClient for mongomock. Collected together, golden fixtures write
    # users into one database while the app reads another -> every login 401s ->
    # 34 failures that look like an auth regression and are not one.
    # Measured 2026-12-26: `pytest tests/ -k golden` = 34 failed; the same suite
    # as its own root = 84 passed. tests/golden/conftest.py documented this in
    # prose; prose does not fail a build, this does.
    if os.environ.get("TO_ALLOW_MIXED_GOLDEN") != "1":
        _is_golden = lambda i: "tests/golden/" in str(i.fspath).replace("\\", "/")
        _golden = [i for i in items if _is_golden(i)]
        _others = [i for i in items if not _is_golden(i)]
        if _golden and _others:
            pytest.exit(
                "\n\n*** BLOCKED: tests/golden/ MIXED WITH THE MOCK-BACKED SUITE ***\n"
                f"  golden tests: {len(_golden)}\n"
                f"  other tests:  {len(_others)}\n\n"
                "tests/conftest.py swaps AsyncIOMotorClient for mongomock, so the golden\n"
                "suite's users land in one database while the app reads another. Every\n"
                "login returns 401 and the run reports ~34 failures that are not real.\n\n"
                "Run them separately:\n"
                "    pytest tests/ --ignore=tests/golden\n"
                "    cd tests/golden && pytest .\n\n"
                "(Override deliberately with TO_ALLOW_MIXED_GOLDEN=1.)\n",
                returncode=3,
            )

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