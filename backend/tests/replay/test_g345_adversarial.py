"""
G345 Adversarial Audit — Goals 3-5 security & isolation tests.

Run with:
    TA_REPLAY=1 pytest backend/tests/replay/test_g345_adversarial.py -v

This file asserts BOTH the business logic and the two security fixes
(Gap A: email-address restriction; Gap B: trust-ownership gating).
"""
import pytest
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI
from fastapi.testclient import TestClient

from .conftest import fake_auth_user, seed_user_trust


# ══════════════════════════════════════════════════════════
# Goal 3 — Change Brief: fabrication / omission / isolation
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_g3_change_brief_accurate_counts(fresh_db):
    """Change brief must match seeded DB changes exactly."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    now = datetime.now(timezone.utc)
    recent = now.isoformat()

    for i in range(2):
        await db.schedule_a.insert_one({
            "asset_id": f"A{i}", "trust_id": "T1", "user_id": user["user_id"],
            "description": f"Asset {i}", "value": i + 1, "updated_at": recent,
        })
    await db.beneficiaries.insert_one({
        "beneficiary_id": "B1", "trust_id": "T1", "user_id": user["user_id"],
        "name": "Beneficiary One", "allocation_pct": 25, "updated_at": recent,
    })
    await db.distributions.insert_one({
        "distribution_id": "D1", "trust_id": "T1", "user_id": user["user_id"],
        "amount": 5000, "purpose": "Seeded distribution", "created_at": recent,
    })

    from change_brief import build_change_brief
    text, citation, _ = await build_change_brief("T1", user["user_id"], lookback_days=14)

    assert "Asset 0" in text
    assert "Asset 1" in text
    assert "Beneficiary One" in text
    assert "Seeded distribution" in text
    assert "schedule_a (2)" in citation
    assert "beneficiaries (1)" in citation
    assert "distributions (1)" in citation


@pytest.mark.asyncio
async def test_g3_change_brief_omits_outdated(fresh_db):
    """Out-of-lookback records must be omitted."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    await db.schedule_a.insert_one({
        "asset_id": "A_OLD", "trust_id": "T1", "user_id": user["user_id"],
        "description": "Old asset", "value": 1, "updated_at": old,
    })

    from change_brief import build_change_brief
    text, _, _ = await build_change_brief("T1", user["user_id"], lookback_days=14)
    assert "Old asset" not in text
    assert "No material changes" in text


@pytest.mark.asyncio
async def test_g3_change_brief_cross_user_leak(fresh_db):
    """User U1 must not see U2's records even under the same trust_id."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    await seed_user_trust(db, user_id="U2", trust_id="T1")
    now = datetime.now(timezone.utc).isoformat()
    await db.schedule_a.insert_one({
        "asset_id": "A_U2", "trust_id": "T1", "user_id": "U2",
        "description": "U2 asset", "value": 1, "updated_at": now,
    })

    from change_brief import build_change_brief
    text, _, _ = await build_change_brief("T1", user["user_id"], lookback_days=14)
    assert "U2 asset" not in text


@pytest.mark.asyncio
async def test_g3_change_brief_cross_trust_leak(fresh_db):
    """User U1 must not see records from trust T2."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T2")
    now = datetime.now(timezone.utc).isoformat()
    await db.schedule_a.insert_one({
        "asset_id": "A_T2", "trust_id": "T2", "user_id": user["user_id"],
        "description": "T2 asset", "value": 1, "updated_at": now,
    })

    from change_brief import build_change_brief
    text, _, _ = await build_change_brief("T1", user["user_id"], lookback_days=14)
    assert "T2 asset" not in text


