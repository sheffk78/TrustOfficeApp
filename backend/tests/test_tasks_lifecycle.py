
"""Phase 1 lifecycle correctness tests for governance task completion rules.

Covers:
  1. tasks_lifecycle helpers: completed by status, completed_at, or the corrupted
     str(None)+completed_at pattern.
  2. Governance router N/A endpoint happy path + authz + persistence.
  3. Active-task query is used by dependent routers (governance, org_queue).

Pure unit / in-process FastAPI TestClient with mongomock_motor — never hits prod.
"""
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_tasks_lifecycle")
os.environ.setdefault("JWT_SECRET", "test-secret-tasks-lifecycle")
os.environ.setdefault("TOGGLE_INSTITUTION", "true")

import motor.motor_asyncio
import mongomock_motor
motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi import Depends

import database
import dependencies
from database import db
from dependencies import get_current_user
from routers import governance as gov_mod
from routers import org_queue as oq_mod
from services import tasks_lifecycle as tl


USER_ID = "u_lifecycle"
TRUST_ID = "t_lifecycle"


def _seeded_user():
    return {
        "user_id": USER_ID,
        "email": "lifecycle@trustoffice.app",
        "name": "Lifecycle QA",
        "is_admin": False,
    }


@pytest_asyncio.fixture
async def seeded_db(monkeypatch):
    """Fresh mongomock DB seeded with one owner, one trust, one subscription."""
    fresh = mongomock_motor.AsyncMongoMockClient()[os.environ["DB_NAME"]]

    # Rebind every module that captured db at import time.
    for mod in (database, dependencies, gov_mod, oq_mod):
        monkeypatch.setattr(mod, "db", fresh)

    # routers.orgs is imported by org_queue; it also holds its own db binding.
    import routers.orgs as orgs_mod
    monkeypatch.setattr(orgs_mod, "db", fresh)

    # Ensure app routers also see fresh db if they import database/dependencies.
    import routers.auth as auth_router
    import routers.subscriptions as sub_router
    for mod in (auth_router, sub_router):
        if hasattr(mod, "db"):
            monkeypatch.setattr(mod, "db", fresh)

    # tasks_lifecycle imports db inside functions, not at module import; no need to patch.

    await fresh.users.insert_one({
        "user_id": USER_ID,
        "email": "lifecycle@trustoffice.app",
        "name": "Lifecycle QA",
        "is_admin": False,
        "created_at": _now(),
    })
    await fresh.trusts.insert_one({
        "trust_id": TRUST_ID,
        "user_id": USER_ID,
        "name": "Lifecycle Trust",
        "trust_type": "family",
        "created_at": _now(),
        "status": "active",
    })
    await fresh.subscriptions.insert_one({
        "user_id": USER_ID,
        "status": "active",
        "plan": "trustee",
        "current_period_end": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
        "created_at": _now(),
    })
    for coll in ("governance_tasks", "governance_na_feedback", "governance_lifecycle_mismatches"):
        await fresh[coll].delete_many({})
    return fresh


@pytest.fixture
def client(seeded_db, monkeypatch):
    """TestClient with governance router mounted; auth + write access bypassed
    to the seeded active subscription user."""
    app = FastAPI()
    app.include_router(gov_mod.router, prefix="/api")
    app.include_router(oq_mod.router, prefix="/api")

    user = _seeded_user()

    async def fake_user():
        return user

    app.dependency_overrides[get_current_user] = fake_user
    return TestClient(app)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _past(days=1):
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


# ==================== 1. PURE HELPER TESTS ====================


def test_is_task_complete_by_status_completed():
    assert tl.is_task_complete({"status": "completed", "completed_at": None}) is True
    assert tl.is_task_active({"status": "completed", "completed_at": None}) is False


def test_is_task_complete_by_completed_at():
    assert tl.is_task_complete({"status": "pending", "completed_at": _now()}) is True
    assert tl.is_task_active({"status": "pending", "completed_at": _now()}) is False


def test_is_task_complete_by_completed_at_null_status():
    # completed_at set but status literally str(None) -> helper still treats complete
    assert tl.is_task_complete({"status": "None", "completed_at": _now()}) is True
    reason = tl.task_completion_reason({"status": "None", "completed_at": _now()})
    assert reason == tl.REASON_CORRUPTED_NONE


def test_is_task_active_when_status_none_without_completed_at():
    # corrupted str(None) WITHOUT completed_at must stay active so it can be repaired
    assert tl.is_task_active({"status": "None", "completed_at": None}) is True
    assert tl.is_task_complete({"status": "None", "completed_at": None}) is False


