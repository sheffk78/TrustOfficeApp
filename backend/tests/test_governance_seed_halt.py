"""GOVERNANCE_SEED_DEFAULTS halt flag — PHASE 0 of the health-score fix.

2026-11-30, JOB TO-HEALTH-SCORE-RESEARCH phase 0.
Evidence: 309 active auto-seeded nonsense prompts in prod (72% of all active
tasks) — annual re-valuation on trusts with no assets, compensation review
with no comp plan, annual review on 7-day-old trusts. See workspace
SYSTEM/reports/2026-11-30-health-score/PHASE-PLAN.md (council-reviewed).

Covers dependencies.create_initial_governance_tasks flag behavior:
  - default (unset / "1"): legacy behavior — 4 default tasks seeded
  - flag off ("0"/"false"/"no"/"off"): no tasks seeded, no exception
Fully in-process (mongomock), no live server, no prod writes.
Pattern follows tests/test_admin_customers_status_filter.py: patch motor at
module import (BEFORE database/dependencies import) so database.db binds to
mongomock; tests then read the SAME binding the seeder writes through.
"""

import asyncio
import os
import sys
from pathlib import Path

import motor.motor_asyncio
import mongomock_motor
import pytest

# Route motor to mongomock BEFORE any backend import touches database.py.
motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

# JWT_SECRET guard (same pattern as test_admin_customers_status_filter.py:21)
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import database  # noqa: E402  (imports AFTER the mongomock patch)
import dependencies  # noqa: E402


@pytest.fixture
def gov_db(monkeypatch):
    """Fresh mongomock bound to BOTH bindings the seeder can see.

    dependencies.py does `from database import db` at import time, so the
    seeder resolves tasks through dependencies.db (module global), not
    database.db. Full-tree runs (run_ci_unit.py) contain suites that rebind
    database.db to a real motor client mid-run (e.g. test_class_member_
    mutations.py via REAL_MOTOR_CLIENT_CLASS), which makes an import-time
    mongomock binding order-dependent. Patching both names per-test with
    monkeypatch makes these tests immune to any earlier suite's rebinding.
    """
    client = mongomock_motor.AsyncMongoMockClient()
    fresh = client["trustoffice"]
    monkeypatch.setattr(database, "db", fresh, raising=True)
    monkeypatch.setattr(dependencies, "db", fresh, raising=False)
    return fresh


@pytest.fixture
def seed_fn():
    from dependencies import create_initial_governance_tasks
    return create_initial_governance_tasks


def _count(gov_db, trust_id):
    return asyncio.get_event_loop().run_until_complete(
        gov_db.governance_tasks.count_documents({"trust_id": trust_id})
    )


def _docs(gov_db, trust_id):
    return asyncio.get_event_loop().run_until_complete(
        gov_db.governance_tasks.find({"trust_id": trust_id}).to_list(length=100)
    )


def test_default_flag_seeds_four_tasks(gov_db, seed_fn, monkeypatch):
    monkeypatch.delenv("GOVERNANCE_SEED_DEFAULTS", raising=False)
    asyncio.get_event_loop().run_until_complete(seed_fn("trust_t1", "user_u1"))

    docs = _docs(gov_db, "trust_t1")
    types = {d["task_type"] for d in docs}
    assert types == {
        "annual_review", "quarterly_review",
        "compensation_review", "asset_revaluation",
    }
    assert len(docs) == 4
    # every seeded task is born uncompleted, status not the corrupted "None"
    for d in docs:
        assert d.get("completed_at") is None
        assert d.get("status") != "None"


def test_flag_on_explicit_seeds_same(gov_db, seed_fn, monkeypatch):
    monkeypatch.setenv("GOVERNANCE_SEED_DEFAULTS", "1")
    asyncio.get_event_loop().run_until_complete(seed_fn("trust_t2", "user_u2"))
    assert _count(gov_db, "trust_t2") == 4


@pytest.mark.parametrize("off_value", ["0", "false", "no", "off", "False", "OFF"])
def test_flag_off_halts_seeding(gov_db, seed_fn, monkeypatch, off_value):
    monkeypatch.setenv("GOVERNANCE_SEED_DEFAULTS", off_value)
    asyncio.get_event_loop().run_until_complete(seed_fn("trust_t3", "user_u3"))
    assert _count(gov_db, "trust_t3") == 0


def test_flag_off_is_silent_nothrow(gov_db, seed_fn, monkeypatch):
    """Halt must never break provisioning — callers are best-effort."""
    monkeypatch.setenv("GOVERNANCE_SEED_DEFAULTS", "0")
    result = asyncio.get_event_loop().run_until_complete(
        seed_fn("trust_t4", "user_u4")
    )
    assert result is None  # clean return, no exception
