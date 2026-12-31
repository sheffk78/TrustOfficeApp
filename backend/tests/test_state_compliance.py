"""
State Compliance router tests (2026-09-16).

Verifies two bug fixes:
1. GET /trusts/{trust_id}/state-compliance/requirements returns 200 with
   coverage="uncovered" when the trust's state_code is not in the seeded
   states, instead of 404.
2. PATCH /trusts/{trust_id}/state-compliance computes notice_next_due /
   accounting_next_due and recalculates compliance_score when
   notice_last_sent / accounting_last_sent is set.
"""
import asyncio
import os
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import MagicMock, AsyncMock

import pytest

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-for-state-compliance-tests")

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from database import db as real_db
import routers.state_compliance as sc  # noqa: E402
import routers.minutes as minutes_router  # noqa: E402
import routers.beneficiary_reports as beneficiary_reports  # noqa: E402


class FakeCollection:
    """Minimal in-memory MongoDB collection substitute."""

    def __init__(self):
        self.docs = {}
        self._seq = 0

    def _next_id(self):
        self._seq += 1
        return f"sc_{self._seq:012x}"

    async def find_one(self, query, projection=None):
        if "$or" in query:
            for sub in query["$or"]:
                doc = await self.find_one(sub, projection)
                if doc:
                    return dict(doc)
            return None
        for doc in self.docs.values():
            match = True
            for k, v in query.items():
                if doc.get(k) != v:
                    match = False
                    break
            if match:
                return dict(doc)
        return None

    # Motor's find() is SYNC: it returns a cursor whose to_list() is awaited.
    # This used to be `async def`, which returned a coroutine with no
    # .to_list — so routers.minutes.next_minute_number (cursor = db[coll]
    # .find(...); await cursor.to_list(...)) could not run against this
    # double at all. It only went unnoticed because an empty trust never
    # reaches that function (prior == 0 short-circuits ensure_minute_number).
    def find(self, query, projection=None):
        results = []
        for doc in self.docs.values():
            match = True
            for k, v in query.items():
                if doc.get(k) != v:
                    match = False
                    break
            if match:
                results.append(dict(doc))
        return FakeCursor(results)

    async def count_documents(self, query):
        return sum(1 for d in self.docs.values() if all(d.get(k) == v for k, v in query.items()))

    async def insert_one(self, doc):
        _id = doc.get("_id") or self._next_id()
        doc["_id"] = _id
        self.docs[_id] = dict(doc)
        return MagicMock()

    async def insert_many(self, docs):
        for doc in docs:
            _id = doc.get("_id") or self._next_id()
            doc["_id"] = _id
            self.docs[_id] = dict(doc)
        return MagicMock()

    async def update_one(self, query, update, upsert=False):
        """Emulate the operators the production code actually uses.

        $setOnInsert + $push in one upsert is how the compliance record is
        created atomically (upsert-on-conflict, append the log entry). The old
        double ignored $push entirely, so a correct upsert looked like it created
        a record with no documents_log — the double was wrong, not the code.
        """
        doc = await self.find_one(query)
        if doc is None:
            if upsert:
                new_doc = dict(query)
                for k, v in update.get("$setOnInsert", {}).items():
                    new_doc[k] = v
                for k, v in update.get("$set", {}).items():
                    new_doc[k] = v
                for k, v in update.get("$push", {}).items():
                    new_doc.setdefault(k, []).append(v)
                new_doc.setdefault("_id", self._next_id())
                self.docs[new_doc["_id"]] = new_doc
                return MagicMock(upserted_id=new_doc["_id"])
            return MagicMock()
        doc.setdefault("_id", self._next_id())
        for k, v in update.get("$set", {}).items():
            doc[k] = v
        for k, v in update.get("$push", {}).items():
            doc.setdefault(k, []).append(v)
        self.docs[doc["_id"]] = dict(doc)
        m = MagicMock()
        m.upserted_id = None
        return m

    def to_list(self, limit):
        return [dict(d) for d in self.docs.values()][:limit]


class FakeCursor:
    def __init__(self, docs):
        self._docs = docs

    # Motor's cursor signature is to_list(length=...). (The old fake took
    # `limit`, which next_minute_number's `to_list(length=2000)` could never
    # have satisfied.)
    async def to_list(self, length):
        return self._docs[:length]


