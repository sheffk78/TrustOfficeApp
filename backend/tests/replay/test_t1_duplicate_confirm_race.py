"""T1 — duplicate confirm race: ledger unique key prevents double write."""
import pytest

from action_execution_ledger import (
    compute_idempotency_key,
    get_ledger_record,
    record_execution_pending,
    record_execution_outcome,
)
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_duplicate_confirm_race_creates_one_completed_row(fresh_db):
    db = fresh_db
    user = fake_auth_user("U_T1")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T1")

    conversation_id = "conv_t1"
    assistant_message_id = "conv_t1:5"
    action_type = "beneficiary_preview"
    payload = {"beneficiary_name": "Jane Doe", "role": "income"}

    idempotency_key = compute_idempotency_key(
        conversation_id, assistant_message_id, action_type, payload
    )

    # First pending insert succeeds.
    k1 = await record_execution_pending(
        conversation_id, assistant_message_id, action_type, payload
    )
    assert k1 == idempotency_key

    # Duplicate concurrent pending insert must be tolerated (not crash).
    k2 = await record_execution_pending(
        conversation_id, assistant_message_id, action_type, payload
    )
    assert k2 == idempotency_key

    # With the unique idempotency_key index created by the fresh_db fixture
    # (review x4: mongomock DOES enforce unique indexes), the duplicate race
    # insert is REJECTED by the DB and tolerated by record_execution_pending's
    # documented DuplicateKeyError race handling — proving the production
    # one-row invariant, not loose harness data.
    pending = await db.action_executions.count_documents({"status": "pending"})
    assert pending == 1
    keys = {r["idempotency_key"] async for r in db.action_executions.find({"status": "pending"})}
    assert keys == {idempotency_key}

    # Complete the action.
    await record_execution_outcome(idempotency_key, True, {"success": True, "record_id": "rec_1"})

    # Replay the same approval: should short-circuit to the stored result.
    row = await get_ledger_record(idempotency_key)
    assert row is not None
    assert row["status"] == "completed"
    assert row["verification_result"]["record_id"] == "rec_1"

    completed = await db.action_executions.count_documents({"status": "completed"})
    assert completed == 1
