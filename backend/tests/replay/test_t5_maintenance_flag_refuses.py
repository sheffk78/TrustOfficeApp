"""T5 — maintenance flag refuses action execution."""
import os

import pytest

from routers.chat import _execute_approved_action
from ta_reliability_config import TAConfig
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_maintenance_flag_refuses_actions(fresh_db):
    db = fresh_db
    user_id = "U_T5"
    trust_id = "T_T5"
    await seed_user_trust(db, user_id=user_id, trust_id=trust_id)

    # Simulate maintenance ON by patching the config class directly.
    original = TAConfig.MAINTENANCE_MODE
    TAConfig.MAINTENANCE_MODE = True
    try:
        action_card = {
            "type": "beneficiary_preview",
            "conversation_id": "conv_t5",
            "assistant_message_id": "conv_t5:1",
            "data": {"beneficiary_name": "Jane"},
        }
        result = await _execute_approved_action(action_card, user_id, trust_id)
        assert result["success"] is False
        assert result.get("maintenance") is True
        assert "under maintenance" in result["error"].lower()

        completed = await db.action_executions.count_documents({"status": "completed"})
        assert completed == 0
    finally:
        TAConfig.MAINTENANCE_MODE = original


@pytest.mark.asyncio
async def test_public_config_exposes_maintenance_flag(fresh_db):
    snapshot = TAConfig.public_snapshot()
    assert "trust_assistant" in snapshot
    assert isinstance(snapshot["trust_assistant"]["maintenance"], bool)
    assert "under maintenance" in snapshot["trust_assistant"]["message"].lower()
