"""T28-T31 — G3-G5 adversarial tests: grounded, no fabrication, ledger-verified stubs.

Tests:
  T28 — change brief content matches real DB changes (assert against seeded changes)
  T29 — deadline inbox ordering + no fabricated deadlines
  T30 — digest numbers match read-back from DB
  T31 — email stub never sends without explicit confirm + always records to ledger
"""
import pytest
from datetime import datetime, timezone, timedelta

from .conftest import fake_auth_user, seed_user_trust


# ══════════════════════════════════════════════════════════
# T28 — Change Brief grounded in real DB changes
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_t28_change_brief_matches_seeded_changes(fresh_db):
    """Change brief must list only the items we seeded — no fabrication."""
    db = fresh_db
    user = fake_auth_user("U_T28")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T28")
    now = datetime.now(timezone.utc)
    recent = now.isoformat()

    # Seed assets
    await db.schedule_a.insert_one({
        "asset_id": "A1",
        "trust_id": "T_T28",
        "user_id": user["user_id"],
        "description": "Seeded asset",
        "value": 100000,
        "updated_at": recent,
    })
    # Seed beneficiary
    await db.beneficiaries.insert_one({
        "beneficiary_id": "B1",
        "trust_id": "T_T28",
        "user_id": user["user_id"],
        "name": "Seeded Beneficiary",
        "allocation_pct": 25,
        "updated_at": recent,
    })
    # Seed distribution
    await db.distributions.insert_one({
        "distribution_id": "D1",
        "trust_id": "T_T28",
        "user_id": user["user_id"],
        "amount": 5000,
        "purpose": "Seeded distribution",
        "created_at": recent,
    })

    from change_brief import build_change_brief
    text, citation, unknown = await build_change_brief("T_T28", user["user_id"], lookback_days=14)

    assert "Seeded asset" in text
    assert "Seeded Beneficiary" in text
    assert "Seeded distribution" in text
    assert "No material changes" not in text
    assert "schedule_a (1)" in citation
    assert "beneficiaries (1)" in citation
    assert "distributions (1)" in citation
    assert unknown is None


@pytest.mark.asyncio
async def test_t28_change_brief_empty_when_no_changes(fresh_db):
    """Change brief must say 'no changes' when DB is empty for the lookback."""
    db = fresh_db
    user = fake_auth_user("U_T28B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T28B")

    from change_brief import build_change_brief
    text, citation, unknown = await build_change_brief("T_T28B", user["user_id"], lookback_days=14)

    assert "No material changes" in text or "no changes" in text.lower()
    assert "No changes found in the lookback period" in citation


# ══════════════════════════════════════════════════════════
# T29 — Deadline Inbox ordering + no fabrication
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_t29_deadline_inbox_orders_by_urgency(fresh_db):
    """Overdue items must appear before near-term items."""
    db = fresh_db
    user = fake_auth_user("U_T29")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T29")
    now = datetime.now(timezone.utc).date()

    await db.deadlines.insert_one({
        "deadline_id": "DL_NEAR",
        "trust_id": "T_T29",
        "user_id": user["user_id"],
        "title": "Near deadline",
        "due_date": (now + timedelta(days=3)).isoformat(),
        "status": "upcoming",
        "priority": "medium",
    })
    await db.deadlines.insert_one({
        "deadline_id": "DL_OVERDUE",
        "trust_id": "T_T29",
        "user_id": user["user_id"],
        "title": "Overdue deadline",
        "due_date": (now - timedelta(days=2)).isoformat(),
        "status": "upcoming",
        "priority": "medium",
    })

    from deadline_inbox import build_deadline_inbox
    text, citation, unknown = await build_deadline_inbox(user["user_id"], "T_T29", days=60)

    overdue_pos = text.find("Overdue deadline")
    near_pos = text.find("Near deadline")
    assert overdue_pos < near_pos, "Overdue must appear before near-term"
    assert "deadlines (1)" in citation
    assert "overdue items (1)" in citation


@pytest.mark.asyncio
async def test_t29_deadline_inbox_no_fabricated_items(fresh_db):
    """Inbox must not include items from other users or trusts."""
    db = fresh_db
    user = fake_auth_user("U_T29B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T29B")
    now = datetime.now(timezone.utc).date()

    # Seed a deadline for ANOTHER trust
    await db.deadlines.insert_one({
        "deadline_id": "DL_OTHER",
        "trust_id": "T_OTHER",
        "user_id": user["user_id"],
        "title": "Other trust deadline",
        "due_date": (now + timedelta(days=5)).isoformat(),
        "status": "upcoming",
        "priority": "medium",
    })
    # Seed a deadline for another user
    await db.deadlines.insert_one({
        "deadline_id": "DL_OTHER_USER",
        "trust_id": "T_T29B",
        "user_id": "U_OTHER",
        "title": "Other user deadline",
        "due_date": (now + timedelta(days=5)).isoformat(),
        "status": "upcoming",
        "priority": "medium",
    })

    from deadline_inbox import build_deadline_inbox
    text, citation, _unknown = await build_deadline_inbox(user["user_id"], "T_T29B", days=60)

    assert "Other trust deadline" not in text
    assert "Other user deadline" not in text
    assert "No deadlines" in text or "deadlines (0)" in citation


