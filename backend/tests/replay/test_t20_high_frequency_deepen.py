"""T20 — deepen high-frequency actions: distributions and minutes enrichment."""
import pytest

from approval_handler import build_human_status
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_distribution_result_requires_solvency_confirmation(fresh_db):
    """Distribution execution result must carry requires_solvency_confirmation."""
    db = fresh_db
    result = {
        "success": True,
        "record_id": "dist_001",
        "endpoint": "distribution",
        "status": "review",
        "requires_solvency_confirmation": True,
        "solvency_link": "/distributions?approve=dist_001",
    }
    status = build_human_status("distribution", result)
    assert "solvency" in status.lower()
    assert "recusal" in status.lower()


@pytest.mark.asyncio
async def test_minutes_result_is_draft_with_link(fresh_db):
    """Minutes execution result must be draft and carry a review link."""
    db = fresh_db
    result = {
        "success": True,
        "record_id": "min_001",
        "endpoint": "minutes",
        "status": "draft",
        "review_link": "/minutes/min_001",
    }
    status = build_human_status("minutes", result)
    assert "Draft minutes saved" in status
    assert "/minutes/min_001" in status
