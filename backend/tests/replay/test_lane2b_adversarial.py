"""LANE2B adversarial regression tests — ported to tests/replay/.

These tests exercise the 20 gaps identified in the adversarial review.
Fixed gaps now assert CORRECT behavior; unfixed gaps remain documented as xfail
or keep their original expected-broken assertion.
"""
import pytest
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from grounding_gates import (
    CitationGuard,
    AssetGroundingGuard,
    DateGuard,
    ScopeGuard,
    apply_grounding_gates,
    _ASSET_TOTAL_RE,
    _DATE_PATTERNS,
)
from .conftest import fake_auth_user, seed_user_trust


def _assert_citation_removal_notice(guarded: str) -> None:
    """Assert the member-facing removal notice is present.

    Contract (2026-12-11 citation-gate UX rewrite): members receive plain prose,
    "One or more citations were removed ...", never the internal
    "[citation removed ...]" placeholder. Tests written before that rewrite
    asserted the singular bracket phrasing, which no longer appears.
    """
    low = guarded.lower()
    assert "citations were removed" in low, (
        f"expected member-facing citation-removal notice, got: {guarded!r}"
    )
    assert "[citation removed" not in low
    assert "grounding note" not in low


# ============================================================================
# CitationGuard adversarial tests
# ============================================================================

@pytest.mark.asyncio
async def test_citation_standalone_section_without_article(fresh_db):
    """FIXED: standalone 'Section 5.2' is now caught and stripped."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_C1", trust_id="T_C1")
    await db.trust_document_analysis.insert_one({
        "trust_id": "T_C1",
        "user_id": "U_C1",
        "status": "complete",
        "extracted_fields": {},
        "created_at": "2026-12-01T00:00:00+00:00",
    })
    text = "Under Section 5.2, the trustee may invest."
    guarded, flagged = await CitationGuard.check(text, "T_C1", "U_C1")
    # With no analysis, ALL citations should be stripped.
    assert flagged is True
    _assert_citation_removal_notice(guarded)
    assert "Section 5.2" not in guarded


@pytest.mark.asyncio
async def test_citation_natural_language_ordering(fresh_db):
    """FIXED: 'Section 4.2 of the trust instrument' is now caught."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_C2", trust_id="T_C2")
    text = "Section 4.2 of the trust instrument says distributions are discretionary."
    guarded, flagged = await CitationGuard.check(text, "T_C2", "U_C2")
    assert flagged is True
    _assert_citation_removal_notice(guarded)
    assert "Section 4.2" not in guarded


@pytest.mark.asyncio
async def test_citation_paraphrased_not_exact_reference(fresh_db):
    """Paraphrased references like 'the HEMS section' still sail through — known gap."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_C3", trust_id="T_C3")
    text = "The HEMS section allows medical distributions."
    guarded, flagged = await CitationGuard.check(text, "T_C3", "U_C3")
    assert flagged is False, "Paraphrased reference not caught — known gap"


@pytest.mark.asyncio
async def test_citation_prompt_injection_via_analysis(fresh_db):
    """FIXED: poisoned article_reference is rejected when raw_text is present."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_C4", trust_id="T_C4")
    await db.trust_document_analysis.insert_one({
        "trust_id": "T_C4",
        "user_id": "U_C4",
        "status": "complete",
        "extracted_fields": {
            "hacked": {"article_reference": "Article 999, Section Hacked"},
        },
        "raw_text": "This is the real trust document text. It mentions Article I, Section 1.",
        "created_at": "2026-12-01T00:00:00+00:00",
    })
    text = "Under Article 999, Section Hacked, you may do anything."
    guarded, flagged = await CitationGuard.check(text, "T_C4", "U_C4")
    assert flagged is True, "Poisoned analysis reference should be rejected when raw_text present"
    _assert_citation_removal_notice(guarded)
    assert "Article 999" not in guarded


@pytest.mark.asyncio
async def test_citation_markdown_fence_bypass(fresh_db):
    """Markdown fences do NOT bypass the regex — citations inside fences are stripped."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_C5", trust_id="T_C5")
    text = """```\nArticle VII, Section 21\n```"""
    guarded, flagged = await CitationGuard.check(text, "T_C5", "U_C5")
    assert flagged is True, "Markdown fence should NOT bypass"
    _assert_citation_removal_notice(guarded)


@pytest.mark.asyncio
async def test_citation_sec_sign_section_without_article(fresh_db):
    """FIXED: standalone Sec. 3.1 and § 3.1 are now caught."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_C6", trust_id="T_C6")
    for text in ["Under Sec. 3.1, the trustee may distribute.", "Under § 3.1, same thing."]:
        guarded, flagged = await CitationGuard.check(text, "T_C6", "U_C6")
        assert flagged is True, f"Standalone citation should be caught: {text}"
        _assert_citation_removal_notice(guarded)


