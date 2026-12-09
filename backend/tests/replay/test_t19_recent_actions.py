"""T19 — recent actions endpoint shape."""
import pytest

from action_execution_ledger import (
    compute_idempotency_key,
    record_execution_pending,
    record_execution_outcome,
    get_recent_executions,
)
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_recent_executions_returns_rows(fresh_db):
    db = fresh_db
    user = fake_auth_user("U_T19")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T19")

    # Seed a few ledger rows with trust_id
    for i in range(3):
        key = f"key_{i}"
        await record_execution_pending(
            "conv_t19", f"conv_t19:{i}", "distribution_preview",
            {"amount": i}, trust_id="T_T19", user_id=user["user_id"],
        )
        await record_execution_outcome(key, True, {
            "success": True,
            "record_id": f"rec_{i}",
            "collection": "distribution_records",
            "deep_link": f"/distributions/rec_{i}",
            "human_status": f"Distribution {i}",
        })

    rows = await get_recent_executions("T_T19", user["user_id"], limit=5)
    assert len(rows) == 3
    # Newest-first — since all inserted in order, last should appear first
    # because updated_at changes on each outcome.
    # The last row has the most recent updated_at.


@pytest.mark.asyncio
async def test_recent_executions_excludes_other_trusts(fresh_db):
    db = fresh_db
    user = fake_auth_user("U_T19B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_19A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_19B")

    await record_execution_pending(
        "conv_19", "conv_19:0", "minutes_preview",
        {}, trust_id="T_19A", user_id=user["user_id"],
    )
    await record_execution_outcome("key_19a", True, {"record_id": "m1"})

    await record_execution_pending(
        "conv_19b", "conv_19b:0", "asset_preview",
        {}, trust_id="T_19B", user_id=user["user_id"],
    )
    await record_execution_outcome("key_19b", True, {"record_id": "a1"})

    rows_a = await get_recent_executions("T_19A", user["user_id"], limit=5)
    assert len(rows_a) == 1
    assert rows_a[0]["trust_id"] == "T_19A"

    rows_b = await get_recent_executions("T_19B", user["user_id"], limit=5)
    assert len(rows_b) == 1
    assert rows_b[0]["trust_id"] == "T_19B"


@pytest.mark.asyncio
async def test_recent_executions_payload_shape(fresh_db):
    db = fresh_db
    user = fake_auth_user("U_T19C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_19C")

    key = await record_execution_pending(
        "conv_19c", "conv_19c:0", "distribution_preview",
        {"amount": 100}, trust_id="T_19C", user_id=user["user_id"],
    )
    await record_execution_outcome(key, True, {
        "success": True,
        "record_id": "dist_001",
        "collection": "distribution_records",
        "deep_link": "/distributions/dist_001",
        "human_status": "Distribution recorded in review",
        "status": "review",
    })

    rows = await get_recent_executions("T_19C", user["user_id"], limit=1)
    assert len(rows) == 1
    vr = rows[0]["verification_result"] or {}
    assert vr.get("record_id") == "dist_001"
    assert vr.get("collection") == "distribution_records"
    assert vr.get("deep_link") == "/distributions/dist_001"
    assert "human_status" in vr