def test_is_task_active_normal_pending():
    assert tl.is_task_active({"status": "pending", "completed_at": None}) is True


def test_validate_status_write_rejects_str_none():
    with pytest.raises(ValueError, match="Refusing to write literal string 'None'"):
        tl.validate_status_write("None")


def test_validate_status_write_accepts_clean_values():
    assert tl.validate_status_write("pending") == "pending"
    assert tl.validate_status_write("completed") == "completed"
    assert tl.validate_status_write("  upcoming  ") == "upcoming"
    assert tl.validate_status_write(None) is None
    assert tl.validate_status_write("") is None


def test_active_governance_query_rejects_completed_status_and_completed_at():
    q = tl.active_governance_query()
    # Query shape: $nor over completed_at ne null and status completed
    assert "$nor" in q
    nor = q["$nor"]
    assert {"completed_at": {"$ne": None}} in nor
    assert {"status": "completed"} in nor


def test_filter_active_tasks():
    tasks = [
        {"task_id": "a", "status": "completed", "completed_at": None},
        {"task_id": "b", "status": "pending", "completed_at": _now()},
        {"task_id": "c", "status": "None", "completed_at": None},  # corrupted stays active
        {"task_id": "d", "status": "pending", "completed_at": None},
    ]
    active = tl.filter_active_tasks(tasks)
    ids = {t["task_id"] for t in active}
    assert ids == {"c", "d"}


# ==================== 2. N/A ENDPOINT TESTS ====================


@pytest.mark.asyncio
async def test_why_not_applicable_happy_path(client, seeded_db):
    res = client.post("/api/insights/why-not-applicable", json={
        "trust_id": TRUST_ID,
        "criterion_name": "Annual Review",
        "reason_code": "already_handled_outside_app",
        "note": " handled by attorney",
    })
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["user_id"] == USER_ID
    assert data["trust_id"] == TRUST_ID
    assert data["criterion_name"] == "Annual Review"
    assert data["reason_code"] == "already_handled_outside_app"
    assert data["feedback_id"].startswith("na_")
    assert "created_at" in data

    # persistence
    row = await seeded_db.governance_na_feedback.find_one({"feedback_id": data["feedback_id"]})
    assert row is not None
    assert row["note"] == "handled by attorney"  # stripped + truncated


@pytest.mark.asyncio
async def test_why_not_applicable_invalid_reason(client):
    res = client.post("/api/insights/why-not-applicable", json={
        "trust_id": TRUST_ID,
        "criterion_name": "Annual Review",
        "reason_code": "not_in_allowed_list",
    })
    assert res.status_code == 400, res.text
    assert "Invalid reason_code" in res.json()["detail"]


@pytest.mark.asyncio
async def test_why_not_applicable_missing_trust(client):
    res = client.post("/api/insights/why-not-applicable", json={
        "trust_id": "t_does_not_exist",
        "criterion_name": "Annual Review",
        "reason_code": "other",
    })
    assert res.status_code == 404, res.text


@pytest.mark.asyncio
async def test_why_not_applicable_requires_write_access(client, seeded_db, monkeypatch):
    """If subscription is read-only, the endpoint must 403 via require_write_access."""
    # Make the subscription inactive (none/expired placeholder behavior).
    await seeded_db.subscriptions.delete_one({"user_id": USER_ID})
    res = client.post("/api/insights/why-not-applicable", json={
        "trust_id": TRUST_ID,
        "criterion_name": "Annual Review",
        "reason_code": "other",
    })
    assert res.status_code == 403, res.text


# ==================== 3. ACTIVE QUERY PROPAGATION ====================


@pytest.mark.asyncio
async def test_active_query_used_by_governance_counts(seeded_db, monkeypatch):
    """Insert completed and active tasks; _gather_score_data counts only active."""
    # completed two ways
    await seeded_db.governance_tasks.insert_one({
        "task_id": "task_done_status", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "annual_review", "status": "completed", "completed_at": None,
        "due_date": _past(days=10), "description": "done by status",
    })
    await seeded_db.governance_tasks.insert_one({
        "task_id": "task_done_at", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "quarterly_review", "status": "pending", "completed_at": _now(),
        "due_date": _past(days=10), "description": "done by completed_at",
    })
    # corrupted + completed_at -> suppressed
    await seeded_db.governance_tasks.insert_one({
        "task_id": "task_corrupt_suppressed", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "compensation_review", "status": "None", "completed_at": _now(),
        "due_date": _past(days=10), "description": "corrupted suppressed",
    })
    # active
    await seeded_db.governance_tasks.insert_one({
        "task_id": "task_active", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "distribution_review", "status": "pending", "completed_at": None,
        "due_date": _past(days=1), "description": "active overdue",
    })

    data = await gov_mod._gather_score_data(TRUST_ID, USER_ID, use_cache=False)
    assert data["total_tasks"] == 1, "only the active task should count"
    assert data["overdue_tasks"] == 1, "the active task is overdue"


