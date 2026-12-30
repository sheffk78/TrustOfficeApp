"""
Cross-trust isolation tests (audit R3/R4/R11).

The gap this closes: before now, every multi-trust test either ran with a
single active trust or asserted prompt strings. Nothing seeded two trusts with
distinct rows and asserted that reading under B never returns A's rows.

Two behaviours are pinned per endpoint:

  1. ``?trust_id=B`` returns only B's rows.
  2. Omitting ``trust_id`` returns the caller's OWN trust set — never another
     user's rows, and never a single arbitrary "newest" trust.

The second assertion is the subtle one. These endpoints previously queried
``{"user_id": ...}`` alone when the param was absent, which also matches rows
whose ``trust_id`` is missing or points at a deleted trust. Scoping to an
explicit ``$in`` of the caller's trust ids is what makes that impossible.

Hermetic: fake collections, no Mongo, no network, no app import side effects.
"""

import asyncio

import pytest


def run(coro):
    return asyncio.run(coro)


class Cursor:
    """Motor's find() returns a cursor synchronously; only to_list is awaited."""

    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, *a, **k):
        return self

    def skip(self, n):
        self._docs = self._docs[n:]
        return self

    def limit(self, n):
        self._docs = self._docs[:n]
        return self

    async def to_list(self, length=None):
        return self._docs if length is None else self._docs[:length]


class Collection:
    def __init__(self, docs):
        self.docs = [dict(d) for d in docs]
        self.last_query = None

    @staticmethod
    def _matches(doc, query):
        for key, want in query.items():
            got = doc.get(key)
            if isinstance(want, dict) and "$in" in want:
                if got not in want["$in"]:
                    return False
            elif got != want:
                return False
        return True

    def find(self, query, projection=None):
        self.last_query = query
        return Cursor(d for d in self.docs if self._matches(d, query))

    async def count_documents(self, query):
        self.last_query = query
        return sum(1 for d in self.docs if self._matches(d, query))

    async def distinct(self, field, query):
        self.last_query = query
        return sorted({d[field] for d in self.docs if self._matches(d, query) and field in d})

    async def find_one(self, query, projection=None, sort=None):
        self.last_query = query
        for d in self.docs:
            if self._matches(d, query):
                return dict(d)
        return None


class DB:
    def __init__(self, **colls):
        for name, docs in colls.items():
            setattr(self, name, Collection(docs))


def trust(tid, uid, created="2026-01-01"):
    return {"trust_id": tid, "user_id": uid, "name": f"Trust {tid}", "created_at": created}


# ── the two accounts ────────────────────────────────────────────────────────
# user_a owns A1 and A2. user_b owns B1. Each trust has distinct rows.
USER_A, USER_B = "u_a", "u_b"

SEED = dict(
    trusts=[
        trust("A1", USER_A, "2026-01-01"),
        trust("A2", USER_A, "2026-06-01"),  # newest — the old fallback would pick this
        trust("B1", USER_B),
    ],
    beneficiaries=[
        {"beneficiary_id": "ben_a1", "user_id": USER_A, "trust_id": "A1", "name": "A1 Child"},
        {"beneficiary_id": "ben_a2", "user_id": USER_A, "trust_id": "A2", "name": "A2 Child"},
        {"beneficiary_id": "ben_b1", "user_id": USER_B, "trust_id": "B1", "name": "B1 Child"},
        # A row with no trust_id: previously matched a user_id-only query.
        {"beneficiary_id": "ben_orphan", "user_id": USER_A, "name": "Orphan"},
    ],
    governance_tasks=[
        {"task_id": f"t_{t}", "user_id": u, "trust_id": tid, "due_date": "2026-01-0%d" % (i + 1),
         "task_type": "annual_review", "description": f"task {t}", "created_at": "2026-01-01T00:00:00Z"}
        for i, (t, u, tid) in enumerate([
            ("a1", USER_A, "A1"), ("a2", USER_A, "A2"), ("b1", USER_B, "B1"),
        ])
    ] + [
        # ownerless: no trust_id at all
        {"task_id": "t_orphan", "user_id": USER_A, "due_date": "2026-01-04",
         "task_type": "annual_review", "description": "orphan", "created_at": "2026-01-01T00:00:00Z"},
    ],
    entities=[
        {"entity_id": f"e_{t}", "user_id": u, "trust_id": tid,
         "name": f"Entity {t}", "entity_type": "llc", "created_at": "2026-01-01T00:00:00Z"}
        for (t, u, tid) in [("a1", USER_A, "A1"), ("a2", USER_A, "A2"), ("b1", USER_B, "B1")]
    ] + [
        {"entity_id": "e_orphan", "user_id": USER_A,
         "name": "Orphan Entity", "entity_type": "llc", "created_at": "2026-01-01T00:00:00Z"},
    ],
    entity_relationships=[
        {"relationship_id": f"r_{t}", "user_id": u, "trust_id": tid,
         "parent_entity_id": f"e_{t}", "child_entity_id": f"e_{t}_child",
         "relationship_type": "ownership", "notes": "", "created_at": "2026-01-01T00:00:00Z"}
        for (t, u, tid) in [("a1", USER_A, "A1"), ("a2", USER_A, "A2"), ("b1", USER_B, "B1")]
    ] + [
        # ownerless relationship: without this row the unscoped test passed on
        # the UNFIXED code too, making it a no-op. Found by adversarial review.
        {"relationship_id": "r_orphan", "user_id": USER_A,
         "parent_entity_id": "e_x", "child_entity_id": "e_y",
         "relationship_type": "ownership", "notes": "", "created_at": "2026-01-01T00:00:00Z"},
    ],
)


