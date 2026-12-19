"""T22 — citation-grounded document Q&A bypasses LLM and passes CitationGuard."""
import pytest

from grounding_gates import CitationGuard
from document_qa import retrieve_document_passages, build_document_qa_answer
from status_cards import build_compliance_status, build_financial_overview
from .conftest import fake_auth_user, seed_user_trust


@pytest.mark.asyncio
async def test_document_qa_with_verified_citation(fresh_db):
    """A document-QA answer cites a real article_reference and keeps it."""
    db = fresh_db
    user = fake_auth_user("U_T22A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T22A")

    raw = (
        "Article IV\n\n"
        "Section 4.1 Distribution Standard.\n"
        "The trustee may distribute income and principal for the health, education, "
        "maintenance, and support of the beneficiary.\n\n"
        "Section 4.2 Principal Invasion.\n"
        "The trustee may invade principal for extraordinary medical expenses.\n\n"
        "Article V\n\n"
        "Section 5.1 Trustee Compensation.\n"
        "The trustee shall receive reasonable compensation.\n"
    )
    await db.trust_document_analysis.insert_one({
        "trust_id": "T_T22A",
        "user_id": user["user_id"],
        "status": "complete",
        "raw_text": raw,
        "extracted_fields": {
            "distribution_standard": {
                "exact_language": "HEMS",
                "type": "HEMS",
                "article_reference": "Article IV, Section 4.1",
            },
            "trustee_compensation": {
                "article_reference": "Article V, Section 5.1",
            },
        },
        "created_at": "2026-12-01T00:00:00+00:00",
    })

    retrieval = await retrieve_document_passages("T_T22A", user["user_id"], "what is the distribution standard")
    assert retrieval is not None
    assert len(retrieval["passages"]) > 0

    answer, citation_note, unknown_note = build_document_qa_answer("what is the distribution standard", retrieval)
    assert "Article IV" in answer or "Section 4.1" in answer or "HEMS" in answer
    assert citation_note is not None

    guarded, flagged = await CitationGuard.check(answer, "T_T22A", user["user_id"])
    assert flagged is False, f"CitationGuard wrongly flagged: {guarded}"
    assert "[citation removed" not in guarded


@pytest.mark.asyncio
async def test_document_qa_strips_fabricated_citation(fresh_db):
    """A document-QA answer with a fabricated citation is caught by CitationGuard."""
    db = fresh_db
    user = fake_auth_user("U_T22B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T22B")

    raw = "Article I\nSection 1.1 The trust is irrevocable.\n"
    await db.trust_document_analysis.insert_one({
        "trust_id": "T_T22B",
        "user_id": user["user_id"],
        "status": "complete",
        "raw_text": raw,
        "extracted_fields": {
            "trust_type": {"article_reference": "Article I, Section 1.1"},
        },
        "created_at": "2026-12-01T00:00:00+00:00",
    })

    # Manually craft an answer that contains a fabricated citation
    bad_answer = (
        "According to your trust instrument, Article VII, Section 99 permits anything. "
        "Also Article I, Section 1.1 says the trust is irrevocable."
    )
    guarded, flagged = await CitationGuard.check(bad_answer, "T_T22B", user["user_id"])
    assert flagged is True
    assert "Article VII" not in guarded
    assert "Article I, Section 1.1" in guarded
    # Member-facing prose only (2026-12-11 citation-gate UX rewrite): the
    # internal "[citation removed ...]" placeholder must never reach a member.
    assert "[citation removed" not in guarded
    assert "Grounding note" not in guarded
    assert "citations were removed" in guarded
    assert "double-check" in guarded


@pytest.mark.asyncio
async def test_document_qa_no_analysis_honest_stub(fresh_db):
    """When no trust document analysis exists, the answer is honest — no fabrication."""
    db = fresh_db
    user = fake_auth_user("U_T22C")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T22C")

    retrieval = await retrieve_document_passages("T_T22C", user["user_id"], "who is the grantor")
    assert retrieval is None

    answer, citation_note, unknown_note = build_document_qa_answer("who is the grantor", {})
    assert "upload" in answer.lower() or "not on file" in answer.lower() or "couldn't find" in answer.lower()
    assert "grantor is" not in answer.lower()  # must not fabricate


# ---------------------------------------------------------------------------
# T23 — Compliance status honesty
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_compliance_card_reflects_missing_data(fresh_db):
    """When state profile is missing, the compliance card says so honestly."""
    db = fresh_db
    user = fake_auth_user("U_T23A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T23A")
    # No state_compliance_profiles seeded

    answer, citation_note, unknown_note = await build_compliance_status("T_T23A", user["user_id"])
    assert "not on file" in answer.lower() or "missing" in answer.lower()
    assert unknown_note is not None


@pytest.mark.asyncio
async def test_compliance_card_with_profile(fresh_db):
    """When state profile exists, the compliance card shows real data."""
    db = fresh_db
    user = fake_auth_user("U_T23B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T23B")
    await db.state_compliance_profiles.insert_one({
        "_id": "CA",
        "state_name": "California",
        "utc_adopted": "no",
        "notice_required": True,
        "notice_timing_days": 60,
        "accounting_frequency": "annual",
        "trustee_removal_standard": "breach of trust",
        "spendthrift_default": True,
    })
    await db.trusts.update_one(
        {"trust_id": "T_T23B"},
        {"$set": {"state_code": "CA"}},
    )

    answer, citation_note, unknown_note = await build_compliance_status("T_T23B", user["user_id"])
    assert "California" in answer
    assert "utc adopted: **no**" in answer.lower()
    assert "notice: **required**" in answer.lower()
    assert unknown_note is None


# ---------------------------------------------------------------------------
# T24 — Financial overview numbers match DB read-back
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_financial_card_numbers_match_db(fresh_db):
    """Financial overview totals must equal DB aggregation."""
    db = fresh_db
    user = fake_auth_user("U_T24A")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24A")

    # Seed assets
    await db.schedule_a_items.insert_many([
        {"trust_id": "T_T24A", "user_id": user["user_id"], "status": "active", "approximate_value": 150000, "category": "real_property", "description": "House"},
        {"trust_id": "T_T24A", "user_id": user["user_id"], "status": "active", "approximate_value": 50000, "category": "financial_accounts", "description": "Brokerage"},
    ])
    # Seed transaction
    await db.transactions.insert_one({
        "trust_id": "T_T24A", "user_id": user["user_id"],
        "amount": 1200, "type": "expense", "category": "legal", "date": "2026-11-15",
        "description": "Attorney fee",
    })
    # Seed distribution
    await db.distribution_records.insert_one({
        "trust_id": "T_T24A", "user_id": user["user_id"],
        "amount": 5000, "beneficiary_name": "Alice", "date": "2026-10-01", "status": "approved",
    })

    answer, citation_note, unknown_note = await build_financial_overview("T_T24A", user["user_id"])
    assert "$200,000.00" in answer  # 150k + 50k
    assert "$1,200.00" in answer
    assert "$5,000.00" in answer
    assert "Alice" in answer


@pytest.mark.asyncio
async def test_financial_card_honest_when_empty(fresh_db):
    """When no financial data exists, the card says so — no false totals."""
    db = fresh_db
    user = fake_auth_user("U_T24B")
    await seed_user_trust(db, user_id=user["user_id"], trust_id="T_T24B")

    answer, citation_note, unknown_note = await build_financial_overview("T_T24B", user["user_id"])
    assert "none on file" in answer.lower() or "none recorded" in answer.lower()
    assert "$0.00" not in answer  # should not show a fabricated zero total
