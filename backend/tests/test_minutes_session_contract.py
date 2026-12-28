"""Phase 0 contract tests — a session-built minutes record must be a valid input
to annual reconciliation.

Plan: Kit/life/brands/TrustOffice/PLAN-conversational-minutes-2026-12-28.md §5
Phase 0, exit criterion:
    "The backend can persist, resume and validate a quarterly minutes session
     independently of the chat conversation."

and the Phase 1 non-negotiable:
    "A quarterly record created through TA must be a valid input to the existing
     annual reconciliation process. Do not build a chat path that saves only
     polished prose."

These tests are about the RECORD CONTRACT, not prose. annual_scanner reads
minutes_records and maps each row through _minutes_to_item(), which consumes
minutes_id / minutes_type / meeting_date / trust_id and relies on user_id for
tenant scoping. A record missing any of those is silently dropped from the
year's reconciliation -- it looks saved and is functionally invisible.

Pure in-process: FakeDB double, no live MongoDB, mirroring
tests/test_annual_scanner.py.
"""
import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_database")
os.environ.setdefault("JWT_SECRET", "test-secret-for-tests")


def run(coro):
    return asyncio.run(coro)


# ── Minimal FakeDB (only what the scanner touches) ───────────────────────────

class _Cursor:
    def __init__(self, docs):
        self._docs = docs

    async def to_list(self, length=None):
        return self._docs if length is None else self._docs[:length]


class _Coll:
    def __init__(self):
        self.documents = []

    def _matches(self, doc, query):
        for key, cond in query.items():
            if isinstance(cond, dict):
                if "$in" in cond and doc.get(key) not in cond["$in"]:
                    return False
                if "$ne" in cond and doc.get(key) == cond["$ne"]:
                    return False
            elif doc.get(key) != cond:
                return False
        return True

    def find(self, query, projection=None):
        return _Cursor(
            [dict(d) for d in self.documents if self._matches(d, query)]
        )

    async def find_one(self, query, projection=None):
        for d in self.documents:
            if self._matches(d, query):
                return dict(d)
        return None


class _DB:
    def __init__(self):
        self.transactions = _Coll()
        self.distribution_records = _Coll()
        self.schedule_a_items = _Coll()
        self.minutes_records = _Coll()
        self.trusts = _Coll()


@pytest.fixture
def fake_db(monkeypatch):
    db = _DB()
    # The scanner validates the trust belongs to the caller before scanning.
    db.trusts.documents.append(
        {"trust_id": "trust_t1", "user_id": "u_t1", "name": "Test Trust"}
    )
    import routers.annual_scanner as annual_mod

    monkeypatch.setattr(annual_mod, "db", db)
    monkeypatch.setattr("dependencies.db", db, raising=False)
    return db


USER = {"user_id": "u_t1", "email": "t@example.com"}


# ── Validation: the gate itself ──────────────────────────────────────────────

def _good_session():
    return {
        "session_id": "gms_test1",
        "trust_id": "trust_t1",
        "user_id": "u_t1",
        "state": "DRAFT_READY",
        "period_type": "quarterly",
        "collected": {
            "meeting_date": "2026-04-15",
            "participants": ["Jeff Kohler"],
            "decisions": ["Approved the distribution to the income beneficiary."],
            "asset_updates": {
                "asset_gold": {
                    "value": 43120.68,
                    "value_source": "live_spot",
                }
            },
        },
    }


def test_complete_session_validates_clean():
    from guided_minutes_service import validate_session_for_draft

    assert validate_session_for_draft(_good_session()) == []


def test_missing_meeting_date_blocks_draft():
    from guided_minutes_service import validate_session_for_draft

    s = _good_session()
    s["collected"]["meeting_date"] = None
    problems = validate_session_for_draft(s)
    assert any("meeting_date" in p for p in problems)


def test_malformed_meeting_date_blocks_draft():
    """A date the scanner cannot parse never lands in a reconciliation window."""
    from guided_minutes_service import validate_session_for_draft

    s = _good_session()
    s["collected"]["meeting_date"] = "April 15th, 2026"
    problems = validate_session_for_draft(s)
    assert any("YYYY-MM-DD" in p for p in problems)


def test_missing_decisions_blocks_draft():
    from guided_minutes_service import validate_session_for_draft

    s = _good_session()
    s["collected"]["decisions"] = []
    assert any("decision" in p for p in validate_session_for_draft(s))


def test_missing_participants_blocks_draft():
    from guided_minutes_service import validate_session_for_draft

    s = _good_session()
    s["collected"]["participants"] = []
    assert any("participant" in p for p in validate_session_for_draft(s))


