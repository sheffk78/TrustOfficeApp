"""Replay scenario runner for Trust Assistant reliability program.

Thin harness: mongomock-motor in-memory DB, stubbed LLM, fast intent/action
inference so tests exercise the real chat router and ledger modules without
a live server or model. Replay-owned fixtures only — the mongomock harness
and env defaults live in tests/conftest.py (opt-in via TA_REPLAY=1).
"""
import os
import sys
from typing import Any, Optional

import pytest

# Skip-guard: replay tests only run when the mongomock harness is active
# (TA_REPLAY=1, set by the dedicated CI step / local opt-in). In any other
# collection context (full-suite, other lanes' runs) the whole suite skips
# instead of erroring on real-Mongo connections or a closed event loop.
if os.environ.get("TA_REPLAY") != "1":
    pytest.skip("TA replay suite requires TA_REPLAY=1", allow_module_level=True)

# Ensure backend modules import before any other fixture.
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

import pytest

from database import db


class StubLLM:
    """Deterministic fake LLM for the chat service."""

    def __init__(self, responses: Optional[list[dict]] = None):
        self.responses = responses or []
        self.call_count = 0

    def __call__(self, **kwargs) -> dict:
        if self.call_count < len(self.responses):
            response = self.responses[self.call_count]
        else:
            response = {"message": "I'm not sure how to respond.", "intent": "general_chat"}
        self.call_count += 1
        return response


@pytest.fixture
async def fresh_db():
    """Drop all collections for an isolated scenario."""
    for name in await db.list_collection_names():
        await db.drop_collection(name)
    # Production invariant (review x4, 2026-12-02): mongomock DOES enforce
    # unique indexes — create the ledger's unique idempotency key so scenario
    # runs prove the real one-row semantics, not loose-duplicate harness data.
    await db.action_executions.create_index(
        [("idempotency_key", 1)], unique=True, name="ux_idempotency_key"
    )
    yield db
    for name in await db.list_collection_names():
        await db.drop_collection(name)


@pytest.fixture
def stub_llm_factory():
    """Factory returning fresh StubLLM instances."""
    def _make(responses: Optional[list[dict]] = None):
        return StubLLM(responses)
    return _make


async def seed_user_trust(db, user_id: str = "U1", trust_id: str = "T1") -> None:
    """Create minimal user/trust/subscription records for write access."""
    now = "2026-12-01T00:00:00+00:00"
    from dependencies import hash_password
    await db.users.replace_one(
        {"user_id": user_id},
        {
            "user_id": user_id,
            "email": f"{user_id}@example.com",
            "name": "Replay Test",
            "password_hash": hash_password("ReplayTest#2026"),
            "is_admin": False,
            "created_at": now,
        },
        upsert=True,
    )
    await db.subscriptions.replace_one(
        {"user_id": user_id},
        {
            "user_id": user_id,
            "plan_type": "trustee",
            "status": "active",
            "current_period_end": "2027-12-01T00:00:00+00:00",
            "is_legacy_price": False,
        },
        upsert=True,
    )
    await db.trusts.replace_one(
        {"trust_id": trust_id},
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "name": "Replay Trust",
            "status": "active",
            "created_at": now,
        },
        upsert=True,
    )


def fake_auth_user(user_id: str = "U1") -> dict:
    """Return a dependency-compatible current_user dict."""
    return {"user_id": user_id, "email": f"{user_id}@example.com", "is_admin": False}