@pytest.mark.asyncio
async def test_active_query_used_by_org_queue(seeded_db, monkeypatch):
    """org_queue excludes completed tasks from its overdue/upcoming aggregates."""
    ORG_ID = "org_lifecycle"
    MEMBER_ID = "mem_lifecycle"
    OWNER_ID = "u_owner_lifecycle"
    await seeded_db.orgs.insert_one({
        "org_id": ORG_ID, "name": "Lifecycle Firm", "owner_user_id": OWNER_ID,
        "created_at": _now(),
    })
    await seeded_db.org_members.insert_one({
        "member_id": MEMBER_ID, "org_id": ORG_ID, "user_id": USER_ID,
        "email": "lifecycle@trustoffice.app", "name": "Lifecycle QA",
        "role": "member", "status": "active", "invited_at": _now(),
    })
    await seeded_db.trust_grants.insert_one({
        "grant_id": "g_lifecycle", "trust_id": TRUST_ID, "org_id": ORG_ID,
        "member_id": MEMBER_ID, "level": "preparer", "status": "active",
        "granted_by": OWNER_ID, "granted_at": _now(),
    })

    today = datetime.now(timezone.utc)
    today_s = today.strftime("%Y-%m-%d")
    week_s = (today + timedelta(days=7)).strftime("%Y-%m-%d")

    await seeded_db.governance_tasks.insert_one({
        "task_id": "oq_done", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "annual_review", "status": "completed", "completed_at": None,
        "due_date": _past(days=5), "description": "done",
    })
    await seeded_db.governance_tasks.insert_one({
        "task_id": "oq_active", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "quarterly_review", "status": "pending", "completed_at": None,
        "due_date": week_s, "description": "active this week",
    })

    rows = await oq_mod._overview_rows([TRUST_ID], {TRUST_ID: "preparer"}, today_s, week_s)
    assert len(rows) == 1
    assert rows[0]["overdue_count"] == 0
    queue = await oq_mod.org_queue(org_id=ORG_ID, user={"user_id": USER_ID, "email": "lifecycle@trustoffice.app"})
    assert queue["counts"]["overdue"] == 0
    assert queue["counts"]["due_week"] == 1


# ==================== 4. CALENDAR COMPLETION SIGNAL ====================


@pytest.mark.asyncio
async def test_calendar_build_governance_event_completion_flag():
    """calendar._build_governance_event uses is_task_complete for the completed flag."""
    from routers import calendar as cal_mod

    completed_task = {
        "task_id": "c1", "task_type": "annual_review",
        "due_date": "2026-01-01", "description": "review",
        "status": "completed", "completed_at": None,
    }
    ev = cal_mod._build_governance_event(completed_task, {TRUST_ID: "Trust"})
    assert ev["completed"] is True
    assert ev["status"] == "completed"

    active_task = {
        "task_id": "a1", "task_type": "quarterly_review",
        "due_date": "2026-12-31", "description": "q",
        "status": "pending", "completed_at": None,
    }
    ev2 = cal_mod._build_governance_event(active_task, {TRUST_ID: "Trust"})
    assert ev2["completed"] is False


# ==================== 5. AUDIT LOGGING HELPERS ====================


@pytest.mark.asyncio
async def test_log_false_suppression_writes_audit(seeded_db):
    task = {
        "task_id": "mismatch_1", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "annual_review", "status": "completed", "completed_at": None,
    }
    await tl.log_false_suppression(task, "unit_test")
    row = await seeded_db.governance_lifecycle_mismatches.find_one({"task_id": "mismatch_1"})
    assert row is not None
    assert row["reason"] == tl.REASON_STATUS_COMPLETED
    assert row["source"] == "unit_test"


@pytest.mark.asyncio
async def test_log_completion_mismatch_writes_audit(seeded_db):
    task = {
        "task_id": "mismatch_2", "trust_id": TRUST_ID, "user_id": USER_ID,
        "task_type": "annual_review", "status": "completed", "completed_at": None,
    }
    await tl.log_completion_mismatch(task, "unit_test")
    row = await seeded_db.governance_lifecycle_mismatches.find_one({"task_id": "mismatch_2", "reason": "completion_mismatch"})
    assert row is not None
    assert row["source"] == "unit_test"