def test_asset_update_without_source_blocks_draft():
    """Provenance is the whole point: a value with no source cannot be defended
    in minutes years later."""
    from guided_minutes_service import validate_session_for_draft

    s = _good_session()
    s["collected"]["asset_updates"]["asset_gold"].pop("value_source")
    problems = validate_session_for_draft(s)
    assert any("value_source" in p for p in problems)


def test_asset_update_without_value_blocks_draft():
    from guided_minutes_service import validate_session_for_draft

    s = _good_session()
    s["collected"]["asset_updates"]["asset_gold"].pop("value")
    assert any("no value" in p for p in validate_session_for_draft(s))


# ── Record contract: what the annual scanner consumes ────────────────────────

def test_record_validation_requires_scanner_fields():
    from guided_minutes_service import validate_minutes_record

    doc = {
        "minutes_id": "minutes_abc123",
        "trust_id": "trust_t1",
        "user_id": "u_t1",
        "minutes_type": "quarterly",
        "meeting_date": "2026-04-15",
        "participants_text": "Jeff Kohler",
        "status": "draft",
    }
    assert validate_minutes_record(doc) == []

    for field in ("minutes_id", "trust_id", "user_id", "minutes_type",
                  "meeting_date"):
        broken = dict(doc)
        broken.pop(field)
        problems = validate_minutes_record(broken)
        assert any(field in p for p in problems), field


def test_record_validation_rejects_bad_type_and_date():
    from guided_minutes_service import validate_minutes_record

    doc = {
        "minutes_id": "minutes_abc123",
        "trust_id": "trust_t1",
        "user_id": "u_t1",
        "minutes_type": "gossip",
        "meeting_date": "15/04/2026",
        "participants_text": "x",
        "status": "draft",
    }
    problems = validate_minutes_record(doc)
    assert any("minutes_type" in p for p in problems)
    assert any("YYYY-MM-DD" in p for p in problems)


# ── End-to-end: session-built record reaches the annual scan ─────────────────

def test_record_built_from_session_appears_in_annual_scan(fake_db, monkeypatch):
    """THE Phase 0 exit criterion, mechanically.

    Build a record the way the guided path builds one, hand it to the real
    annual scanner, and confirm it is picked up as a reconcilable item rather
    than silently dropped.
    """
    from guided_minutes_service import validate_minutes_record
    from routers.annual_scanner import get_annual_scan

    # A record shaped exactly like save_draft_via_minutes_router output, but with
    # a finalized status so it represents a completed quarterly meeting.
    record = {
        "minutes_id": "minutes_q2t1",
        "trust_id": "trust_t1",
        "user_id": "u_t1",
        "minutes_type": "quarterly",
        "meeting_date": "2026-04-15",
        "participants_text": "Jeff Kohler, Ann Trustee",
        "decisions_text": "RESOLVED, that the distribution be approved.",
        "created_at": "2026-04-15T18:00:00+00:00",
        "template_type": "guided_minutes",
        "template_data": {"meeting_date": "2026-04-15"},
        "status": "final",
    }

    # It must satisfy the contract before we even store it.
    assert validate_minutes_record(record) == []

    fake_db.minutes_records.documents.append(record)

    async def _no_gate(*a, **k):
        return {"user_id": "u_t1", "org_grant": None}

    monkeypatch.setattr("dependencies.get_current_user", _no_gate, raising=False)

    resp = run(get_annual_scan("trust_t1", 2026, USER))

    items = [it for g in resp["groups"] for it in g["items"]]
    matched = [
        it for it in items
        if it.get("source_ref") == "minutes_q2t1"
    ]
    assert matched, (
        "session-built minutes record did not reach the annual scan -- it would "
        f"be silently omitted from reconciliation. groups={[g['group'] for g in resp['groups']]}"
    )
    assert matched[0]["source_collection"] == "minutes_records"
    assert matched[0]["group"] == "structural_documentation"
    assert matched[0]["date"] == "2026-04-15"


def test_minutes_record_outside_year_window_is_not_reconciled(fake_db):
    """Control: proves the previous test passes because of correct windowing,
    not because the scanner includes everything."""
    from routers.annual_scanner import get_annual_scan

    fake_db.minutes_records.documents.append({
        "minutes_id": "minutes_q2_2025",
        "trust_id": "trust_t1",
        "user_id": "u_t1",
        "minutes_type": "quarterly",
        "meeting_date": "2025-04-15",
        "participants_text": "x",
        "status": "final",
    })

    resp = run(get_annual_scan("trust_t1", 2026, USER))
    items = [it for g in resp["groups"] for it in g["items"]]
    assert not [it for it in items if it.get("source_ref") == "minutes_q2_2025"]
