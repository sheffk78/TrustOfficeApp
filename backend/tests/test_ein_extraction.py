"""
Unit tests for EIN extraction + application — against the REAL
trust_doc_analyzer module (no logic copies; copied-logic tests drift silently
from the implementation they claim to cover).

Covers:
- extract_ein_from_text regex logic (CP575 format, bare 9-digit with context,
  SSN exclusion, out-of-context 9-digit, all-zero rejection)
- apply_or_suggest_ein routing against a fake db:
    trust.ein empty    -> applied + ein_entered + confirmed legal fact
    trust.ein differs  -> suggestion with conflict metadata (no overwrite)
    trust.ein identical-> no-op
    pre-existing confirmed fact -> never overwritten

Run: cd backend && pytest tests/test_ein_extraction.py -v
"""

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

# database.py / dependencies.py read these at import time — set dummies first.
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")
os.environ.setdefault("JWT_SECRET", "test-secret-not-used-in-unit-tests")

import pytest

import trust_doc_analyzer as tda


# ---------------------------------------------------------------------------
# Fake Mongo
# ---------------------------------------------------------------------------

class FakeCollection:
    def __init__(self, data=None):
        self._data = dict(data) if data else {}
        self.updates = []
        self.inserts = []

    async def find_one(self, *args, **kwargs):
        return dict(self._data) if self._data else None

    async def update_one(self, query, update, upsert=False):
        self.updates.append((query, update, upsert))
        if "$set" in update:
            for key, value in update["$set"].items():
                if key == "updated_at":
                    continue
                self._data[key] = value
        return None

    async def insert_one(self, doc):
        self.inserts.append(doc)
        return type("InsertResult", (), {"inserted_id": "fake"})()


class FakeDB:
    def __init__(self, trust_doc=None):
        self.trusts = FakeCollection(trust_doc)
        self.user_onboarding = FakeCollection()
        self.trust_legal_facts = FakeCollection()
        self.audit_logs = FakeCollection()

    def __getattr__(self, name):
        col = FakeCollection()
        setattr(self, name, col)
        return col


@pytest.fixture
def fake_db(monkeypatch):
    """Patch the module-global db + audit logger tda actually calls."""
    db = FakeDB()
    audit_calls = []

    async def _fake_audit(user_id, action, entity_type, entity_id, details=None):
        audit_calls.append({"user_id": user_id, "action": action,
                            "entity_id": entity_id, "details": details or {}})

    monkeypatch.setattr(tda, "db", db, raising=True)
    monkeypatch.setattr(tda, "log_audit_event", _fake_audit, raising=True)
    # _upsert_suggestion is imported from routers.legal_facts, which binds its
    # OWN db — patch that binding too or suggestion writes leak to local Mongo.
    import routers.legal_facts as lf
    monkeypatch.setattr(lf, "db", db, raising=True)
    db.audit_calls = audit_calls
    return db


# ---------------------------------------------------------------------------
# extract_ein_from_text (real implementation)
# ---------------------------------------------------------------------------

class TestExtractEinFromText:
    def test_cp575_standard_format(self):
        assert tda.extract_ein_from_text(
            "Employer Identification Number: 48-1234567\nForm CP575"
        ) == "48-1234567"

    def test_bare_nine_digit_with_employer_label(self):
        assert tda.extract_ein_from_text(
            "Your Employer Identification Number is 841234567. Keep this letter."
        ) == "84-1234567"

    def test_bare_nine_digit_with_ein_acronym(self):
        assert tda.extract_ein_from_text(
            "EIN: 841234567 — assigned to your trust"
        ) == "84-1234567"

    def test_bare_nine_digit_without_context_excluded(self):
        assert tda.extract_ein_from_text(
            "Confirmation number 841234567 for your request"
        ) is None

    def test_ssn_excluded(self):
        assert tda.extract_ein_from_text(
            "SSN 123-45-6789 is not an EIN"
        ) is None

    def test_ssn_near_label_does_not_shadow_real_ein(self):
        text = "Taxpayer SSN: 123-45-6789\nEmployer Identification Number: 48-1234567"
        assert tda.extract_ein_from_text(text) == "48-1234567"

    def test_no_ein(self):
        assert tda.extract_ein_from_text(
            "This letter confirms your tax-exempt status."
        ) is None

    def test_empty_and_none_input(self):
        assert tda.extract_ein_from_text("") is None
        assert tda.extract_ein_from_text(None) is None  # defensive: falsy input

    def test_hyphenated_wins_over_bare(self):
        assert tda.extract_ein_from_text(
            "EIN 48-1234567 (also formatted 841234567)"
        ) == "48-1234567"

    def test_context_window_is_bounded(self):
        # 9 digits present but 'EIN' label is >100 chars away -> excluded
        filler = "word " * 30  # ~150 chars
        assert tda.extract_ein_from_text(f"{filler}841234567{filler}EIN") is None

    def test_all_zero_rejected(self):
        assert tda.extract_ein_from_text("EIN 00-0000000") is None

    def test_normalizes_bare_to_hyphenated(self):
        result = tda.extract_ein_from_text("Employer identification number 841234567")
        assert result == "84-1234567"
        assert "-" in result


# ---------------------------------------------------------------------------
# apply_or_suggest_ein (real implementation, fake db)
# ---------------------------------------------------------------------------

