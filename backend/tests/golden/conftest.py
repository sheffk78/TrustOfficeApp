"""Golden-path API E2E fixtures.

Boots the full TrustOffice FastAPI app against a local isolated MongoDB.

RUN THIS SUITE ALONE, with tests/golden/ as the testpath root:

    cd backend/tests/golden && ../../venv/bin/python -m pytest .

Do NOT combine it with tests/replay (or set TA_REPLAY=1). tests/conftest.py
swaps AsyncIOMotorClient for mongomock under that flag, so users written by
_provision_user below land in one in-memory mock while the app reads another
— every login then returns 401 and the whole suite looks like an auth regression.
It is not: it is two databases. The guard below turns that silent trap into one
loud error instead of 34 confusing failures (2026-12-20).
"""
import os
import sys
import uuid
import asyncio
import pytest
from datetime import datetime, timezone
from pathlib import Path

# Fail fast on the mongomock collision instead of emitting meaningless 401s.
# tests/conftest.py force-swaps the Motor client when TA_REPLAY=1, and because
# that module sets MONGO_URL with setdefault AFTER ours, our env is silently
# overridden too. Both conditions are fatal to this suite's premise: a real,
# isolated Mongo that the app and the fixtures share.
if os.environ.get("TA_REPLAY") == "1":
    raise RuntimeError(
        "tests/golden cannot run with TA_REPLAY=1. tests/conftest.py replaces "
        "AsyncIOMotorClient with mongomock, so fixture-provisioned users and the "
        "app end up in different databases and every login 401s. Run the golden "
        "suite alone: cd backend/tests/golden && ../../venv/bin/python -m pytest ."
    )

# --- This suite is real-Mongo: undo the UNIT suite's Mongo isolation ----------
# (2026-12-22) TO_UNIT_MONGO=1 is the unit suite's flag; it belongs to a run
# paired with --ignore=tests/golden. The parent tests/conftest.py reads it at
# import, BEFORE this file loads, and then:
#   * replaces motor.motor_asyncio.AsyncIOMotorClient with a shared in-memory
#     mongomock class (and rebinds mongomock_motor.AsyncMongoMockClient),
#   * pins os.environ["DB_NAME"] = "trustoffice_test_unit" (an assignment, so
#     the setdefault below could never win),
#   * rebinds database.client / database.db IF `database` is already imported.
#
# With the flag merely exported in the launching shell, this suite put the app
# on that in-memory mock while its fixtures and the tests that seed through
# pymongo (_sync_db_client in test_p2_legal_fact_gate.py) wrote to real Mongo.
# Measured 2026-12-22, same commit, no product change:
#   TO_UNIT_MONGO=1 -> 4 failed, 80 passed      flag unset -> 84 passed
#   test_suggest_then_confirm              facts list lacks formation_date
#   test_suggest_then_reject               404 "No suggestion found for this field"
#   test_minutes_422_when_unconfirmed...   gate saw no suggested fact -> 200
#   test_auto_confirm_threshold            provision wrote facts to the mock
# test_cross_tenant_isolation passes under the flag for the wrong reason (its
# seeded fact is never visible), so the flag also hides a real check.
#
# Why this can be undone here rather than only reported: pytest loads the parent
# conftest first, but the app's `database` module is NOT imported during
# conftest loading or collection (probed: sys.modules holds no "database" at
# pytest_collection_finish). It is first imported inside the session `app`
# fixture below, which runs after this file. So restoring the real client class
# and this suite's own DB name HERE is in time for database.py to build a real
# Motor client, exactly as it does when the flag was never set.
#
# The real class is reloaded from motor's own installed source file. It cannot
# be taken from tests.conftest.REAL_MOTOR_CLIENT_CLASS: under this flag the
# parent assigns the MOCK to that name (tests/conftest.py, unit branch), and the
# already-imported motor.motor_asyncio module object carries the mock on its
# AsyncIOMotorClient attribute. The file on disk is untouched; a private module
# load of it yields the pristine class.
#
# Scope is this pytest process only: a caller's shell is never modified, and
# the unit run never loads this file (it passes --ignore=tests/golden).
if os.environ.get("TO_UNIT_MONGO") == "1":
    import importlib.util

    _spec = importlib.util.find_spec("motor.motor_asyncio")
    if _spec is None or _spec.origin is None:
        raise RuntimeError(
            "tests/golden cannot undo TO_UNIT_MONGO=1: motor.motor_asyncio source "
            "not found. Run without the flag: env -u TO_UNIT_MONGO python -m "
            "pytest tests/golden"
        )
    _fresh = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_fresh)
    _real_cls = _fresh.AsyncIOMotorClient

    import motor.motor_asyncio as _motor
    _motor.AsyncIOMotorClient = _real_cls

    # The parent conftest keeps TWO more effects of this flag, both keyed off
    # its import-time module globals (not the env var), so clearing the env
    # alone would leave them active:
    #   1. pytest_collectreport aborts the run (exit 3) if
    #      AsyncIOMotorClient is not UNIT_MOCK_CLIENT_CLASS. After the restore
    #      above that identity check would fail, so UNIT_MOCK_CLIENT_CLASS is
    #      pointed at the restored real class in pytest_configure below (the
    #      parent is registered as a plugin module, which is not reachable
    #      through sys.modules by name).
    #   2. the autouse _clear_unit_mock_db fixture wipes only the in-memory mock
    #      store (mongomock.mongo_client), never real Mongo, so it cannot touch
    #      this suite's data; it is left alone.
    # Both are attribute writes on the already-imported parent plugin in THIS
    # process only. tests/conftest.py itself is not edited.
    _RESTORED_REAL_MOTOR_CLASS = _real_cls

    os.environ.pop("TO_UNIT_MONGO", None)
    # Drop the unit-pinned DB name so the setdefault below restores this suite's
    # own isolated database. MONGO_URL is kept when the caller named a golden
    # URL (run-golden-api.sh exports mongodb://127.0.0.1:27018/...); only the
    # bare unit default is dropped so the golden default can take over.
    os.environ.pop("DB_NAME", None)
    if os.environ.get("MONGO_URL") in ("mongodb://localhost:27017", "mongodb://127.0.0.1:27017"):
        os.environ.pop("MONGO_URL", None)
