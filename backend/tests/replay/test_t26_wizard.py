"""T26 — Wave 3 quarterly review wizard: grounded proposals, no fabrication."""
import pytest

from quarterly_review_wizard import build_quarterly_review
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_wizard_proposals_grounded_in_attention_items(fresh_db):
    """Proposed action cards derive from real attention items, never fabricated."""
    db = fresh_db
    user = fake_auth_user("U_T26A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T26A")

    # Seed overdue task
    await db.governance_tasks.insert_one({
        "task_id": "TASK_T26A", "trust_id": "T_T26A", "user_id": user["user_id"],
        "title": "File tax return", "status": "open", "due_date": "2026-01-01",
    })

    review = await build_quarterly_review(db, "T_T26A", user["user_id"])
    assert review["trust_id"] == "T_T26A"
    assert any(ai["type"] == "overdue_tasks" for ai in review["attention_items"])
    # Proposed actions should include the task card
    assert any(p["card_type"] == "task_preview" for p in review["proposed_actions"])
    # No fabricated data
    for p in review["proposed_actions"]:
        assert "reason" in p
        assert p["reason"] in ("overdue_tasks", "unconfirmed_distributions", "missing_distribution_minutes", "valuation_staleness")


@pytest.mark.asyncio
async def test_wizard_no_proposals_when_healthy(fresh_db):
    """When no gaps exist, the wizard returns empty proposals honestly."""
    db = fresh_db
    user = fake_auth_user("U_T26B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T26B")

    review = await build_quarterly_review(db, "T_T26B", user["user_id"])
    assert review["proposed_actions"] == [] or len(review["proposed_actions"]) == 0
    assert review["recent_transactions_summary"]["transaction_count"] == 0


@pytest.mark.asyncio
async def test_wizard_valuation_staleness_triggers_asset_update(fresh_db):
    """Stale assets trigger an asset_update_preview card."""
    db = fresh_db
    user = fake_auth_user("U_T26C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T26C")

    await db.schedule_a_items.insert_one({
        "item_id": "SA_T26C", "trust_id": "T_T26C", "user_id": user["user_id"],
        "category": "real_estate", "approximate_value": 200000.0,
        "status": "active", "date_conveyed": "2024-01-01",
        "valuation_date": None,
    })

    review = await build_quarterly_review(db, "T_T26C", user["user_id"])
    assert review["valuation_staleness"]["stale_asset_count"] >= 1
    assert any(p["card_type"] == "asset_update_preview" for p in review["proposed_actions"])


@pytest.mark.asyncio
async def test_wizard_executed_distribution_without_minutes(fresh_db):
    """Executed distributions lacking minutes trigger a distribution_minutes_preview."""
    db = fresh_db
    user = fake_auth_user("U_T26D")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T26D")

    await db.distribution_records.insert_one({
        "distribution_id": "DIST_T26D", "trust_id": "T_T26D", "user_id": user["user_id"],
        "beneficiary_name": "Alice", "amount": 1000.0, "date": "2026-11-01",
        "status": "executed",
    })

    review = await build_quarterly_review(db, "T_T26D", user["user_id"])
    assert any(ai["type"] == "missing_distribution_minutes" for ai in review["attention_items"])
    assert any(p["card_type"] == "distribution_minutes_preview" for p in review["proposed_actions"])


@pytest.mark.asyncio
async def test_wizard_never_fabricates_counts(fresh_db):
    """Attention-item counts come from real DB queries, not hardcoded."""
    db = fresh_db
    user = fake_auth_user("U_T26E")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T26E")

    # Seed exactly 3 unsolved distributions
    for i in range(3):
        await db.distribution_records.insert_one({
            "distribution_id": f"DIST_T26E_{i}", "trust_id": "T_T26E", "user_id": user["user_id"],
            "beneficiary_name": "Alice", "amount": 100.0 * (i + 1), "date": "2026-11-01",
            "status": "review", "solvency_confirmed": False,
        })

    review = await build_quarterly_review(db, "T_T26E", user["user_id"])
    unconfirmed = next((ai for ai in review["attention_items"] if ai["type"] == "unconfirmed_distributions"), None)
    assert unconfirmed is not None
    assert unconfirmed["count"] == 3