@pytest.fixture
def db(monkeypatch):
    """Install a fake DB into every router under test."""
    fake = DB(**SEED)
    for mod in (
        "routers.beneficiaries",
        "routers.tasks",
        "routers.entities",
    ):
        monkeypatch.setattr(__import__(mod, fromlist=["db"]), "db", fake)
    return fake


def ids(rows, key):
    return sorted(r[key] for r in rows)


# ── beneficiaries list (audit R3) ───────────────────────────────────────────

def test_beneficiaries_scoped_to_one_trust(db):
    from routers.beneficiaries import list_beneficiaries

    rows = run(list_beneficiaries(trust_id="A1", user={"user_id": USER_A}))
    assert ids(rows["beneficiaries"], "beneficiary_id") == ["ben_a1"]


def test_beneficiaries_unscoped_returns_only_own_trust_set(db):
    from routers.beneficiaries import list_beneficiaries

    rows = run(list_beneficiaries(trust_id=None, user={"user_id": USER_A}))
    got = ids(rows["beneficiaries"], "beneficiary_id")
    # Both of A's trusts, and NOT the ownerless row.
    assert got == ["ben_a1", "ben_a2"]
    assert "ben_orphan" not in got


def test_beneficiaries_never_cross_accounts(db):
    from routers.beneficiaries import list_beneficiaries

    rows = run(list_beneficiaries(trust_id=None, user={"user_id": USER_B}))
    assert ids(rows["beneficiaries"], "beneficiary_id") == ["ben_b1"]


# ── governance tasks (audit R3) ─────────────────────────────────────────────

def test_tasks_scoped_to_one_trust(db):
    from routers.tasks import get_tasks

    rows = run(get_tasks(trust_id="A1", user={"user_id": USER_A}))
    assert [r.task_id for r in rows] == ["t_a1"]


def test_tasks_unscoped_returns_only_own_trust_set(db):
    from routers.tasks import get_tasks

    rows = run(get_tasks(trust_id=None, user={"user_id": USER_A}))
    got = sorted(r.task_id for r in rows)
    assert got == ["t_a1", "t_a2"]
    assert "t_orphan" not in got
    assert "t_b1" not in got


# ── entities (audit R3, deliberate all-trusts view kept) ────────────────────

def test_entities_scoped_to_one_trust(db):
    from routers.entities import get_entities

    out = run(get_entities(trust_id="A2", skip=0, limit=50, user={"user_id": USER_A}))
    assert [e.entity_id for e in out["items"]] == ["e_a2"]


def test_entities_all_trusts_view_still_works_and_stays_in_account(db):
    from routers.entities import get_entities

    out = run(get_entities(trust_id=None, skip=0, limit=50, user={"user_id": USER_A}))
    got = sorted(e.entity_id for e in out["items"])
    # The all-trusts view remains functional...
    assert got == ["e_a1", "e_a2"]
    # ...but is bounded by the caller's trust set, not bare user_id.
    assert "e_orphan" not in got
    assert "e_b1" not in got
    assert out["total"] == 2


def test_entity_relationships_scoped_to_one_trust(db):
    from routers.entities import get_relationships

    out = run(get_relationships(trust_id="A1", skip=0, limit=50, user={"user_id": USER_A}))
    assert [r.relationship_id for r in out["items"]] == ["r_a1"]


def test_entity_relationships_unscoped_excludes_other_accounts(db):
    from routers.entities import get_relationships

    out = run(get_relationships(trust_id=None, skip=0, limit=50, user={"user_id": USER_A}))
    got = sorted(r.relationship_id for r in out["items"])
    assert got == ["r_a1", "r_a2"]
    assert "r_b1" not in got
    # The assertion that actually proves the fix: an orphan row (no trust_id)
    # matched the old bare user_id query but must not appear under $in scoping.
    assert "r_orphan" not in got


# ── beneficiaries dashboard: no more newest-trust guess (audit R4) ──────────

def test_dashboard_requires_trust_id_instead_of_guessing_newest(db):
    from fastapi import HTTPException

    from routers.beneficiaries import get_beneficiary_dashboard

    with pytest.raises(HTTPException) as exc:
        run(get_beneficiary_dashboard(trust_id=None, user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_dashboard_rejects_another_users_trust(db):
    from fastapi import HTTPException

    from routers.beneficiaries import get_beneficiary_dashboard

    with pytest.raises(HTTPException) as exc:
        run(get_beneficiary_dashboard(trust_id="B1", user={"user_id": USER_A}))
    assert exc.value.status_code == 404