else:
    _RESTORED_REAL_MOTOR_CLASS = None


def pytest_configure(config):
    """Finish undoing TO_UNIT_MONGO: satisfy the parent's class-identity guard.

    The guard (tests/conftest.py pytest_collectreport) runs for every collect
    report and exits 3 unless AsyncIOMotorClient is UNIT_MOCK_CLIENT_CLASS. The
    parent is a registered plugin MODULE object, so find it through the plugin
    manager rather than sys.modules, and set that attribute to the restored
    real class. pytest_configure runs after all conftests are registered and
    before the first collect report.
    """
    if _RESTORED_REAL_MOTOR_CLASS is None:
        return
    for _plugin in config.pluginmanager.get_plugins():
        if getattr(_plugin, "__file__", None) and _plugin.__file__.endswith("tests/conftest.py") \
                and hasattr(_plugin, "pytest_collectreport") \
                and hasattr(_plugin, "UNIT_MOCK_CLIENT_CLASS"):
            _plugin.UNIT_MOCK_CLIENT_CLASS = _RESTORED_REAL_MOTOR_CLASS
            return
    raise RuntimeError(
        "tests/golden could not find the parent tests/conftest.py plugin to "
        "reconcile its TO_UNIT_MONGO class guard. Run without the flag: "
        "env -u TO_UNIT_MONGO python -m pytest tests/golden"
    )

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# --- Env that the app needs at import time ---
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017/trustoffice_golden_e2e")
os.environ.setdefault("DB_NAME", "trustoffice_golden_e2e")
os.environ.setdefault("JWT_SECRET", "golden-api-secret-do-not-use-elsewhere")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3001")
# Stripe must be a syntactically-valid placeholder; real calls will fail gracefully.
os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_placeholder_not_real")
for _price_env in (
    "STRIPE_TRUSTEE_MONTHLY_PRICE_ID", "STRIPE_TRUSTEE_ANNUAL_PRICE_ID",
    "STRIPE_ESTATE_MONTHLY_PRICE_ID", "STRIPE_ESTATE_ANNUAL_PRICE_ID",
    "STRIPE_ADVISOR_MONTHLY_PRICE_ID", "STRIPE_ADVISOR_ANNUAL_PRICE_ID",
    "STRIPE_WINGPOINT_MONTHLY_PRICE_ID", "STRIPE_WINGPOINT_ANNUAL_PRICE_ID",
    "STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID", "STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID",
    "STRIPE_MONTHLY_PRICE_ID", "STRIPE_ANNUAL_PRICE_ID",
):
    # Unique per tier -- a shared value collapses subscriptions.PRICE_ID_TO_PLAN
    # (a value->key reverse map) to one entry. See tests/conftest.py for the
    # measured failure this caused on 2026-12-22.
    os.environ.setdefault(
        _price_env,
        "price_test_" + _price_env[len("STRIPE_"):].lower().replace("_price_id", ""),
    )
os.environ.setdefault("FRONTEND_URL", "http://localhost:3001")
os.environ.setdefault("GOOGLE_CLIENT_ID", "placeholder")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "placeholder")
os.environ.setdefault("TRUSTOFFICE_LEADS_SERVICE_KEY", "golden-leads-key")
os.environ.setdefault("ADMIN_API_KEY", "e2e-admin-key")
os.environ.setdefault("EXTERNAL_API_KEY", "e2e-external-key")
os.environ.setdefault("RATE_LIMIT_DISABLED", "1")  # bypass in-memory per-IP rate limiter for tests

import motor.motor_asyncio  # noqa: E402


# Global event loop shared by all sync-style fixtures/tests — created ON the
# bridge thread at import so Motor clients and coroutines always see one loop.
import concurrent.futures

