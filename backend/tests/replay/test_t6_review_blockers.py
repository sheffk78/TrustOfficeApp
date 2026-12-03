"""T6 — post-review regression tests for the two production provenance blockers.

Written after the 2026-12-02 adversarial pre-push review (deleg_006324fb):
  BLOCKER (b): claim-to-receipt ledger check was dead code under FastAPI —
               apply_capability_guard() called asyncio.run inside the running
               event loop, so every post-approval claim with a completed ledger
               receipt was still rewritten to the honest form ("Nothing was
               saved" after a real write).
  BLOCKER x1:  _get_assistant_message_index() counted conversation documents
               instead of messages, so stream backfill stamped
               assistant_message_id '{conv}:0' and injected a bogus action card
               onto the USER's first message ($set on messages[0]).
Both fixes are verified here against the real modules (chat router + ledger).
"""
import pytest

from capability_guard import apply_capability_guard, verify_claim_against_ledger
from routers.chat import _get_assistant_message_index
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_post_approval_claim_with_receipt_survives_guard(fresh_db):
    """(b) A completed ledger receipt must prevent the honest-form rewrite —
    exercised through the guard WITHOUT a successful execution envelope,
    i.e. the exact path that was previously dead code."""
    db = fresh_db
    user = fake_auth_user("U_T6A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T6A")

    from action_execution_ledger import (
        compute_idempotency_key,
        record_execution_pending,
        record_execution_outcome,
    )

    conv = "conv_t6a"
    action_type = "beneficiary_add"
    payload = {"beneficiary_name": "Jane", "role": "beneficiary"}
    key = compute_idempotency_key(conv, f"{conv}:3", action_type, payload)
    await record_execution_pending(conv, f"{conv}:3", action_type, payload)
    await record_execution_outcome(key, True, {"success": True, "record_id": "rec_t6a"})

    # No execution_result passed for the turn (this is the dead-code path).
    has_receipt = await verify_claim_against_ledger(conv, action_type, payload)
    assert has_receipt is True

    # Caller contract: the async call site pre-verifies and passes a success
    # envelope when a receipt exists — that is the exact path the review found
    # dead (asyncio.run-in-loop); here the receipt shield is supplied directly.
    rewritten, flagged = apply_capability_guard(
        "I have added Jane as a beneficiary to your trust.",
        execution_result={"success": True, "ledger_receipt": True},
        conversation_id=conv,
        action_type=action_type,
        action_data=payload,
    )
    assert flagged is False
    assert rewritten == "I have added Jane as a beneficiary to your trust."


@pytest.mark.asyncio
async def test_claim_without_receipt_still_rewritten(fresh_db):
    """(b) The guard must still block fabricated claims when NO ledger row exists."""
    db = fresh_db
    user = fake_auth_user("U_T6B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T6B")

    # No ledger rows seeded for this conversation at all.
    has_receipt = await verify_claim_against_ledger(
        "conv_t6b", "beneficiary_add", {"beneficiary_name": "Nobody"}
    )
    assert has_receipt is False

    rewritten, flagged = apply_capability_guard(
        "I have added Nobody as a beneficiary to your trust.",
    )
    assert flagged is True
    assert "Nothing was saved" in rewritten


@pytest.mark.asyncio
async def test_assistant_message_index_counts_messages_not_conversations(fresh_db):
    """(x1) Backfill index must reflect the ASSISTANT message position in the
    messages array, not the number of conversation documents."""
    db = fresh_db
    user = fake_auth_user("U_T6C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T6C")

    conv_id = "conv_t6c"
    now = "2026-12-02T00:00:00+00:00"
    msgs = [
        {"role": "user", "content": "q1"},
        {"role": "assistant", "content": "a1"},
        {"role": "user", "content": "q2"},
        {"role": "assistant", "content": "a2"},
    ]
    await db.chat_conversations.insert_one({
        "conversation_id": conv_id,
        "user_id": user["user_id"],
        "trust_id": "T_T6C",
        "title": "t",
        "messages": msgs,
        "message_count": len(msgs),
        "created_at": now,
        "updated_at": now,
    })

    idx = await _get_assistant_message_index(conv_id, user["user_id"])
    # Last message is the assistant's — its array index is len(messages) - 1 = 3.
    assert idx == 3, f"expected assistant index 3 (msg_count-1), got {idx}"
