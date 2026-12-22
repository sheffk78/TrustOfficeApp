"""Regression gate: the knowledge path must never state a false zero (2026-12-22).

Bug this locks: build_trust_context() set structure_summary={} for lightweight
intents (ask_knowledge / general_chat / emergency / whats_needs_attention) to
save DB round-trips. trust_brief._render_summaries() then rendered that empty
dict as its defaults — "0 entities, 0 beneficiaries, 0 Schedule A assets" — so a
member with a populated Schedule A asked "what does my trust own?" and was told
they owned nothing. Live prod probe 2026-12-22 caught it on a trust holding
asset_5a7693dbf06a while the API returned 1 item.

Guarantees:
  (a) the lightweight path fetches counts (count_documents + $group) so the
      brief carries real numbers
  (b) a partial summary is LABELLED, never rendered as an unqualified fact
  (c) a summary that failed to load omits the line instead of printing zeros
  (d) the full path is byte-identical in behaviour to before

Unit-level: mongomock-backed for (a), pure functions for (b)-(d).
"""
import asyncio
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_structure_fidelity")
os.environ.setdefault("JWT_SECRET", "test-secret-structure-fidelity")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ.setdefault("RATE_LIMIT_DISABLED", "1")

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import trust_brief as tb


def _run(coro):
    # Python 3.14 removed the implicit main-thread loop; asyncio.run owns it.
    return asyncio.run(coro)


# --------------------------------------------------------------- (b) + (c) ---
# Pure renderer assertions: no Mongo needed.

def _structure_line(structure: dict) -> str:
    lines = tb._render_summaries({}, structure, {})
    hits = [ln for ln in lines if ln.startswith("Structure:")]
    return hits[0] if hits else ""


def test_partial_summary_renders_real_counts_not_zeros():
    """The exact prod case: 1 asset, told it was empty."""
    line = _structure_line({
        "partial": True,
        "entity_count": 0,
        "beneficiary_count": 2,
        "schedule_a_asset_count": 1,
        "schedule_a_total_value": 18000,
    })
    assert "1 Schedule A assets" in line
    assert "2 beneficiaries" in line
    assert "not loaded" in line, "a partial read must be labelled as such"


def test_partial_summary_never_asserts_zero_assets():
    """Guarding against the regression itself, in the strictest form."""
    line = _structure_line({"partial": True, "schedule_a_asset_count": 1,
                            "schedule_a_total_value": 18000})
    assert "0 Schedule A" not in line


def test_failed_load_omits_the_line_entirely():
    """{"partial": True} and nothing else = we know nothing. Say nothing."""
    line = _structure_line({"partial": True})
    assert line == "", f"expected no Structure line, got {line!r}"


def test_full_summary_unchanged():
    """The expensive path's rendering must not move."""
    line = _structure_line({
        "entity_count": 1,
        "beneficiary_count": 2,
        "schedule_a_asset_count": 4,
        "schedule_a_total_value": 900000,
        "communications_total": 12,
        "communications_pending_action": 0,
    })
    assert line == (
        "Structure: 1 entities, 2 beneficiaries, 4 Schedule A assets ($900,000.00)"
    )


def test_unknowns_do_not_invent_emptiness_when_not_measured():
    """"No Schedule A assets recorded" is a fact — only say it if we counted."""
    assert tb_needs_measure({"partial": True}) == []
    assert tb_needs_measure({"partial": True, "schedule_a_asset_count": 0}) == [
        "No Schedule A assets recorded — trust inventory unknown"
    ]


def tb_needs_measure(structure: dict):
    import chat_service as cs
    return cs._structure_unknowns(structure)


def test_unknowns_full_path_still_reports_empty_schedule():
    import chat_service as cs
    out = cs._structure_unknowns({"schedule_a_asset_count": 0, "partial": False})
    assert out == ["No Schedule A assets recorded — trust inventory unknown"]