# ══════════════════════════════════════════════════════════
# Goal 4 — Deadline Inbox: ordering + fabrication
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_g4_deadline_inbox_orders_by_urgency(fresh_db):
    """Overdue items must appear before near-term items."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    today = datetime.now(timezone.utc).date()

    await db.deadlines.insert_one({
        "deadline_id": "DL_NEAR", "trust_id": "T1", "user_id": user["user_id"],
        "title": "Near deadline", "due_date": (today + timedelta(days=3)).isoformat(),
        "status": "upcoming", "priority": "medium",
    })
    await db.deadlines.insert_one({
        "deadline_id": "DL_OVERDUE", "trust_id": "T1", "user_id": user["user_id"],
        "title": "Overdue deadline", "due_date": (today - timedelta(days=2)).isoformat(),
        "status": "upcoming", "priority": "medium",
    })

    from deadline_inbox import build_deadline_inbox
    text, _, _ = await build_deadline_inbox(user["user_id"], "T1", days=60)
    overdue_pos = text.find("Overdue deadline")
    near_pos = text.find("Near deadline")
    assert overdue_pos < near_pos


@pytest.mark.asyncio
async def test_g4_deadline_inbox_no_cross_trust(fresh_db):
    """Inbox scoped to T1 must not show T2 deadlines."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T2")
    today = datetime.now(timezone.utc).date()
    await db.deadlines.insert_one({
        "deadline_id": "DL_T2", "trust_id": "T2", "user_id": user["user_id"],
        "title": "T2 deadline", "due_date": (today + timedelta(days=5)).isoformat(),
        "status": "upcoming", "priority": "medium",
    })

    from deadline_inbox import build_deadline_inbox
    text, _, _ = await build_deadline_inbox(user["user_id"], "T1", days=60)
    assert "T2 deadline" not in text


@pytest.mark.asyncio
async def test_g4_deadline_inbox_no_cross_user(fresh_db):
    """Inbox scoped to U1 must not show U2 deadlines even on same trust."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    await seed_user_trust(db, user_id="U2", trust_id="T1")
    today = datetime.now(timezone.utc).date()
    await db.deadlines.insert_one({
        "deadline_id": "DL_U2", "trust_id": "T1", "user_id": "U2",
        "title": "U2 deadline", "due_date": (today + timedelta(days=5)).isoformat(),
        "status": "upcoming", "priority": "medium",
    })

    from deadline_inbox import build_deadline_inbox
    text, _, _ = await build_deadline_inbox(user["user_id"], "T1", days=60)
    assert "U2 deadline" not in text


@pytest.mark.asyncio
async def test_g4_deadline_inbox_unscoped_shows_all_user_trusts(fresh_db):
    """When trust_id=None, inbox should show all trusts for that user."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T2")
    today = datetime.now(timezone.utc).date()
    await db.deadlines.insert_one({
        "deadline_id": "DL_T1", "trust_id": "T1", "user_id": user["user_id"],
        "title": "T1 deadline", "due_date": (today + timedelta(days=5)).isoformat(),
        "status": "upcoming", "priority": "medium",
    })
    await db.deadlines.insert_one({
        "deadline_id": "DL_T2", "trust_id": "T2", "user_id": user["user_id"],
        "title": "T2 deadline", "due_date": (today + timedelta(days=6)).isoformat(),
        "status": "upcoming", "priority": "medium",
    })

    from deadline_inbox import build_deadline_inbox
    text, _, _ = await build_deadline_inbox(user["user_id"], None, days=60)
    assert "T1 deadline" in text
    assert "T2 deadline" in text


# ══════════════════════════════════════════════════════════
# Goal 5 — Digest: numbers + suggested-action scoping
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_g5_digest_counts_match_db(fresh_db):
    """Digest counts must match DB read-back exactly."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    now = datetime.now(timezone.utc)
    recent = now.isoformat()

    for i in range(3):
        await db.schedule_a.insert_one({
            "asset_id": f"A{i}", "trust_id": "T1", "user_id": user["user_id"],
            "description": f"Asset {i}", "value": i, "updated_at": recent,
        })
    for i in range(2):
        await db.deadlines.insert_one({
            "deadline_id": f"DL{i}", "trust_id": "T1", "user_id": user["user_id"],
            "title": f"Deadline {i}", "due_date": (now.date() + timedelta(days=i + 1)).isoformat(),
            "status": "upcoming", "priority": "high",
        })
    await db.governance_tasks.insert_one({
        "task_id": "GT1", "trust_id": "T1", "user_id": user["user_id"],
        "task_type": "Review", "due_date": (now.date() + timedelta(days=3)).isoformat(),
        "completed_at": None, "priority": "high",
    })

    from weekly_digest import build_weekly_digest
    text, citation, _, actions = await build_weekly_digest("T1", user["user_id"])

    assert "3 assets" in text or "3 asset" in text
    assert "Deadline 0" in text
    assert "Deadline 1" in text
    assert "Review" in text
    assert len(actions) >= 1
    assert citation.startswith("Weekly digest drawn from changes (3)")


@pytest.mark.asyncio
async def test_g5_digest_cross_user_isolation(fresh_db):
    """Digest must not include data belonging to another user."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    await seed_user_trust(db, user_id="U2", trust_id="T2")
    now = datetime.now(timezone.utc).isoformat()
    await db.schedule_a.insert_one({
        "asset_id": "A_U2", "trust_id": "T2", "user_id": "U2",
        "description": "U2 asset", "value": 1, "updated_at": now,
    })

    from weekly_digest import build_weekly_digest
    text, _, _, _ = await build_weekly_digest("T1", user["user_id"])
    assert "U2 asset" not in text
    assert "No material changes" in text or "2 asset" not in text