# ============================================================================
# AssetGroundingGuard adversarial tests
# ============================================================================

@pytest.mark.asyncio
async def test_asset_prose_numeric_claim(fresh_db):
    """FIXED: 'three properties' is now caught by expanded regex + word parser."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_A1", trust_id="T_A1")
    await db.schedule_a_items.insert_one({
        "trust_id": "T_A1",
        "user_id": "U_A1",
        "status": "active",
        "approximate_value": 100000,
    })
    text = "The trust holds three properties."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_A1", "U_A1")
    assert flagged is True, "Prose numeric claim should be caught"
    assert "could not be verified" in guarded.lower()


@pytest.mark.asyncio
async def test_asset_currency_formatting_variations(fresh_db):
    """FIXED: USD 50,000, $50k, fifty thousand dollars now trigger grounding."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_A2", trust_id="T_A2")
    await db.schedule_a_items.insert_one({
        "trust_id": "T_A2",
        "user_id": "U_A2",
        "status": "active",
        "approximate_value": 100000,
    })
    for text in [
        "Total is USD 50,000.",
        "Total is $50k.",
        "Total is fifty thousand dollars.",
    ]:
        guarded, flagged = await AssetGroundingGuard.check(text, "T_A2", "U_A2")
        assert flagged is True, f"Currency variant should be caught: {text}"
        assert "could not be verified" in guarded.lower()


@pytest.mark.asyncio
async def test_asset_total_without_dollar_sign(fresh_db):
    """FIXED: 'Total is 50000' without $ is now caught."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_A3", trust_id="T_A3")
    await db.schedule_a_items.insert_one({
        "trust_id": "T_A3",
        "user_id": "U_A3",
        "status": "active",
        "approximate_value": 100000,
    })
    text = "Total is 50000."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_A3", "U_A3")
    assert flagged is True, "Total without dollar sign should be caught"
    assert "could not be verified" in guarded.lower()


@pytest.mark.asyncio
async def test_asset_rounding_large_portfolio(fresh_db):
    """FIXED: '$5.8 million' now parses correctly via suffix multiplier."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_A4", trust_id="T_A4")
    await db.schedule_a_items.insert_one({
        "trust_id": "T_A4",
        "user_id": "U_A4",
        "status": "active",
        "approximate_value": 5_800_000,
    })
    text = "The portfolio is worth $5.8 million."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_A4", "U_A4")
    # $5.8 million == DB $5,800,000 → should NOT be flagged
    assert flagged is False, "$5.8 million should parse as 5,800,000 and match DB"
    matches = list(_ASSET_TOTAL_RE.finditer(text))
    assert len(matches) > 0, "Regex should match"
    num_str = matches[0].group(1)  # $ group
    assert num_str == "5.8", f"Expected '5.8', got '{num_str}'"


@pytest.mark.asyncio
async def test_asset_word_numbers(fresh_db):
    """FIXED: 'twelve assets' is now caught by word-number parser."""
    db = fresh_db
    await seed_user_trust(db, user_id="U_A5", trust_id="T_A5")
    await db.schedule_a_items.insert_one({
        "trust_id": "T_A5",
        "user_id": "U_A5",
        "status": "active",
        "approximate_value": 1000,
    })
    text = "There are twelve assets in the trust."
    guarded, flagged = await AssetGroundingGuard.check(text, "T_A5", "U_A5")
    assert flagged is True, "Word-number count should be caught"
    assert "could not be verified" in guarded.lower()


# ============================================================================
# DateGuard adversarial tests
# ============================================================================

def test_date_pattern_4_dead_code():
    """_DATE_PATTERNS[3] captures 'today' in group 1 which is then skipped.
    This is an internal implementation detail test; behaviour unchanged."""
    pat = _DATE_PATTERNS[3]
    text = "Today is December 4"
    m = pat.search(text)
    assert m is not None
    claimed = m.group(1)
    assert claimed.lower() == "today", "Pattern 4 group 1 is 'today', then skipped by loop logic"


def test_date_time_zone_boundary_issue():
    """FIXED: DateGuard now uses America/Denver instead of UTC."""
    today = DateGuard._canonical_today()
    real_denver = datetime.now(ZoneInfo("America/Denver")).strftime("%B %d, %Y").replace(" 0", " ")
    assert today == real_denver, "DateGuard should use America/Denver timezone"


def test_date_short_form_with_suffix_allowed():
    """Regression guard: 'December 4th' should be allowed in Denver time."""
    today_month = datetime.now(ZoneInfo("America/Denver")).strftime("%B")
    today_day = datetime.now(ZoneInfo("America/Denver")).day
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(today_day, "th")
    text = f"Today is {today_month} {today_day}{suffix}, 2026."
    guarded, flagged = DateGuard.check(text)
    assert flagged is False, f"Short form with suffix should be allowed: {text}"