_BRIDGE_POOL = concurrent.futures.ThreadPoolExecutor(
    max_workers=1, thread_name_prefix="golden-sync-bridge")

_BRIDGE_LOOP_FUTURE = _BRIDGE_POOL.submit(lambda: asyncio.new_event_loop())
_BRIDGE_LOOP = _BRIDGE_LOOP_FUTURE.result()


def _run_sync(coro):
    """Run a coroutine on the bridge loop.

    On Python 3.14, nest_asyncio is incompatible with the new asyncio.Runner
    internals (current_task() -> None inside its patched loop, causing
    AttributeError in anyio task naming). The bridge is a dedicated worker
    thread owning _BRIDGE_LOOP; every caller awaits onto that same loop so
    Motor futures and coroutines never mix loops.
    """
    # Ensure the bridge thread treats _BRIDGE_LOOP as its running loop.
    _BRIDGE_POOL.submit(
        asyncio.set_event_loop, _BRIDGE_LOOP).result()

    return _BRIDGE_POOL.submit(_BRIDGE_LOOP.run_until_complete, coro).result()


def _get_db():
    """Return a fresh Motor client/db pinned to the bridge loop."""
    client = motor.motor_asyncio.AsyncIOMotorClient(
        os.environ["MONGO_URL"],
        io_loop=_BRIDGE_LOOP,
    )
    return client, client[os.environ["DB_NAME"]]


@pytest.fixture(scope="session")
def app():
    """Import the FastAPI app after env vars are set."""
    from server import app as _app
    return _app


@pytest.fixture(scope="session")
def client(app):
    """Sync TestClient for the golden suite."""
    from starlette.testclient import TestClient
    _run_sync(_drop_database())
    with TestClient(app) as _client:
        yield _client
    _run_sync(_drop_database())


async def _drop_database():
    client, _ = _get_db()
    await client.drop_database("trustoffice_golden_e2e")
    client.close()


@pytest.fixture
def unique_email():
    """Factory for unique apie2e email addresses."""
    def _make():
        return f"apie2e+{uuid.uuid4().hex[:12]}@example.com"
    return _make


def _provision_user(email: str, name: str, password: str, is_admin: bool = False):
    """Create a user directly in Mongo so auth tests can login."""
    import bcrypt
    user_id = f"user_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    user_doc = {
        "user_id": user_id,
        "email": email.lower().strip(),
        "name": name,
        "password_hash": bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8"),
        "is_admin": is_admin,
        "created_at": now,
        "updated_at": now,
        "created_via": "golden_e2e",
        "agent_enabled": False,
    }

    async def _insert():
        client, db = _get_db()
        try:
            await db.users.insert_one(user_doc)
        finally:
            client.close()

    _run_sync(_insert())
    return user_doc


def _gift_subscription(client, user_id: str, plan_type: str = "forever_free", reason: str = "golden-e2e"):
    """Gift a subscription to a seeded user via the real admin endpoint."""
    resp = client.post(
        f"/api/admin-api/users/{user_id}/gift-subscription",
        json={"plan_type": plan_type, "reason": reason},
        headers={"X-Admin-API-Key": os.environ["ADMIN_API_KEY"]},
    )
    assert resp.status_code in (200, 201), (
        f"gift_subscription failed ({resp.status_code}): {resp.text}"
    )
    return resp.json()


@pytest.fixture
def register_user(client, unique_email):
    """Factory: returns dict(token, user_id, email, password) by provisioning + login + gift."""
    created = []

    def _build(email=None, name=None, password=None, is_admin=False, plan_type="forever_free"):
        email = (email or unique_email()).lower()
        name = name or "Golden API User"
        password = password or "GoldenPass123"
        user_doc = _provision_user(email, name, password, is_admin)
        resp = client.post("/api/auth/login", json={"email": email, "password": password})
        assert resp.status_code == 200, f"login failed: {resp.text}"
        data = resp.json()
        _gift_subscription(client, user_doc["user_id"], plan_type=plan_type)
        record = {
            "token": data["token"],
            "user_id": user_doc["user_id"],
            "email": email,
            "password": password,
            "is_admin": is_admin,
            "plan_type": plan_type,
        }
        created.append(record)
        return record

    yield _build


@pytest.fixture
def auth_headers():
    def _make(token):
        return {"Authorization": f"Bearer {token}"}
    return _make


@pytest.fixture
def create_trust(client, register_user, auth_headers):
    """Factory: create a trust and return its response dict."""

    def _make(token=None, name=None):
        if token is None:
            user = register_user()
            token = user["token"]
        payload = {
            "name": name or f"Golden Trust {uuid.uuid4().hex[:6]}",
            "trust_type": "revocable_living",
            "jurisdiction": "UT",
            "state_code": "UT",
            "start_date": "2024-01-01",
            "trustees": ["Golden Trustee"],
            "description": "Created by golden-path API suite",
            "review_cadence": "quarterly",
        }
        resp = client.post("/api/trusts", json=payload, headers=auth_headers(token))
        assert resp.status_code == 200, f"create_trust failed: {resp.text}"
        return resp.json()

    return _make
