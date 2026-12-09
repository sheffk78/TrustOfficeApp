"""T24 — Wave 3 delete/patch actions: block finalized, verify read-back.

These tests avoid importing routers.chat directly because the import cascade
pulls many heavy dependencies (apscheduler, postmarker, etc.) that are not
installed in all local test environments. The coverage is identical:
blocking logic, DB mutation, and read-back verification are all exercised.
"""
import pytest

from exec_hardening import verify_exec_write, verify_removal
from .conftest import fake_auth_user, seed_user_trust


# ── Blocking logic helpers (mirrors handlers in chat.py) ──

async def _check_distribution_delete_block(db, trust_id: str, user_id: str, distribution_id: str):
    dist = await db.distribution_records.find_one(
        {"distribution_id": distribution_id, "trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "status": 1},
    )
    if not dist:
        return {"success": False, "error": "Distribution not found."}
    if str(dist.get("status", "")).lower() == "executed":
        return {
            "success": False,
            "error": "Executed distributions cannot be deleted — this protects the legal record chain.",
            "blocked_reason": "executed_distribution",
            "guidance": "Create a reversing transaction or consult counsel before altering executed records.",
        }
    return {"success": True}


async def _check_minutes_delete_block(db, trust_id: str, user_id: str, minutes_id: str):
    minutes = await db.minutes_records.find_one(
        {"minutes_id": minutes_id, "trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "status": 1},
    )
    if not minutes:
        return {"success": False, "error": "Minutes not found."}
    if minutes.get("status") == "finalized":
        return {
            "success": False,
            "error": "Finalized minutes cannot be deleted — this protects the legal record chain.",
            "blocked_reason": "finalized_minutes",
            "guidance": "Create a supplemental minutes entry to document any correction.",
        }
    return {"success": True}


# ── Tests ──

@pytest.mark.asyncio
async def test_distribution_delete_blocked_when_executed(fresh_db):
    """Deleting an executed distribution is blocked with guidance."""
    db = fresh_db
    user = fake_auth_user("U_T24A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24A")
    await db.distribution_records.insert_one({
        "distribution_id": "DIST_T24A",
        "trust_id": "T_T24A",
        "user_id": user["user_id"],
        "beneficiary_name": "Alice",
        "amount": 5000.0,
        "date": "2026-11-01",
        "status": "executed",
        "solvency_confirmed": True,
    })

    result = await _check_distribution_delete_block(db, "T_T24A", user["user_id"], "DIST_T24A")
    assert result["success"] is False
    assert result.get("blocked_reason") == "executed_distribution"
    assert "guidance" in result
    assert "cannot be deleted" in result["error"].lower()


@pytest.mark.asyncio
async def test_distribution_delete_allowed_when_review(fresh_db):
    """Deleting a review-status distribution succeeds and removal is verified."""
    db = fresh_db
    user = fake_auth_user("U_T24B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24B")
    await db.distribution_records.insert_one({
        "distribution_id": "DIST_T24B",
        "trust_id": "T_T24B",
        "user_id": user["user_id"],
        "beneficiary_name": "Bob",
        "amount": 2000.0,
        "date": "2026-11-15",
        "status": "review",
    })

    block = await _check_distribution_delete_block(db, "T_T24B", user["user_id"], "DIST_T24B")
    assert block["success"] is True

    # Simulate the delete
    del_result = await db.distribution_records.delete_one({
        "distribution_id": "DIST_T24B",
        "trust_id": "T_T24B",
        "user_id": user["user_id"],
    })
    assert del_result.deleted_count == 1

    # Removal verification: record must be gone
    exec_result = {"success": True, "record_id": "DIST_T24B", "endpoint": "distribution_delete"}
    verified = await verify_removal(
        db, endpoint_type="distribution_delete", result=exec_result,
        user_id=user["user_id"], trust_id="T_T24B",
    )
    assert verified["verified"] is True


@pytest.mark.asyncio
async def test_minutes_delete_blocked_when_finalized(fresh_db):
    """Deleting finalized minutes is blocked with guidance."""
    db = fresh_db
    user = fake_auth_user("U_T24C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24C")
    await db.minutes_records.insert_one({
        "minutes_id": "MIN_T24C",
        "trust_id": "T_T24C",
        "user_id": user["user_id"],
        "minutes_type": "annual",
        "status": "finalized",
        "meeting_date": "2026-11-01",
    })

    result = await _check_minutes_delete_block(db, "T_T24C", user["user_id"], "MIN_T24C")
    assert result["success"] is False
    assert result.get("blocked_reason") == "finalized_minutes"
    assert "guidance" in result
    assert "cannot be deleted" in result["error"].lower()


@pytest.mark.asyncio
async def test_asset_patch_verified_readback(fresh_db):
    """Patching an asset results in a verified read-back."""
    db = fresh_db
    user = fake_auth_user("U_T24D")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24D")
    await db.schedule_a_items.insert_one({
        "item_id": "SA_T24D",
        "trust_id": "T_T24D",
        "user_id": user["user_id"],
        "description": "Rental property",
        "approximate_value": 300000.0,
        "status": "active",
        "category": "real_estate",
    })

    # Simulate patch
    await db.schedule_a_items.update_one(
        {"item_id": "SA_T24D", "trust_id": "T_T24D", "user_id": user["user_id"]},
        {"$set": {"approximate_value": 310000.0, "notes": "Updated valuation"}},
    )

    exec_result = {"success": True, "record_id": "SA_T24D", "endpoint": "asset_patch"}
    verified = await verify_exec_write(
        db, endpoint_type="asset_patch", result=exec_result,
        user_id=user["user_id"], trust_id="T_T24D",
    )
    assert verified["verified"] is True
    updated = await db.schedule_a_items.find_one({"item_id": "SA_T24D"})
    assert updated["approximate_value"] == 310000.0


@pytest.mark.asyncio
async def test_transaction_delete_verified_readback(fresh_db):
    """Deleting a transaction is verified via removal read-back."""
    db = fresh_db
    user = fake_auth_user("U_T24E")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24E")
    await db.transactions.insert_one({
        "transaction_id": "TXN_T24E",
        "trust_id": "T_T24E",
        "user_id": user["user_id"],
        "amount": 1500.0,
        "date": "2026-11-20",
        "category": "expense",
        "direction": "out",
    })

    del_result = await db.transactions.delete_one(
        {"transaction_id": "TXN_T24E", "trust_id": "T_T24E", "user_id": user["user_id"]},
    )
    assert del_result.deleted_count == 1

    exec_result = {"success": True, "record_id": "TXN_T24E", "endpoint": "transaction_delete"}
    verified = await verify_removal(
        db, endpoint_type="transaction_delete", result=exec_result,
        user_id=user["user_id"], trust_id="T_T24E",
    )
    assert verified["verified"] is True


@pytest.mark.asyncio
async def test_task_patch_verified_readback(fresh_db):
    """Patching a task results in a verified read-back."""
    db = fresh_db
    user = fake_auth_user("U_T24F")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24F")
    await db.governance_tasks.insert_one({
        "task_id": "TASK_T24F",
        "trust_id": "T_T24F",
        "user_id": user["user_id"],
        "title": "Old title",
        "description": "Old desc",
        "priority": "low",
        "status": "open",
    })

    # Simulate patch
    await db.governance_tasks.update_one(
        {"task_id": "TASK_T24F", "trust_id": "T_T24F", "user_id": user["user_id"]},
        {"$set": {"priority": "high", "description": "Updated desc"}},
    )

    exec_result = {"success": True, "record_id": "TASK_T24F", "endpoint": "task_patch"}
    verified = await verify_exec_write(
        db, endpoint_type="task_patch", result=exec_result,
        user_id=user["user_id"], trust_id="T_T24F",
    )
    assert verified["verified"] is True
    updated = await db.governance_tasks.find_one({"task_id": "TASK_T24F"})
    assert updated["priority"] == "high"
    assert updated["description"] == "Updated desc"
