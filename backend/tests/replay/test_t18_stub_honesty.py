"""T18 — stub honesty: incomplete actions never claim completion."""
import pytest

from approval_handler import build_success_message, build_human_status
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_minutes_draft_honest_form(fresh_db):
    """Minutes draft must say 'draft saved' and name the next step."""
    db = fresh_db
    result = {
        "success": True,
        "record_id": "min_001",
        "endpoint": "minutes",
        "status": "draft",
        "review_link": "/minutes/min_001",
    }
    text = build_success_message("minutes", result, "minutes")
    assert "draft" in text.lower()
    assert "Done" not in text


@pytest.mark.asyncio
async def test_distribution_review_honest_form(fresh_db):
    """Distribution in review must name the solvency step."""
    db = fresh_db
    result = {
        "success": True,
        "record_id": "dist_001",
        "endpoint": "distribution",
        "status": "review",
        "requires_solvency_confirmation": True,
    }
    text = build_success_message("distribution", result, "distribution")
    assert "solvency" in text.lower()
    assert "recusal" in text.lower()
    assert "Done" not in text


@pytest.mark.asyncio
async def test_document_upload_stub_exact_next_step(fresh_db):
    """Document upload stub gives exact next step, not 'Done'."""
    db = fresh_db
    result = {
        "success": True,
        "record_id": "doc_001",
        "endpoint": "document_upload",
        "pending_upload": True,
    }
    text = build_success_message("document upload", result, "document_upload")
    assert "Vault page" in text or "vault" in text.lower()
    assert "Done" not in text


@pytest.mark.asyncio
async def test_human_status_for_all_stub_types(fresh_db):
    """build_human_status returns honest text for every known stub type."""
    db = fresh_db
    stubs = [
        ("document_upload", {"pending_upload": True}, "Vault page"),
        ("distribution", {"status": "review"}, "solvency"),
        ("minutes", {"status": "draft"}, "Minutes page"),
        ("distribution_minutes", {"status": "draft"}, "Minutes page"),
    ]
    for endpoint_type, result_extra, expected_phrase in stubs:
        result = {"success": True, "record_id": "r1", **result_extra}
        status = build_human_status(endpoint_type, result)
        assert expected_phrase.lower() in status.lower(), f"Missing '{expected_phrase}' in {status}"
        assert "Done" not in status, f"Stub said Done: {status}"