# ------------------------------------------------------------------- (a) ------
# Lightweight build against mongomock: real counts, no document scan.

class _AsyncCursor:
    def __init__(self, cursor):
        self._cursor = cursor

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._cursor)
        except StopIteration:
            raise StopAsyncIteration

    def sort(self, *a, **kw):
        self._cursor = self._cursor.sort(*a, **kw)
        return self

    async def to_list(self, n):
        out = []
        for doc in self._cursor:
            out.append(doc)
            if len(out) >= n:
                break
        return out


class _AsyncCollection:
    def __init__(self, coll):
        self._coll = coll

    async def find_one(self, *a, **kw):
        return self._coll.find_one(*a, **kw)

    def find(self, *a, **kw):
        return _AsyncCursor(self._coll.find(*a, **kw))

    async def count_documents(self, *a, **kw):
        return self._coll.count_documents(*a, **kw)

    def aggregate(self, pipeline, **kw):
        return _AsyncCursor(self._coll.aggregate(pipeline, **kw))

    async def insert_one(self, *a, **kw):
        return self._coll.insert_one(*a, **kw)


class _AsyncDB:
    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return _AsyncCollection(self._db[name])


@pytest.fixture()
def seeded_db(monkeypatch):
    mongomock = pytest.importorskip("mongomock")
    import chat_service as cs

    raw = mongomock.MongoClient()["test_structure_fidelity"]
    monkeypatch.setattr(cs, "db", _AsyncDB(raw), raising=False)

    # Seed through the synchronous handle — the shim's insert_one is a coroutine
    # by design (motor parity) and would need an event loop otherwise.
    raw.schedule_a_items.insert_one({
        "item_id": "asset_5a7693dbf06a", "trust_id": "trust_fid", "user_id": "u_fid",
        "description": "2019 Honda Accord", "category": "other_property",
        "status": "active", "approximate_value": 18000,
    })
    raw.schedule_a_items.insert_one({
        "item_id": "asset_disposed", "trust_id": "trust_fid", "user_id": "u_fid",
        "description": "Old boat", "status": "disposed", "approximate_value": 5000,
    })
    raw.entities.insert_one({
        "entity_id": "e1", "trust_id": "trust_fid", "user_id": "u_fid",
        "entity_type": "llc", "name": "Holdings LLC",
    })
    return cs


def test_lightweight_build_reports_active_asset_count(seeded_db):
    cs = seeded_db
    summary = _run(cs._build_structure_summary("trust_fid", "u_fid", lightweight=True))
    assert summary["schedule_a_asset_count"] == 1, "disposed assets must not count"
    assert summary["schedule_a_total_value"] == 18000
    assert summary["entity_count"] == 1
    assert summary["partial"] is True


def test_lightweight_build_pins_user_id(seeded_db):
    """Cross-tenant leak guard: another user's assets must never be counted."""
    cs = seeded_db
    summary = _run(cs._build_structure_summary("trust_fid", "someone_else", lightweight=True))
    assert summary["schedule_a_asset_count"] == 0
    assert summary["entity_count"] == 0


def test_lightweight_build_omits_communications_key(seeded_db):
    """Not loaded = key absent, so the renderer can never turn it into a zero."""
    cs = seeded_db
    summary = _run(cs._build_structure_summary("trust_fid", "u_fid", lightweight=True))
    assert "communications_total" not in summary
    assert "communications_pending_action" not in summary


def test_full_build_still_returns_every_key(seeded_db):
    cs = seeded_db
    summary = _run(cs._build_structure_summary("trust_fid", "u_fid"))
    for key in ("entity_count", "entity_type_counts", "beneficiary_count",
                "schedule_a_asset_count", "schedule_a_total_value",
                "communications_total", "communications_pending_action"):
        assert key in summary, f"full path lost {key}"
    assert summary["schedule_a_asset_count"] == 1
    assert not summary.get("partial")


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