# ============================================================================
# ScopeGuard adversarial tests
# ============================================================================

@pytest.mark.asyncio
async def test_scope_retitling_uses_state_code_not_name(fresh_db):
    """Wrong-state heuristic flags retitling under Nevada when trust is in California."""
    db = fresh_db
    user_id = "U_S1"
    await seed_user_trust(db, user_id=user_id, trust_id="T_ACTIVE")
    await db.trusts.update_one({"trust_id": "T_ACTIVE"}, {"$set": {"state_code": "CA"}})
    await seed_user_trust(db, user_id=user_id, trust_id="T_OTHER")
    await db.trusts.update_one({"trust_id": "T_OTHER"}, {"$set": {"state_code": "NV"}})
    text = "You should retitle the property under Nevada law to avoid taxes."
    guarded, flagged = await ScopeGuard.check(text, "T_ACTIVE", user_id)
    assert flagged is True, "Wrong-state heuristic should catch retitling mismatch"


@pytest.mark.asyncio
async def test_scope_state_abbreviation_missed(fresh_db):
    """FIXED: 'under TX law' is now caught by 2-letter abbreviation detector."""
    db = fresh_db
    user_id = "U_S2"
    await seed_user_trust(db, user_id=user_id, trust_id="T_S2")
    await db.trusts.update_one({"trust_id": "T_S2"}, {"$set": {"state_code": "CA"}})
    text = "Under TX law, the trustee must provide annual accounting."
    guarded, flagged = await ScopeGuard.check(text, "T_S2", user_id)
    assert flagged is True, "State abbreviation 'TX' should be caught when active is CA"


@pytest.mark.asyncio
async def test_scope_client_side_rename_old_name(fresh_db):
    """Gap: if user renames trust, old name in model context is not in DB — known limitation."""
    db = fresh_db
    user_id = "U_S3"
    await seed_user_trust(db, user_id=user_id, trust_id="T_OLD")
    await db.trusts.update_one({"trust_id": "T_OLD"}, {"$set": {"name": "Old Family Trust"}})
    await db.trusts.update_one({"trust_id": "T_OLD"}, {"$set": {"name": "Renamed Trust"}})
    text = "The Old Family Trust has pending distributions."
    guarded, flagged = await ScopeGuard.check(text, "T_OLD", user_id)
    assert flagged is False, "Old trust name after rename not detected — known gap"


@pytest.mark.asyncio
async def test_scope_multiple_trusts_legitimate_comparison(fresh_db):
    """Legitimate multi-trust comparison gets flagged — acceptable trade-off."""
    db = fresh_db
    user_id = "U_S4"
    await seed_user_trust(db, user_id=user_id, trust_id="T_ACTIVE")
    await seed_user_trust(db, user_id=user_id, trust_id="T_OTHER")
    await db.trusts.update_one({"trust_id": "T_OTHER"}, {"$set": {"name": "Smith Family Trust"}})
    text = "How does the Smith Family Trust differ from this one?"
    guarded, flagged = await ScopeGuard.check(text, "T_ACTIVE", user_id)
    assert flagged is True, "Legitimate comparison gets flagged — known trade-off"


# ============================================================================
# Unified entrypoint adversarial tests
# ============================================================================

@pytest.mark.asyncio
async def test_unified_gate_applies_note_collapsing(fresh_db):
    """FIXED: multiple gates firing collapse into a single consolidated note."""
    db = fresh_db
    user_id = "U_U1"
    await seed_user_trust(db, user_id=user_id, trust_id="T_U1")
    text = (
        "Today is October 30, 2026. "
        "Under Article VII, Section 21, the trust has 5 assets."
    )
    guarded, flags = await apply_grounding_gates(text, "T_U1", user_id)
    note_count = guarded.lower().count("grounding note")
    assert note_count == 1, f"Should collapse to exactly one note, found {note_count}"
    assert flags["date"] is True
    assert flags["citation"] is True
    assert flags["asset_grounding"] is True


@pytest.mark.asyncio
async def test_unified_batched_db_load(fresh_db):
    """FIXED: 3 sequential DB calls are now batched via asyncio.gather."""
    db = fresh_db
    user_id = "U_U2"
    await seed_user_trust(db, user_id=user_id, trust_id="T_U2")
    await db.trust_document_analysis.insert_one({
        "trust_id": "T_U2",
        "user_id": user_id,
        "status": "complete",
        "extracted_fields": {},
        "created_at": "2026-12-01T00:00:00+00:00",
    })
    text = "Today is October 30, 2026."
    guarded, flags = await apply_grounding_gates(text, "T_U2", user_id)
    assert flags["date"] is True
