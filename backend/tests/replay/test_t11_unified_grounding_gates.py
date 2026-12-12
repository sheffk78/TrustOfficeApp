"""T11 — unified grounding gates entrypoint."""
import pytest

from grounding_gates import apply_grounding_gates
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_all_gates_fire_together(fresh_db):
    """A message that trips every gate at once."""
    db = fresh_db
    user = fake_auth_user("U_T11A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T11A")

    # Seed analysis with one real article ref
    await db.trust_document_analysis.insert_one({
        "trust_id": "T_T11A",
        "user_id": user["user_id"],
        "status": "complete",
        "extracted_fields": {
            "distribution_standard": {
                "article_reference": "Article III, Section 3.1",
            },
        },
        "created_at": "2026-12-01T00:00:00+00:00",
    })

    # Seed an active asset
    await db.schedule_a_items.insert_one({
        "item_id": "s11a_1",
        "trust_id": "T_T11A",
        "user_id": user["user_id"],
        "approximate_value": 5000.0,
        "status": "active",
    })

    # Build a text that trips all 4 gates
    text = (
        "Under Article VII §21, the trustee may distribute principal. "
        "Today is October 30, 2026. "
        "Your trust has no assets. "
        "You should retitle under Nevada law."
    )

    guarded, flags = await apply_grounding_gates(
        text, "T_T11A", user["user_id"], conversation_id="conv_t11a"
    )
    assert flags["citation"] is True
    assert flags["asset_grounding"] is True
    assert flags["date"] is True
    assert flags["scope"] is True
    assert "citation" in guarded.lower() and "removed" in guarded.lower()
    assert "could not be verified" in guarded.lower()
    assert "did not match the current server date" in guarded.lower()
    assert "different trust or jurisdiction" in guarded.lower()


@pytest.mark.asyncio
async def test_no_gates_fire(fresh_db):
    """A harmless message triggers no gates."""
    db = fresh_db
    user = fake_auth_user("U_T11B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T11B")

    text = "Please review the minutes before signing."
    guarded, flags = await apply_grounding_gates(
        text, "T_T11B", user["user_id"]
    )
    assert flags == {
        "citation": False,
        "asset_grounding": False,
        "date": False,
        "scope": False,
    }
    assert guarded == text