@pytest.mark.asyncio
async def test_g5_digest_suggested_actions_scoped_to_trust(fresh_db):
    """Suggested actions must reference only the requested trust_id."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")
    now = datetime.now(timezone.utc).isoformat()
    await db.schedule_a.insert_one({
        "asset_id": "A1", "trust_id": "T1", "user_id": user["user_id"],
        "description": "Asset", "value": 1, "updated_at": now,
    })

    from weekly_digest import build_weekly_digest
    text, _, _, actions = await build_weekly_digest("T1", user["user_id"])
    assert len(actions) >= 1
    for a in actions:
        url = a.get("url", "")
        assert "T2" not in url, f"Action URL leaks foreign trust: {url}"


# ══════════════════════════════════════════════════════════
# Goal 5 — Email stub: confirmation gate + address + ledger
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_g5_email_stub_requires_confirmation(fresh_db):
    """Payload preview must flag requires_confirmation=True."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")

    from weekly_digest import build_email_digest_payload
    payload = await build_email_digest_payload("T1", user["user_id"])
    assert payload["requires_confirmation"] is True


@pytest.mark.asyncio
async def test_g5_email_stub_router_blocks_unconfirmed(fresh_db):
    """Endpoint with confirmed=False must NOT create a ledger record."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")

    from routers.attention import router as attention_router
    from dependencies import require_write_access

    app = FastAPI()
    app.include_router(attention_router, prefix="/api")

    async def override_user():
        return {"user_id": "U1", "email": "U1@example.com", "is_admin": False}

    app.dependency_overrides[require_write_access] = override_user
    client = TestClient(app)

    resp = client.post("/api/attention/trusts/T1/weekly-digest/email", json={"confirmed": False})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "awaiting_confirmation"

    # No ledger row should exist
    from action_execution_ledger import get_ledger_record
    row = await get_ledger_record(data["idempotency_key"])
    assert row is None, "Ledger must NOT be written before confirmation"


# ══════════════════════════════════════════════════════════
# Gap A — Email address restriction
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_gap_a_email_stub_rejects_arbitrary_address(fresh_db):
    """Confirmed stub with arbitrary email_address must return 403."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")

    from routers.attention import router as attention_router
    from dependencies import require_write_access

    app = FastAPI()
    app.include_router(attention_router, prefix="/api")

    async def override_user():
        return {"user_id": "U1", "email": "U1@example.com", "is_admin": False}

    app.dependency_overrides[require_write_access] = override_user
    client = TestClient(app)

    evil_email = "attacker@evil.com"
    resp = client.post(
        "/api/attention/trusts/T1/weekly-digest/email",
        json={"confirmed": True, "email_address": evil_email},
    )
    assert resp.status_code == 403
    data = resp.json()
    assert "not authorized" in data["detail"].lower() or "email" in data["detail"].lower()

    # Ledger must NOT contain a row for this rejected request
    from action_execution_ledger import compute_idempotency_key, get_ledger_record
    key = compute_idempotency_key(
        conversation_id="digest_email_T1",
        assistant_message_id=None,
        action_type="weekly_digest_email",
        payload={"trust_id": "T1", "email_address": evil_email},
    )
    row = await get_ledger_record(key)
    assert row is None, "Ledger must NOT record a rejected email send"