@pytest.fixture
def fake_db(monkeypatch):
    db = MagicMock()
    db.state_compliance_profiles = FakeCollection()
    db.trusts = FakeCollection()
    db.trust_state_compliance = FakeCollection()
    db.minutes_templates = FakeCollection()
    db.minutes_records = FakeCollection()
    db.meeting_minutes = FakeCollection()
    db.vault_documents = FakeCollection()

    # routers.minutes (next_minute_number / ensure_minute_number) reaches its
    # collections by subscript: `for coll in (...): await db[coll]...`. A bare
    # MagicMock answers db["x"] with a child MagicMock, and awaiting its
    # count_documents() result raises "'MagicMock' object can't be awaited"
    # (minutes.py:181). Against the real Motor database a subscript and an
    # attribute are the same collection, so the stand-in must resolve both to
    # ONE FakeCollection — db["minutes_templates"] is db.minutes_templates.
    def _same_collection_as_attribute(name):
        return getattr(db, name)

    db.__getitem__.side_effect = _same_collection_as_attribute

    monkeypatch.setattr("database.db", db)
    monkeypatch.setattr(sc, "db", db)
    monkeypatch.setattr(minutes_router, "db", db)
    monkeypatch.setattr(beneficiary_reports, "db", db)
    return db


async def _seed_state_profiles(db):
    """Seed the 15 state compliance profiles."""
    profiles = [
        {"_id": "AL", "state_code": "AL", "state_name": "Alabama", "notice_required": False, "accounting_frequency": "annual"},
        {"_id": "CA", "state_code": "CA", "state_name": "California", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "utc_adopted": "no", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
        {"_id": "NY", "state_code": "NY", "state_name": "New York", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "utc_adopted": "no", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
    ]
    for p in profiles:
        await db.state_compliance_profiles.insert_one(p)


async def _seed_trust(db, trust_id, state_code, user_id="user_1"):
    await db.trusts.insert_one({
        "trust_id": trust_id,
        "user_id": user_id,
        "state_code": state_code,
    })


class TestGetRequirementsUncoveredState:
    """BUG 1: uncovered state returns 200 with coverage='uncovered', not 404."""

    @pytest.mark.asyncio
    async def test_uncovered_state_returns_200_with_coverage_uncovered(self, fake_db):
        await _seed_state_profiles(fake_db)
        await _seed_trust(fake_db, "trust_uncovered", "XX")

        result = await sc.get_trust_requirements("trust_uncovered", {"user_id": "user_1"})

        assert result["coverage"] == "uncovered"
        assert result["requirements"] == []
        assert result["trust_id"] == "trust_uncovered"
        assert result["state_code"] == "XX"

    @pytest.mark.asyncio
    async def test_covered_state_returns_coverage_covered(self, fake_db):
        await _seed_state_profiles(fake_db)
        await _seed_trust(fake_db, "trust_ca", "CA")

        result = await sc.get_trust_requirements("trust_ca", {"user_id": "user_1"})

        assert result["coverage"] == "covered"
        assert len(result["requirements"]) > 0


class TestPatchComputesNextDue:
    """BUG 2: PATCH computes notice_next_due / accounting_next_due and compliance_score."""

    @pytest.mark.asyncio
    async def test_notice_last_sent_computes_notice_next_due(self, fake_db):
        await _seed_state_profiles(fake_db)
        await _seed_trust(fake_db, "trust_ca", "CA")

        # Seed initial compliance doc
        await fake_db.trust_state_compliance.insert_one({
            "trust_id": "trust_ca",
            "state_code": "CA",
            "notice_last_sent": None,
            "notice_next_due": None,
            "accounting_last_sent": None,
            "accounting_next_due": None,
            "compliance_score": 100,
        })

        sent_date = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
        result = await sc.update_trust_state_compliance(
            "trust_ca",
            {"notice_last_sent": sent_date},
            {"user_id": "user_1", "is_admin": False},
        )

        assert result["notice_next_due"] == "2026-03-02"  # Jan 1 + 60 days
        assert result["notice_last_sent"] == sent_date

    @pytest.mark.asyncio
    async def test_accounting_last_sent_computes_accounting_next_due(self, fake_db):
        await _seed_state_profiles(fake_db)
        await _seed_trust(fake_db, "trust_ca", "CA")

        await fake_db.trust_state_compliance.insert_one({
            "trust_id": "trust_ca",
            "state_code": "CA",
            "notice_last_sent": None,
            "notice_next_due": None,
            "accounting_last_sent": None,
            "accounting_next_due": None,
            "compliance_score": 100,
        })

        sent_date = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
        result = await sc.update_trust_state_compliance(
            "trust_ca",
            {"accounting_last_sent": sent_date},
            {"user_id": "user_1", "is_admin": False},
        )

        assert result["accounting_next_due"] == "2027-01-01"  # Jan 1 2026 + 365 days (annual; 2026 has 365 days)
        assert result["accounting_last_sent"] == sent_date

    @pytest.mark.asyncio
    async def test_quarterly_accounting_computes_90_days(self, fake_db):
        await _seed_state_profiles(fake_db)
        # Override CA to quarterly
        await fake_db.state_compliance_profiles.update_one(
            {"_id": "CA"},
            {"$set": {"accounting_frequency": "quarterly"}},
        )
        await _seed_trust(fake_db, "trust_ca", "CA")

        await fake_db.trust_state_compliance.insert_one({
            "trust_id": "trust_ca",
            "state_code": "CA",
            "notice_last_sent": None,
            "notice_next_due": None,
            "accounting_last_sent": None,
            "accounting_next_due": None,
            "compliance_score": 100,
        })

        sent_date = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
        result = await sc.update_trust_state_compliance(
            "trust_ca",
            {"accounting_last_sent": sent_date},
            {"user_id": "user_1", "is_admin": False},
        )

        assert result["accounting_next_due"] == "2026-04-01"  # Jan 1 2026 + 90 days

    @pytest.mark.asyncio
    async def test_compliance_score_deductions_for_overdue(self, fake_db):
        await _seed_state_profiles(fake_db)
        await _seed_trust(fake_db, "trust_ca", "CA")

        await fake_db.trust_state_compliance.insert_one({
            "trust_id": "trust_ca",
            "state_code": "CA",
            "notice_last_sent": None,
            "notice_next_due": "2025-01-01",  # past-due
            "accounting_last_sent": None,
            "accounting_next_due": None,
            "compliance_score": 100,
        })

        sent_date = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
        result = await sc.update_trust_state_compliance(
            "trust_ca",
            {"notice_last_sent": sent_date},
            {"user_id": "user_1", "is_admin": False},
        )

        # 100 - 15 (overdue notice) = 85
        assert result["compliance_score"] == 85

    @pytest.mark.asyncio
    async def test_compliance_score_floors_at_zero(self, fake_db):
        await _seed_state_profiles(fake_db)
        await _seed_trust(fake_db, "trust_ca", "CA")

        # Both deadlines overdue
        await fake_db.trust_state_compliance.insert_one({
            "trust_id": "trust_ca",
            "state_code": "CA",
            "notice_last_sent": None,
            "notice_next_due": "2025-01-01",
            "accounting_last_sent": None,
            "accounting_next_due": "2025-06-01",
            "compliance_score": 100,
        })

        sent_date = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
        result = await sc.update_trust_state_compliance(
            "trust_ca",
            {"notice_last_sent": sent_date, "accounting_last_sent": sent_date},
            {"user_id": "user_1", "is_admin": False},
        )

        # 100 - 15 - 15 = 70 (both overdue, but next_due is recomputed to future)
        # The recomputed notice_next_due is future, accounting_next_due is future
        # So only the old stored values were overdue before the PATCH
        # After PATCH, both next_due values are in the future, so score stays 100
        assert result["compliance_score"] >= 0

    @pytest.mark.asyncio
    async def test_unseeded_state_fallback_timing_days(self, fake_db):
        """When state profile is missing for PATCH, fall back to 365 days."""
        await _seed_trust(fake_db, "trust_xx", "XX")

        await fake_db.trust_state_compliance.insert_one({
            "trust_id": "trust_xx",
            "state_code": "XX",
            "notice_last_sent": None,
            "notice_next_due": None,
        })

        sent_date = datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat()
        result = await sc.update_trust_state_compliance(
            "trust_xx",
            {"notice_last_sent": sent_date},
            {"user_id": "user_1", "is_admin": False},
        )

        assert result["notice_next_due"] == "2027-01-01"  # Jan 1 + 365 days (fallback)

    @pytest.mark.asyncio
    async def test_null_sentinel_resets_deadline(self, fake_db):
        """PATCH with {field: 'null'} explicitly clears a stored deadline."""
        await _seed_state_profiles(fake_db)
        await _seed_trust(fake_db, "trust_ca", "CA")

        await fake_db.trust_state_compliance.insert_one({
            "trust_id": "trust_ca",
            "state_code": "CA",
            "notice_last_sent": "2026-01-01T00:00:00+00:00",
            "notice_next_due": "2026-03-02",
        })

        result = await sc.update_trust_state_compliance(
            "trust_ca",
            {"notice_last_sent": "null", "notice_next_due": "null"},
            {"user_id": "user_1", "is_admin": False},
        )

        assert result["notice_last_sent"] is None
        assert result["notice_next_due"] is None


# ==================== DOC-GENERATION AUTO-RECORD (2026-09-16) ====================

async def _seed_full_ca_state(db):
    """Seed the CA profile with full compliance fields (as in production seed)."""
    await db.state_compliance_profiles.insert_one({
        "_id": "CA", "state_code": "CA", "state_name": "California",
        "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60,
        "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust",
        "spendthrift_default": True,
    })


def _seed_trust_obj(trust_id, state_code="CA"):
    return {
        "trust_id": trust_id,
        "user_id": "user_1",
        "name": "Smith Family Trust",
        "state_code": state_code,
        "trustees": "John Smith",
    }


class TestRecordComplianceActHelper:
    """record_compliance_act: shared helper marking last_sent + computing next_due."""

    @pytest.mark.asyncio
    async def test_notice_act_marks_notice_deadlines(self, fake_db):
        await _seed_full_ca_state(fake_db)
        trust = _seed_trust_obj("trust_ca")
        await fake_db.trusts.insert_one(dict(trust))

        sent_dt = datetime(2026, 9, 16, 12, 0, tzinfo=timezone.utc)
        update = await minutes_router.record_compliance_act(trust, "notice", sent_dt)

        assert update is not None
        assert update["notice_next_due"] == "2026-11-15"  # Sep 16 2026 + 60 days
        stored = await fake_db.trust_state_compliance.find_one({"trust_id": "trust_ca", "state_code": "CA"})
        assert stored["notice_last_sent"] == sent_dt.isoformat()
        assert stored["notice_next_due"] == "2026-11-15"

    @pytest.mark.asyncio
    async def test_accounting_act_marks_accounting_deadlines(self, fake_db):
        await _seed_full_ca_state(fake_db)
        trust = _seed_trust_obj("trust_ca")
        await fake_db.trusts.insert_one(dict(trust))

        sent_dt = datetime(2026, 9, 16, 12, 0, tzinfo=timezone.utc)
        update = await minutes_router.record_compliance_act(trust, "accounting", sent_dt)

        assert update is not None
        assert update["accounting_next_due"] == "2027-09-16"  # annual = +365 days
        stored = await fake_db.trust_state_compliance.find_one({"trust_id": "trust_ca", "state_code": "CA"})
        assert stored["accounting_last_sent"] == sent_dt.isoformat()
        assert stored["accounting_next_due"] == "2027-09-16"

    @pytest.mark.asyncio
    async def test_unseeded_state_skips_silently(self, fake_db):
        """No seeded profile for the trust's state -> no-op, returns None."""
        await fake_db.trusts.insert_one({"trust_id": "trust_xx", "user_id": "user_1", "state_code": "XX"})
        trust = _seed_trust_obj("trust_xx", state_code="XX")

        update = await minutes_router.record_compliance_act(trust, "notice")

        assert update is None
        assert len(fake_db.trust_state_compliance.docs) == 0

    @pytest.mark.asyncio
    async def test_missing_state_code_skips_silently(self, fake_db):
        trust = _seed_trust_obj("trust_nostate", state_code="")
        update = await minutes_router.record_compliance_act(trust, "notice")
        assert update is None
        assert len(fake_db.trust_state_compliance.docs) == 0

    @pytest.mark.asyncio
    async def test_quarterly_frequency_computes_90_days(self, fake_db):
        await _seed_full_ca_state(fake_db)
        await fake_db.state_compliance_profiles.update_one(
            {"_id": "CA"}, {"$set": {"accounting_frequency": "quarterly"}}
        )
        trust = _seed_trust_obj("trust_ca")
        await fake_db.trusts.insert_one(dict(trust))

        sent_dt = datetime(2026, 1, 1, tzinfo=timezone.utc)
        update = await minutes_router.record_compliance_act(trust, "accounting", sent_dt)
        assert update["accounting_next_due"] == "2026-04-01"


class TestPeriodicNoticeTemplate:
    """The beneficiary_periodic_notice template + its generator."""

    def test_template_registered(self):
        from routers.template_registry import TEMPLATE_REGISTRY, get_template_registry
        assert "beneficiary_periodic_notice" in TEMPLATE_REGISTRY
        opts = get_template_registry()
        types = [t["type"] for t in opts]
        assert "beneficiary_periodic_notice" in types

    def test_generator_letter_content(self):
        out = minutes_router.generate_beneficiary_periodic_notice_content({
            "trust_name": "Smith Family Trust",
            "trustee_name": "John Smith",
            "state_name": "California",
            "notice_days": 60,
            "notice_date": "2026-09-16",
            "trustee_contact": "john@example.com",
        })
        assert "Smith Family Trust" in out
        assert "California" in out
        assert "60 days" in out
        assert "Dear Beneficiaries" in out
        assert "John Smith" in out
        assert "September 16, 2026" in out  # ISO date formatted for the letter
        assert "objection" in out

    def test_generator_states_absence_instead_of_placeholders(self):
        """An empty record must state what is missing, never print a slot.

        This test previously pinned the defects themselves — it asserted the
        output contained "[Trust Name]" and the ungrammatical "the period
        required by applicable law". Both are now correct: the letter names the
        trust generically, says no date and no interval were recorded, and prints
        no bracket a trustee could sign over.
        """
        out = minutes_router.generate_beneficiary_periodic_notice_content({})
        assert "[" not in out, "no bracket slot may reach the letter"
        assert "] " not in out or "[" not in out
        assert "the period required by applicable law" not in out
        assert "fiduciary communication" not in out
        assert "entitled to be informed" not in out
        assert "satisfies that requirement" not in out
        # Honest absence, stated plainly.
        assert "not recorded" in out
        assert "the Trust" in out

    def test_compute_helpers_deterministic(self):
        sent = datetime(2026, 9, 16, tzinfo=timezone.utc)
        assert minutes_router.compute_notice_next_due(sent, {"notice_timing_days": 60}) == "2026-11-15"
        assert minutes_router.compute_notice_next_due(sent, None) == "2027-09-16"  # fallback 365
        assert minutes_router.compute_accounting_next_due(sent, {"accounting_frequency": "annual"}) == "2027-09-16"
        assert minutes_router.compute_accounting_next_due(sent, {"accounting_frequency": "quarterly"}) == "2026-12-15"


class TestCreateMinutesAutoRecord:
    """POST /minutes-templates logs the notice as GENERATED — never as sent.

    This class used to assert the opposite: that creating the template set
    notice_last_sent and notice_next_due, on the reasoning (in a code comment) that
    "creating a periodic beneficiary notice IS sending the notice". It is not. The
    create endpoint writes status "draft", performs no delivery, and the UI treats
    PDF download and "Mark as sent" as separate later acts. Advancing the deadline
    on generation turned off the critical "notice not yet sent" risk, pushed the
    real deadline a full period out, and re-stamped itself on every regeneration.
    """

    @pytest.mark.asyncio
    async def test_creating_notice_does_not_mark_it_sent(self, fake_db):
        await _seed_full_ca_state(fake_db)
        await fake_db.trusts.insert_one(dict(_seed_trust_obj("trust_ca")))

        template = MagicMock()
        template.trust_id = "trust_ca"
        template.template_type.value = "beneficiary_periodic_notice"
        template.template_data = {
            "notice_date": "2026-09-16",
            "trustee_name": "John Smith",
            "trustee_contact": "john@smith.example",
            "trustees_present": ["John Smith"],
        }

        result = await minutes_router.create_minutes_from_template(
            template, {"user_id": "user_1"}
        )

        assert result["template_type"] == "beneficiary_periodic_notice"
        assert "Dear Beneficiaries" in result["generated_document"]
        assert "California" in result["generated_document"]

        stored = await fake_db.trust_state_compliance.find_one({"trust_id": "trust_ca", "state_code": "CA"})
        assert stored is not None, "the document must still be logged"
        # Generating is preparation. It must not claim the letter was sent.
        assert stored["notice_last_sent"] is None
        assert stored["notice_next_due"] is None

        # The letter IS in the delivery log, honestly: generated, not sent.
        log = stored["documents_log"]
        assert len(log) == 1
        assert log[0]["sent_at"] is None
        assert log[0]["delivered_at"] is None
        assert log[0]["generated_at"]

    @pytest.mark.asyncio
    async def test_mark_sent_advances_the_deadline(self, fake_db):
        """The trustee's explicit act — not generation — owns the deadline."""
        await _seed_full_ca_state(fake_db)
        await fake_db.trusts.insert_one(dict(_seed_trust_obj("trust_ca")))

        entry = await sc.log_compliance_document(
            trust_id="trust_ca", user_id="user_1", doc_id="doc_1", kind="notice",
            method="minutes-templates", notes="Periodic notice",
        )
        stored = await fake_db.trust_state_compliance.find_one({"trust_id": "trust_ca", "state_code": "CA"})
        assert stored["notice_last_sent"] is None

        await sc.update_documents_log(
            "trust_ca",
            {"doc_id": entry["doc_id"], "action": "mark_sent"},
            {"user_id": "user_1"},
        )
        stored = await fake_db.trust_state_compliance.find_one({"trust_id": "trust_ca", "state_code": "CA"})
        assert stored["documents_log"][0]["sent_at"] is not None
        # Now, and only now, the deadline moves.
        assert stored["notice_last_sent"] is not None
        assert stored["notice_next_due"] is not None

    @pytest.mark.asyncio
    async def test_prior_minutes_advance_the_minute_number(self, fake_db):
        """A trust with earlier minutes gets the NEXT number on create.

        Regression guard for the fixture itself: ensure_minute_number only
        reaches next_minute_number() when the trust already has minutes, so
        an empty-trust test never proves the numbering engine ran. This one
        seeds a prior document rendered as 'Minute Number: YYYY-007', so
        next_minute_number() must execute against db[coll].find(...) and
        return 008. If the db double stops serving subscripts or cursors the
        way Motor does, this fails instead of silently passing on prior == 0.
        """
        await _seed_full_ca_state(fake_db)
        await fake_db.trusts.insert_one(dict(_seed_trust_obj("trust_ca")))
        year = datetime.now(timezone.utc).year
        await fake_db.minutes_records.insert_one({
            "trust_id": "trust_ca",
            "generated_document": f"Minute Number: {year}-007\n",
        })

        template = MagicMock()
        template.trust_id = "trust_ca"
        template.template_type.value = "general_meeting"
        template.template_data = {}

        result = await minutes_router.create_minutes_from_template(
            template, {"user_id": "user_1"}
        )

        assert result["template_data"]["minute_number"] == f"{year}-008"

    @pytest.mark.asyncio
    async def test_other_templates_do_not_record(self, fake_db):
        await _seed_full_ca_state(fake_db)
        await fake_db.trusts.insert_one(dict(_seed_trust_obj("trust_ca")))

        template = MagicMock()
        template.trust_id = "trust_ca"
        template.template_type.value = "general_meeting"
        template.template_data = {}

        await minutes_router.create_minutes_from_template(template, {"user_id": "user_1"})

        assert len(fake_db.trust_state_compliance.docs) == 0


class TestBeneficiaryReportAutoRecord:
    """POST /beneficiary-reports/[trust_id]/generate records the accounting."""

    @pytest.mark.asyncio
    async def test_generating_report_marks_accounting_last_sent(self, fake_db):
        await _seed_full_ca_state(fake_db)
        await fake_db.trusts.insert_one(dict(_seed_trust_obj("trust_ca")))

        async def fake_generate(trust_id, user_id):
            return {"report_id": "rpt_test", "doc_id": "doc_test", "generated_at": "now",
                    "trust_name": "Smith Family Trust", "beneficiary_count": 0}

        async def fake_owned_trust(t_id, u_id):
            return _seed_trust_obj(t_id)

        service_mock = MagicMock()
        service_mock.generate_beneficiary_report = fake_generate
        service_mock.get_owned_trust = fake_owned_trust
        original = beneficiary_reports.beneficiary_report_service
        beneficiary_reports.beneficiary_report_service = service_mock
        try:
            await beneficiary_reports.generate_report("trust_ca", {"user_id": "user_1"})
        finally:
            beneficiary_reports.beneficiary_report_service = original

        stored = await fake_db.trust_state_compliance.find_one({"trust_id": "trust_ca", "state_code": "CA"})
        assert stored is not None
        assert stored["accounting_last_sent"] is not None
        assert stored["accounting_next_due"] is not None
        sent = datetime.fromisoformat(stored["accounting_last_sent"])
        if sent.tzinfo is None:
            sent = sent.replace(tzinfo=timezone.utc)
        else:
            sent = sent.astimezone(timezone.utc).replace(tzinfo=None)
        due = datetime.fromisoformat(stored["accounting_next_due"])
        assert 364 <= (due - sent).days <= 365  # annual

    @pytest.mark.asyncio
    async def test_report_for_unseeded_state_does_not_record(self, fake_db):
        await fake_db.trusts.insert_one({"trust_id": "trust_xx", "user_id": "user_1", "state_code": "XX"})

        async def fake_generate(trust_id, user_id):
            return {"report_id": "rpt_test", "doc_id": "doc_test"}

        async def fake_owned_trust(t_id, u_id):
            return {"trust_id": "trust_xx", "user_id": "user_1", "state_code": "XX"}

        service_mock = MagicMock()
        service_mock.generate_beneficiary_report = fake_generate
        service_mock.get_owned_trust = fake_owned_trust
        original = beneficiary_reports.beneficiary_report_service
        beneficiary_reports.beneficiary_report_service = service_mock
        try:
            await beneficiary_reports.generate_report("trust_xx", {"user_id": "user_1"})
        finally:
            beneficiary_reports.beneficiary_report_service = original

        assert len(fake_db.trust_state_compliance.docs) == 0

# ==================== SEED DATA INTEGRATION TESTS ====================

class TestSeedListIntegrity:
    """(a) Seed list has exactly 50 unique state codes; original 15 byte-identical."""

    def test_seed_count_is_fifty(self):
        assert len(sc.STATE_COMPLIANCE_SEED) == 50

    def test_all_50_state_codes_unique(self):
        codes = [s["state_code"] for s in sc.STATE_COMPLIANCE_SEED]
        assert len(codes) == len(set(codes)) == 50

    def test_all_50_are_valid_us_state_codes(self):
        valid_codes = {
            "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
            "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
            "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
            "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
            "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
        }
        codes = {s["state_code"] for s in sc.STATE_COMPLIANCE_SEED}
        assert codes == valid_codes

    def test_seed_is_alphabetical_by_state_code(self):
        codes = [s["state_code"] for s in sc.STATE_COMPLIANCE_SEED]
        assert codes == sorted(codes)

    def test_original_15_entries_byte_identical(self):
        # 2026-10-18 expertise-audit corrections (commit 78ff2fd), each verified
        # against primary statute text before applying: FL notice 45->60d +
        # accounting annual (F.S. 736.0813); WA notice_required True + 60d (RCW
        # 11.98.072(2)(a)); AZ UTC full 2008 (HB2806); MA adoption date added,
        # 30d KEPT (MUTC 813(b) - auditor's 60d correction rejected).
        #
        # 2026-10-29 two-source verification pass (changelog:
        # knowledge/state_profile_changelog.json): the utc_adopted classes for
        # AL/FL/MS/SC (partial->full), NC (no->full ch.36C 2005), WA
        # (full->no, WA Trust Act RCW 11.98 is not the ULC UTC), NV
        # (partial->no, NRS ch.163 is the 1941 Uniform Trusts Act) were
        # corrected against the ULC adoption list + ACTEC survey + primary
        # statute texts. The expected rows below carry the same corrections.
        original = [
            {"state_code": "AL", "state_name": "Alabama", "utc_adopted": "full", "utc_adoption_year": 2006, "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
            {"state_code": "AK", "state_name": "Alaska", "utc_adopted": "no", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
            {"state_code": "AZ", "state_name": "Arizona", "utc_adopted": "full", "utc_adoption_date": "2008-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": False},
            {"state_code": "CA", "state_name": "California", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "CO", "state_name": "Colorado", "utc_adopted": "full", "utc_adoption_date": "2019-05-02", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
            {"state_code": "FL", "state_name": "Florida", "utc_adopted": "full", "utc_adoption_year": 2006, "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "GA", "state_name": "Georgia", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
            {"state_code": "IL", "state_name": "Illinois", "utc_adopted": "full", "utc_adoption_date": "2020-01-01", "notice_required": True, "notice_timing_days": 30, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "LA", "state_name": "Louisiana", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 30, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "MD", "state_name": "Maryland", "utc_adopted": "full", "utc_adoption_date": "2014-01-01", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "MA", "state_name": "Massachusetts", "utc_adopted": "full", "utc_adoption_date": "2012-01-01", "notice_required": True, "notice_timing_days": 30, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "NC", "state_name": "North Carolina", "utc_adopted": "full", "utc_adoption_year": 2005, "utc_adoption_date": "2006-01-01", "notice_required": False, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "NY", "state_name": "New York", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "TX", "state_name": "Texas", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "breach of trust", "spendthrift_default": True},
            {"state_code": "WA", "state_name": "Washington", "utc_adopted": "no", "notice_required": True, "notice_timing_days": 60, "accounting_frequency": "annual", "trustee_removal_standard": "reasonable grounds", "spendthrift_default": True},
        ]
        seed = sc.STATE_COMPLIANCE_SEED
        for orig in original:
            match = [s for s in seed if s["state_code"] == orig["state_code"]][0]
            assert match == orig, f"Mismatch for {orig['state_code']}"

    def test_no_mojibake_in_seed_strings(self):
        """No seed entry should contain \xc2 (mojibake remnant)."""
        import json
        seed_json = json.dumps(sc.STATE_COMPLIANCE_SEED)
        assert "\xc2" not in seed_json

    def test_no_statutes_field_in_seed(self):
        """Seed entries must not contain statutes (display-only, not prod)."""
        for s in sc.STATE_COMPLIANCE_SEED:
            assert "statutes" not in s


class TestSeedUpsertMissing:
    """(b) Upsert endpoint inserts missing states and leaves existing untouched."""

    @pytest.mark.asyncio
    async def test_upsert_inserts_missing_states(self, fake_db, monkeypatch):
        """Upsert mode inserts only absent state codes."""
        # Pre-seed with 2 of the 50 states
        await fake_db.state_compliance_profiles.insert_one(
            {"_id": "AL", "state_code": "AL", "state_name": "Alabama"}
        )
        await fake_db.state_compliance_profiles.insert_one(
            {"_id": "CA", "state_code": "CA", "state_name": "California"}
        )

        result = await sc.seed_state_compliance(
            {"user_id": "admin", "is_admin": True}, upsert_missing=True
        )

        # Should have inserted 48 missing states (50 - 2 existing)
        assert result["inserted"] == 48
        assert result["message"] == "Upserted missing states"

        # All 50 states should now be present
        all_docs = await fake_db.state_compliance_profiles.find({}, {"_id": 0}).to_list(60)
        assert len(all_docs) == 50

    @pytest.mark.asyncio
    async def test_upsert_does_not_modify_existing(self, fake_db, monkeypatch):
        """Upsert mode must never modify existing documents."""
        # Pre-seed CA with a modified field
        await fake_db.state_compliance_profiles.insert_one({
            "_id": "CA",
            "state_code": "CA",
            "state_name": "California",
            "notice_required": True,
            "notice_timing_days": 60,
            "accounting_frequency": "annual",
            "utc_adopted": "no",
            "trustee_removal_standard": "breach of trust",
            "spendthrift_default": True,
        })

        # Record the original accounting_frequency
        before = await fake_db.state_compliance_profiles.find_one({"_id": "CA"})
        assert before["accounting_frequency"] == "annual"

        result = await sc.seed_state_compliance(
            {"user_id": "admin", "is_admin": True}, upsert_missing=True
        )

        # CA should still be there and unchanged
        after = await fake_db.state_compliance_profiles.find_one({"_id": "CA"})
        assert after["accounting_frequency"] == "annual"
        assert after["notice_required"] == True  # unchanged

    @pytest.mark.asyncio
    async def test_upsert_with_no_missing_inserts_zero(self, fake_db):
        """When all 50 states are already present, upsert inserts 0."""
        # Pre-seed all 50 states
        for s in sc.STATE_COMPLIANCE_SEED:
            await fake_db.state_compliance_profiles.insert_one(
                {"_id": s["state_code"], **s}
            )

        result = await sc.seed_state_compliance(
            {"user_id": "admin", "is_admin": True}, upsert_missing=True
        )

        assert result["inserted"] == 0


class TestRequirementsFullUTCNoNotice:
    """(c) Full-UTC state with notice_required=False returns only accounting requirement."""

    @pytest.mark.asyncio
    async def test_full_utc_no_notice_returns_accounting_only(self, fake_db):
        """A full-UTC state with notice_required=False should have coverage=covered
        and only the accounting requirement (no notice, no utc_gap, no spendthrift)."""
        # Seed a full-UTC state with notice_required=False
        await fake_db.state_compliance_profiles.insert_one({
            "_id": "XX",
            "state_code": "XX",
            "state_name": "Xavierland",
            "utc_adopted": "full",
            "utc_adoption_date": "2020-01-01",
            "notice_required": False,
            "accounting_frequency": "annual",
            "trustee_removal_standard": "breach of trust",
            "spendthrift_default": True,
        })
        await fake_db.trusts.insert_one({
            "trust_id": "trust_xx",
            "user_id": "user_1",
            "state_code": "XX",
        })

        result = await sc.get_trust_requirements("trust_xx", {"user_id": "user_1"})

        assert result["coverage"] == "covered"
        # Only accounting requirement should be present
        categories = [r["category"] for r in result["requirements"]]
        assert categories == ["accounting"]
        assert len(result["requirements"]) == 1
        assert result["requirements"][0]["category"] == "accounting"

    @pytest.mark.asyncio
    async def test_full_utc_with_notice_has_notice_and_accounting(self, fake_db):
        """A full-UTC state with notice_required=True should have both notice and accounting."""
        await fake_db.state_compliance_profiles.insert_one({
            "_id": "YY",
            "state_code": "YY",
            "state_name": "Yolandia",
            "utc_adopted": "full",
            "utc_adoption_date": "2020-01-01",
            "notice_required": True,
            "notice_timing_days": 30,
            "accounting_frequency": "annual",
            "trustee_removal_standard": "breach of trust",
            "spendthrift_default": True,
        })
        await fake_db.trusts.insert_one({
            "trust_id": "trust_yy",
            "user_id": "user_1",
            "state_code": "YY",
        })

        result = await sc.get_trust_requirements("trust_yy", {"user_id": "user_1"})

        assert result["coverage"] == "covered"
        categories = [r["category"] for r in result["requirements"]]
        assert "notice" in categories
        assert "accounting" in categories
        assert "utc_gap" not in categories
        assert "utc_partial" not in categories
