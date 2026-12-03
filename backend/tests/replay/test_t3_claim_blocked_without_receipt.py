"""T3 — claim blocked without receipt."""
import pytest

from capability_guard import apply_capability_guard, verify_claim_against_ledger
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_claim_without_receipt_is_blocked(fresh_db):
    db = fresh_db
    user = fake_auth_user("U_T3")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T3")

    text = "I have moved the Schedule A into the vault for you."
    rewritten, flagged = apply_capability_guard(text)
    assert flagged is True
    assert "can't move files into the Vault directly" in rewritten


@pytest.mark.asyncio
async def test_claim_with_ledger_receipt_is_allowed(fresh_db):
    db = fresh_db
    user = fake_auth_user("U_T3B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T3B")

    from action_execution_ledger import (
        compute_idempotency_key,
        record_execution_pending,
        record_execution_outcome,
    )

    conv = "conv_t3b"
    action_type = "beneficiary_preview"
    payload = {"beneficiary_name": "Jane"}
    key = compute_idempotency_key(conv, f"{conv}:1", action_type, payload)
    await record_execution_pending(conv, f"{conv}:1", action_type, payload)
    await record_execution_outcome(
        key,
        True,
        {"success": True, "record_id": "rec_b"},
    )

    text = "I have added the new beneficiary to your trust."
    has_receipt = await verify_claim_against_ledger(conv, action_type, payload)
    assert has_receipt is True

    # Direct ledger receipt check confirms the row exists.
    has_receipt = await verify_claim_against_ledger(conv, action_type, payload)
    assert has_receipt is True

    # apply_capability_guard is intentionally sync; when called with a successful
    # execution_result envelope it leaves the text untouched.
    rewritten, flagged = apply_capability_guard(
        text,
        execution_result={"success": True, "record_id": "rec_b"},
    )
    assert flagged is False
    assert rewritten == text