@pytest.mark.asyncio
async def test_gap_a_email_stub_accepts_own_address(fresh_db):
    """Confirmed stub with user's own email must succeed and record to ledger."""
    db = fresh_db
    user = fake_auth_user("U1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T1")

    from routers.attention import router as attention_router
    from dependencies import require_write_access

    app = FastAPI()
    app.include_router(attention_router, prefix="/api")

    async def override_user():
        return {"user_id": "U1", "email": "U1@example.com", "is_admin": False}

    app.dependency_overrides[require_write_access] = override_user
    client = TestClient(app)

    own_email = "U1@example.com"
    resp = client.post(
        "/api/attention/trusts/T1/weekly-digest/email",
        json={"confirmed": True, "email_address": own_email},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "completed"
    assert data["ledger_recorded"] is True

    from action_execution_ledger import compute_idempotency_key, get_ledger_record
    key = compute_idempotency_key(
        conversation_id="digest_email_T1",
        assistant_message_id=None,
        action_type="weekly_digest_email",
        payload={"trust_id": "T1", "email_address": own_email},
    )
    row = await get_ledger_record(key)
    assert row is not None
    assert row["status"] == "completed"
    assert row["trust_id"] == "T1"
    assert row["user_id"] == "U1"


# ══════════════════════════════════════════════════════════
# Gap B — Trust ownership validation on endpoints
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_gap_b_change_brief_rejects_foreign_trust(fresh_db):
    """GET /trusts/{trust_id}/change-brief must 403 for a trust the user does not own."""
    db = fresh_db
    await seed_user_trust(db, user_id="U1", trust_id="T1")
    await seed_user_trust(db, user_id="U2", trust_id="T2")

    from routers.attention import router as attention_router
    from dependencies import require_write_access

    app = FastAPI()
    app.include_router(attention_router, prefix="/api")

    async def override_user():
        return {"user_id": "U1", "email": "U1@example.com", "is_admin": False}

    app.dependency_overrides[require_write_access] = override_user
    client = TestClient(app)

    resp = client.get("/api/attention/trusts/T2/change-brief")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_gap_b_weekly_digest_rejects_foreign_trust(fresh_db):
    """GET /trusts/{trust_id}/weekly-digest must 403 for a trust the user does not own."""
    db = fresh_db
    await seed_user_trust(db, user_id="U1", trust_id="T1")
    await seed_user_trust(db, user_id="U2", trust_id="T2")

    from routers.attention import router as attention_router
    from dependencies import require_write_access

    app = FastAPI()
    app.include_router(attention_router, prefix="/api")

    async def override_user():
        return {"user_id": "U1", "email": "U1@example.com", "is_admin": False}

    app.dependency_overrides[require_write_access] = override_user
    client = TestClient(app)

    resp = client.get("/api/attention/trusts/T2/weekly-digest")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_gap_b_email_stub_rejects_foreign_trust(fresh_db):
    """POST /trusts/{trust_id}/weekly-digest/email must 403 for a trust the user does not own."""
    db = fresh_db
    await seed_user_trust(db, user_id="U1", trust_id="T1")
    await seed_user_trust(db, user_id="U2", trust_id="T2")

    from routers.attention import router as attention_router
    from dependencies import require_write_access

    app = FastAPI()
    app.include_router(attention_router, prefix="/api")

    async def override_user():
        return {"user_id": "U1", "email": "U1@example.com", "is_admin": False}

    app.dependency_overrides[require_write_access] = override_user
    client = TestClient(app)

    resp = client.post(
        "/api/attention/trusts/T2/weekly-digest/email",
        json={"confirmed": True},
    )
    assert resp.status_code == 403

    # No ledger row must exist for the foreign trust
    from action_execution_ledger import compute_idempotency_key, get_ledger_record
    key = compute_idempotency_key(
        conversation_id="digest_email_T2",
        assistant_message_id=None,
        action_type="weekly_digest_email",
        payload={"trust_id": "T2", "email_address": None},
    )
    row = await get_ledger_record(key)
    assert row is None, "Ledger must NOT record a rejected foreign-trust request"
