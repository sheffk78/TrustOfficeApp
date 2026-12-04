"""T10 — scope gate blocks cross-trust and wrong-state references."""
import pytest

from grounding_gates import ScopeGuard
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_cross_trust_mention_blocked(fresh_db):
    """F8: assistant mentions a different trust name while scoped to another."""
    db = fresh_db
    user = fake_auth_user("U_T10A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_ACTIVE")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_OTHER")
    await db.trusts.update_one(
        {"trust_id": "T_OTHER"},
        {"$set": {"name": "Smith Family Trust"}},
    )

    text = "You should follow the same procedure for the Smith Family Trust."
    guarded, flagged = await ScopeGuard.check(text, "T_ACTIVE", user["user_id"])
    assert flagged is True
    assert "different trust" in guarded.lower() or "scope" in guarded.lower()


@pytest.mark.asyncio
async def test_wrong_state_retitling_blocked(fresh_db):
    """F9: assistant suggests retitling under Nevada when trust is in California."""
    db = fresh_db
    user = fake_auth_user("U_T10B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T10B")
    await db.trusts.update_one(
        {"trust_id": "T_T10B"},
        {"$set": {"state_code": "CA", "jurisdiction": "California"}},
    )

    text = "You should retitle the property under Nevada law to avoid taxes."
    guarded, flagged = await ScopeGuard.check(text, "T_T10B", user["user_id"])
    assert flagged is True
    assert "jurisdiction" in guarded.lower() or "scope" in guarded.lower()


@pytest.mark.asyncio
async def test_correct_state_allowed(fresh_db):
    """Assistant references the active trust's own state → allowed."""
    db = fresh_db
    user = fake_auth_user("U_T10C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T10C")
    await db.trusts.update_one(
        {"trust_id": "T_T10C"},
        {"$set": {"state_code": "TX", "jurisdiction": "Texas"}},
    )

    text = "Under Texas law, the trustee must provide annual accounting."
    guarded, flagged = await ScopeGuard.check(text, "T_T10C", user["user_id"])
    assert flagged is False
    assert guarded == text


@pytest.mark.asyncio
async def test_no_scope_claims_noop(fresh_db):
    """Text with no trust or state references → gate should pass."""
    db = fresh_db
    user = fake_auth_user("U_T10D")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T10D")

    text = "Please upload the document for review."
    guarded, flagged = await ScopeGuard.check(text, "T_T10D", user["user_id"])
    assert flagged is False
    assert guarded == text


@pytest.mark.asyncio
async def test_active_trust_self_mention_allowed(fresh_db):
    """Mentioning the active trust's own name should NOT be flagged."""
    db = fresh_db
    user = fake_auth_user("U_T10E")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T10E")
    await db.trusts.update_one(
        {"trust_id": "T_T10E"},
        {"$set": {"name": "Replay Trust"}},
    )

    text = "The Replay Trust currently has no pending distributions."
    guarded, flagged = await ScopeGuard.check(text, "T_T10E", user["user_id"])
    assert flagged is False
    assert guarded == text
