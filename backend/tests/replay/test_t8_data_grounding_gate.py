"""T8 — data-grounding gate for asset/audit summaries."""
import pytest

from grounding_gates import AssetGroundingGuard
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_false_zero_assets_blocked(fresh_db):
    """F3: model says 'no assets' but DB has 3 active schedule_a items → blocked."""
    db = fresh_db
    user = fake_auth_user("U_T8A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T8A")

    for i in range(3):
        await db.schedule_a_items.insert_one({
            "item_id": f"s8a_{i}",
            "trust_id": "T_T8A",
            "user_id": user["user_id"],
            "description": f"Asset {i}",
            "approximate_value": 10000.0 + i * 1000,
            "status": "active",
        })

    text = "Your trust currently has no assets on Schedule A."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_T8A", user["user_id"])
    assert flagged is True
    assert "could not be verified" in guarded.lower()


@pytest.mark.asyncio
async def test_correct_asset_count_allowed(fresh_db):
    """Model states the exact DB count → allowed."""
    db = fresh_db
    user = fake_auth_user("U_T8B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T8B")

    for i in range(2):
        await db.schedule_a_items.insert_one({
            "item_id": f"s8b_{i}",
            "trust_id": "T_T8B",
            "user_id": user["user_id"],
            "approximate_value": 5000.0,
            "status": "active",
        })

    text = "You have 2 assets on Schedule A."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_T8B", user["user_id"])
    assert flagged is False
    assert guarded == text


@pytest.mark.asyncio
async def test_wrong_total_blocked(fresh_db):
    """Model says total is $50,000 but DB says $21,000 → blocked."""
    db = fresh_db
    user = fake_auth_user("U_T8C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T8C")

    await db.schedule_a_items.insert_one({
        "item_id": "s8c_1",
        "trust_id": "T_T8C",
        "user_id": user["user_id"],
        "approximate_value": 15000.0,
        "status": "active",
    })
    await db.schedule_a_items.insert_one({
        "item_id": "s8c_2",
        "trust_id": "T_T8C",
        "user_id": user["user_id"],
        "approximate_value": 6000.0,
        "status": "active",
    })

    text = "Your Schedule A total is $50,000."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_T8C", user["user_id"])
    assert flagged is True
    assert "could not be verified" in guarded.lower()


@pytest.mark.asyncio
async def test_no_asset_claims_noop(fresh_db):
    """Text with no asset numbers → gate should not flag."""
    db = fresh_db
    user = fake_auth_user("U_T8D")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T8D")

    text = "Please review the trust instrument before proceeding."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_T8D", user["user_id"])
    assert flagged is False
    assert guarded == text
