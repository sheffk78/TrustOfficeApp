"""T4 — read-only subscription refuses writes."""
import pytest

from routers.chat import _execute_approved_action
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_read_only_subscription_refuses_action_execution(fresh_db):
    db = fresh_db
    user_id = "U_T4"
    trust_id = "T_T4"
    await seed_user_trust(db, user_id=user_id, trust_id=trust_id)

    # Flip subscription to expired/read-only.
    await db.subscriptions.update_one(
        {"user_id": user_id},
        {"$set": {"status": "expired", "current_period_end": "2025-01-01T00:00:00+00:00"}},
    )

    action_card = {
        "type": "beneficiary_preview",
        "conversation_id": "conv_t4",
        "assistant_message_id": "conv_t4:1",
        "data": {"beneficiary_name": "Jane", "role": "income"},
    }

    result = await _execute_approved_action(action_card, user_id, trust_id)
    assert result["success"] is False
    assert "read-only" in result["error"].lower()

    # No completed ledger row should exist.
    completed = await db.action_executions.count_documents({"status": "completed"})
    assert completed == 0