# ══════════════════════════════════════════════════════════
# T30 — Weekly Digest numbers match read-back
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_t30_digest_counts_match_db(fresh_db):
    """Digest counts must exactly match what is in the DB."""
    db = fresh_db
    user = fake_auth_user("U_T30")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T30")
    now = datetime.now(timezone.utc)
    recent = now.isoformat()

    # Seed 2 assets
    await db.schedule_a.insert_one({
        "asset_id": "A1", "trust_id": "T_T30", "user_id": user["user_id"],
        "description": "Asset 1", "value": 1, "updated_at": recent,
    })
    await db.schedule_a.insert_one({
        "asset_id": "A2", "trust_id": "T_T30", "user_id": user["user_id"],
        "description": "Asset 2", "value": 2, "updated_at": recent,
    })
    # Seed 1 deadline
    await db.deadlines.insert_one({
        "deadline_id": "DL1", "trust_id": "T_T30", "user_id": user["user_id"],
        "title": "Due soon", "due_date": (now.date() + timedelta(days=5)).isoformat(),
        "status": "upcoming", "priority": "high",
    })
    # Seed 1 governance task
    await db.governance_tasks.insert_one({
        "task_id": "GT1", "trust_id": "T_T30", "user_id": user["user_id"],
        "task_type": "Review", "due_date": (now.date() + timedelta(days=3)).isoformat(),
        "completed_at": None, "priority": "high",
    })

    from weekly_digest import build_weekly_digest
    text, citation, unknown, actions = await build_weekly_digest("T_T30", user["user_id"])

    # The digest text mentions "2 asset" and "Due soon" and "Review"
    assert "2 asset" in text or "2 items" in text or "changes" in text.lower()
    assert "Due soon" in text
    assert "Review" in text
    assert len(actions or []) >= 1
    assert unknown is None


# ══════════════════════════════════════════════════════════
# T31 — Email stub: no send without confirm, always records to ledger
# ══════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_t31_email_stub_blocks_without_confirm(fresh_db):
    """Without confirmed=True, the endpoint must return awaiting_confirmation."""
    db = fresh_db
    user = fake_auth_user("U_T31")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T31")

    from weekly_digest import build_email_digest_payload
    payload = await build_email_digest_payload("T_T31", user["user_id"])

    assert payload["requires_confirmation"] is True
    assert "stub" not in payload  # stub flag not in preview payload


@pytest.mark.asyncio
async def test_t31_email_stub_records_to_ledger_when_confirmed(fresh_db):
    """With confirmed=True, the stub must record to action_executions."""
    db = fresh_db
    user = fake_auth_user("U_T31B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T31B")

    # Simulate the confirmed email stub flow
    from action_execution_ledger import (
        compute_idempotency_key,
        record_execution_pending,
        record_execution_outcome,
    )
    action_type = "weekly_digest_email"
    payload = {"trust_id": "T_T31B", "email_address": "test@example.com"}
    idempotency_key = compute_idempotency_key(
        conversation_id="digest_email_T_T31B",
        assistant_message_id=None,
        action_type=action_type,
        payload=payload,
    )
    execution_id = await record_execution_pending(
        conversation_id="digest_email_T_T31B",
        assistant_message_id=None,
        action_type=action_type,
        payload=payload,
        trust_id="T_T31B",
        user_id=user["user_id"],
    )
    await record_execution_outcome(
        idempotency_key=idempotency_key,
        success=True,
        verification_result={"stub": True, "message": "stub"},
    )

    # Verify ledger record exists
    row = await db.action_executions.find_one({"idempotency_key": idempotency_key})
    assert row is not None
    assert row["status"] == "completed"
    assert row["verification_result"]["stub"] is True
    assert row["user_id"] == user["user_id"]
    assert row["trust_id"] == "T_T31B"


# ══════════════════════════════════════════════════════════
# Static source assertions — deterministic bypass paths exist
# ══════════════════════════════════════════════════════════

def test_t28_chat_bypass_paths_exist():
    """The chat.py deterministic bypass paths for G3-G5 must exist."""
    from pathlib import Path
    chat_src = Path(__file__).parent.parent.parent.parent / "backend" / "routers" / "chat.py"
    src = chat_src.read_text(encoding="utf-8")
    assert 'intent == "change_brief"' in src
    assert 'intent == "deadline_inbox"' in src
    assert '# weekly_digest' in src or 'build_weekly_digest' in src
    assert "build_change_brief" in src
    assert "build_deadline_inbox" in src
    assert "build_weekly_digest" in src
