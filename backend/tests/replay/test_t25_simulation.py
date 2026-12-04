"""T25 — Wave 3 distribution simulation: read-only preview grounded in DB."""
import pytest

from distribution_simulation import simulate_distribution
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_simulation_numbers_match_db(fresh_db):
    """Simulation values are derived from actual DB state, not hardcoded."""
    db = fresh_db
    user = fake_auth_user("U_T25A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T25A")

    # Seed assets
    await db.schedule_a_items.insert_many([
        {"item_id": "SA1", "trust_id": "T_T25A", "user_id": user["user_id"], "category": "cash", "approximate_value": 100000.0, "status": "active"},
        {"item_id": "SA2", "trust_id": "T_T25A", "user_id": user["user_id"], "category": "real_estate", "approximate_value": 400000.0, "status": "active"},
    ])

    # Seed beneficiary with units
    await db.trust_unit_certificates.insert_one({
        "certificate_id": "CERT_T25A",
        "trust_id": "T_T25A",
        "user_id": user["user_id"],
        "holder_name": "Alice",
        "units": 50.0,
        "status": "active",
    })
    await db.trust_unit_certificates.insert_one({
        "certificate_id": "CERT_T25A_B",
        "trust_id": "T_T25A",
        "user_id": user["user_id"],
        "holder_name": "Bob",
        "units": 50.0,
        "status": "active",
    })

    result = await simulate_distribution(
        db, "T_T25A", user["user_id"], "Alice", 25000.0, "education",
    )
    assert result["success"] is True
    assert result["simulation"] is True
    assert result["trust_total_value"] == 500000.0
    assert result["current_cash_on_hand"] == 100000.0
    assert result["remaining_schedule_a_value"] == 475000.0
    assert result["solvency_flag"] is True
    assert result["solvency_concern"] is False
    unit_impact = result["beneficiary_unit_impact"]
    assert unit_impact["current_units"] == 50.0
    assert unit_impact["total_units"] == 100.0


@pytest.mark.asyncio
async def test_simulation_flags_insolvency(fresh_db):
    """When proposed distribution exceeds liquid assets, solvency_flag is False."""
    db = fresh_db
    user = fake_auth_user("U_T25B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T25B")

    await db.schedule_a_items.insert_one({
        "item_id": "SA1", "trust_id": "T_T25B", "user_id": user["user_id"],
        "category": "cash", "approximate_value": 10000.0, "status": "active",
    })
    await db.trust_unit_certificates.insert_one({
        "certificate_id": "CERT_T25B", "trust_id": "T_T25B", "user_id": user["user_id"],
        "holder_name": "Alice", "units": 100.0, "status": "active",
    })

    result = await simulate_distribution(
        db, "T_T25B", user["user_id"], "Alice", 50000.0,
    )
    assert result["solvency_flag"] is False
    assert result["solvency_concern"] is True
    assert result["remaining_liquid_after"] < 0


@pytest.mark.asyncio
async def test_simulation_no_fabricated_beneficiary(fresh_db):
    """When beneficiary does not exist, the simulation is honest — no fabrication."""
    db = fresh_db
    user = fake_auth_user("U_T25C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T25C")

    await db.schedule_a_items.insert_one({
        "item_id": "SA1", "trust_id": "T_T25C", "user_id": user["user_id"],
        "category": "cash", "approximate_value": 50000.0, "status": "active",
    })

    result = await simulate_distribution(
        db, "T_T25C", user["user_id"], "NonExistent", 5000.0,
    )
    assert result["success"] is True
    unit_impact = result["beneficiary_unit_impact"]
    assert "note" in unit_impact
    assert "No active unit certificate" in unit_impact["note"]