class TestApplyOrSuggestEin:
    @pytest.mark.asyncio
    async def test_empty_trust_applies_ein(self, fake_db):
        fake_db.trusts._data = {"trust_id": "t1", "user_id": "u1", "ein": None}
        result = await tda.apply_or_suggest_ein(
            "t1", "u1", "48-1234567",
            source_type="REGEX_EIN_LETTER", confidence=0.99,
            source_doc_category="ein_letter",
        )
        assert result["action"] == "applied"
        assert fake_db.trusts._data["ein"] == "48-1234567"
        # onboarding ein_entered flipped so the checklist item auto-completes
        onboard_updates = [u for _, u, _ in fake_db.user_onboarding.updates]
        assert any(u["$set"].get("ein_entered") is True for u in onboard_updates)
        # confirmed legal fact written
        assert len(fake_db.trust_legal_facts.inserts) == 1
        fact = fake_db.trust_legal_facts.inserts[0]
        assert fact["status"] == "confirmed"
        assert fact["confirmed_value"] == "48-1234567"
        assert fact["source_metadata"].get("doc_category") == "ein_letter"
        # audit trail
        assert any(a["action"] == "ein_auto_applied_from_document" for a in fake_db.audit_calls)

    @pytest.mark.asyncio
    async def test_conflicting_ein_creates_suggestion_not_overwrite(self, fake_db):
        fake_db.trusts._data = {"trust_id": "t1", "user_id": "u1", "ein": "12-3456789"}
        result = await tda.apply_or_suggest_ein(
            "t1", "u1", "48-1234567",
            source_type="REGEX_EIN_LETTER", confidence=0.99,
            source_doc_category="ein_letter",
        )
        assert result["action"] == "suggested"
        # trust record untouched
        assert fake_db.trusts._data["ein"] == "12-3456789"
        assert len(fake_db.trusts.updates) == 0
        # suggestion carries conflict metadata for the Settings banner
        assert len(fake_db.trust_legal_facts.inserts) == 1
        fact = fake_db.trust_legal_facts.inserts[0]
        assert fact["status"] == "suggested"
        assert fact["source_metadata"]["conflict"] is True
        assert fact["source_metadata"]["existing_value"] == "12-3456789"
        assert any(a["action"] == "ein_detected_conflict" for a in fake_db.audit_calls)

    @pytest.mark.asyncio
    async def test_identical_ein_no_op(self, fake_db):
        fake_db.trusts._data = {"trust_id": "t1", "user_id": "u1", "ein": "48-1234567"}
        result = await tda.apply_or_suggest_ein(
            "t1", "u1", "48-1234567",
            source_type="AI_EXTRACTION", confidence=0.9,
        )
        assert result["action"] == "none"
        assert len(fake_db.trusts.updates) == 0
        assert len(fake_db.trust_legal_facts.inserts) == 0
        assert any(a["action"] == "ein_detected_from_document" for a in fake_db.audit_calls)

    @pytest.mark.asyncio
    async def test_equiv_conflicting_ein_norms_equal(self, fake_db):
        # entered "481234567" vs extract "48-1234567" — same EIN, no conflict
        fake_db.trusts._data = {"trust_id": "t1", "user_id": "u1", "ein": "481234567"}
        result = await tda.apply_or_suggest_ein(
            "t1", "u1", "48-1234567",
            source_type="REGEX_EIN_LETTER", confidence=0.99,
        )
        assert result["action"] == "none"
        assert result["reason"] == "identical"

    @pytest.mark.asyncio
    async def test_confirmed_fact_never_overwritten(self, fake_db):
        fake_db.trusts._data = {"trust_id": "t1", "user_id": "u1", "ein": "12-3456789"}
        fake_db.trust_legal_facts._data = {
            "fact_id": "lfact_existing", "trust_id": "t1", "field_key": "ein",
            "status": "confirmed", "suggested_value": "98-7654321",
            "confirmed_value": "98-7654321",
        }
        result = await tda.apply_or_suggest_ein(
            "t1", "u1", "48-1234567",
            source_type="REGEX_EIN_LETTER", confidence=0.99,
        )
        assert result["action"] == "none"
        assert result["reason"] == "existing_confirmed"
        assert len(fake_db.trust_legal_facts.inserts) == 0

    @pytest.mark.asyncio
    async def test_conflicting_ein_refreshes_existing_suggestion(self, fake_db):
        # A prior suggestion exists (suggested) -> _upsert_suggestion UPDATES
        # that row instead of inserting a second one.
        fake_db.trusts._data = {"trust_id": "t1", "user_id": "u1", "ein": "12-3456789"}
        fake_db.trust_legal_facts._data = {
            "fact_id": "lfact_existing", "trust_id": "t1", "field_key": "ein",
            "status": "suggested", "suggested_value": "98-7654321",
            "source_type": "OLD_SOURCE", "confidence": 0.80,
            "source_metadata": {},
        }
        result = await tda.apply_or_suggest_ein(
            "t1", "u1", "48-1234567",
            source_type="REGEX_EIN_LETTER", confidence=0.99,
        )
        assert result["action"] == "suggested"
        assert len(fake_db.trust_legal_facts.updates) == 1
        assert len(fake_db.trust_legal_facts.inserts) == 0
        _, update, _ = fake_db.trust_legal_facts.updates[0]
        assert update["$set"]["suggested_value"] == "48-1234567"
        assert update["$set"]["source_metadata"]["conflict"] is True

    @pytest.mark.asyncio
    async def test_none_ein_short_circuits(self, fake_db):
        result = await tda.apply_or_suggest_ein(
            "t1", "u1", None, source_type="AI_EXTRACTION", confidence=0.9,
        )
        assert result["action"] == "none"
        assert len(fake_db.trusts.updates) == 0

    @pytest.mark.asyncio
    async def test_missing_trust_safe_no_op(self, fake_db):
        # FakeCollection returns None when empty -> trust not found path
        result = await tda.apply_or_suggest_ein(
            "missing", "u1", "48-1234567",
            source_type="REGEX_EIN_LETTER", confidence=0.99,
        )
        assert result["action"] == "none"
        assert result["reason"] == "trust_not_found"
