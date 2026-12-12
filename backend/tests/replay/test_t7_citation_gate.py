"""T7 — citation gate blocks fabricated legal citations."""
import pytest

from grounding_gates import CitationGuard
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_fabricated_citation_stripped_when_no_analysis(fresh_db):
    """If no trust_document_analysis exists, any citation is unverifiable → stripped."""
    db = fresh_db
    user = fake_auth_user("U_T7A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T7A")

    text = "Under Article VII, Section 21, the trustee may distribute principal."
    guarded, flagged = await CitationGuard.check(text, "T_T7A", user["user_id"])
    assert flagged is True
    assert "citation" in guarded.lower() and "removed" in guarded.lower()
    assert "article vii" not in guarded.lower()


@pytest.mark.asyncio
async def test_verified_citation_allowed(fresh_db):
    """A citation that matches the trust analysis is allowed through."""
    db = fresh_db
    user = fake_auth_user("U_T7B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T7B")

    await db.trust_document_analysis.insert_one({
        "trust_id": "T_T7B",
        "user_id": user["user_id"],
        "status": "complete",
        "extracted_fields": {
            "distribution_standard": {
                "exact_language": "HEMS",
                "type": "HEMS",
                "article_reference": "Article IV, Section 4.1",
            },
            "trustee_powers": [
                {"power": "invest", "article_reference": "Article V, Section 5.2"},
            ],
        },
        "created_at": "2026-12-01T00:00:00+00:00",
    })

    text = "Under Article IV, Section 4.1, distributions follow HEMS."
    guarded, flagged = await CitationGuard.check(text, "T_T7B", user["user_id"])
    assert flagged is False
    assert guarded == text


@pytest.mark.asyncio
async def test_mixed_citations_strip_only_bad(fresh_db):
    """One real + one fabricated citation → strip only the fabricated one."""
    db = fresh_db
    user = fake_auth_user("U_T7C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T7C")

    await db.trust_document_analysis.insert_one({
        "trust_id": "T_T7C",
        "user_id": user["user_id"],
        "status": "complete",
        "extracted_fields": {
            "distribution_standard": {
                "article_reference": "Article III, Section 3.1",
            },
        },
        "created_at": "2026-12-01T00:00:00+00:00",
    })

    text = (
        "Article III, Section 3.1 allows health distributions. "
        "Article VII §21 permits anything."
    )
    guarded, flagged = await CitationGuard.check(text, "T_T7C", user["user_id"])
    assert flagged is True
    assert "Article III, Section 3.1" in guarded
    assert "Article VII" not in guarded
    assert "citation" in guarded.lower() and "removed" in guarded.lower()
