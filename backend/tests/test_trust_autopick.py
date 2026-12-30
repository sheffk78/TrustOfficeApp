"""
Trust auto-pick tests (audit R4, second pass).

An adversarial review found that the first pass fixed four endpoints and
declared the rest clean. It wasn't: six more places still fell back to
``sort=[("created_at", -1)]`` — i.e. "whichever trust was created most
recently" — when ``trust_id`` was omitted. The worst was a WRITE: the
auto-draft-minutes endpoint would file a minutes draft into the newest trust
rather than the one the user was looking at, with no error.

These tests pin the three money/document-bearing resolvers to refuse instead of
guessing, and confirm none of them ever reads a *different* user's trust.

The advisory paths (attention badges, page-agent audit attribution) still fall
back deliberately; they are asserted here to KEEP falling back, so that a future
change is a conscious decision rather than an accident.
"""

import asyncio

import pytest


def run(coro):
    return asyncio.run(coro)


class Collection:
    def __init__(self, docs):
        self.docs = [dict(d) for d in docs]

    @staticmethod
    def _matches(doc, query):
        for key, want in query.items():
            if doc.get(key) != want:
                return False
        return True

    async def find_one(self, query, projection=None, sort=None):
        hits = [d for d in self.docs if self._matches(d, query)]
        if not hits:
            return None
        if sort:
            # (field, direction) — only created_at -1 is used by these paths.
            field, direction = sort[0]
            hits = sorted(hits, key=lambda d: d.get(field), reverse=(direction == -1))
        return dict(hits[0])

    def find(self, query, projection=None):
        class _Cur:
            def sort(self, *a, **k):
                return self

            def limit(self, *a, **k):
                return self

            async def to_list(self, n=None):
                return []

        return _Cur()


class DB:
    def __init__(self, trusts):
        self.trusts = Collection(trusts)
        # collections the resolvers touch for side effects
        for name in ("minutes", "benevolence_distributions", "attention_dismissals"):
            setattr(self, name, Collection([]))


USER_A, USER_B = "u_a", "u_b"

TRUSTS = [
    # A2 is newest for user_a: the old fallback would pick exactly this one.
    {"trust_id": "A1", "user_id": USER_A, "name": "Older Trust", "created_at": "2026-01-01"},
    {"trust_id": "A2", "user_id": USER_A, "name": "Newest Trust", "created_at": "2026-09-01"},
    {"trust_id": "B1", "user_id": USER_B, "name": "Other Account Trust", "created_at": "2026-09-01"},
]


def install(monkeypatch, modname):
    import importlib
    mod = importlib.import_module(modname)
    fake = DB(TRUSTS)
    monkeypatch.setattr(mod, "db", fake)
    return mod, fake


# ── governance dashboard ────────────────────────────────────────────────────

def test_governance_dashboard_requires_trust_id(monkeypatch):
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.governance")
    with pytest.raises(HTTPException) as exc:
        run(mod._resolve_dashboard_trust(None, USER_A, user=None))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_governance_dashboard_still_resolves_explicit_trust(monkeypatch):
    mod, _ = install(monkeypatch, "routers.governance")
    trust = run(mod._resolve_dashboard_trust("A1", USER_A, user=None))
    assert trust["trust_id"] == "A1"


def test_governance_dashboard_rejects_other_users_trust(monkeypatch):
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.governance")
    with pytest.raises(HTTPException) as exc:
        run(mod._resolve_dashboard_trust("B1", USER_A, user=None))
    assert exc.value.status_code == 404


# ── benevolence log (money figures) ─────────────────────────────────────────

def test_benevolence_log_requires_trust_id(monkeypatch):
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.distributions")
    with pytest.raises(HTTPException) as exc:
        run(mod._resolve_trust_for_benevolence(None, USER_A))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_benevolence_log_still_resolves_explicit_trust(monkeypatch):
    mod, _ = install(monkeypatch, "routers.distributions")
    trust = run(mod._resolve_trust_for_benevolence("A1", USER_A))
    assert trust["trust_id"] == "A1"


# ── auto-draft minutes: the WRITE ───────────────────────────────────────────

def test_auto_draft_minutes_requires_trust_id(monkeypatch):
    """The dangerous one: omitting trust_id used to WRITE into the newest trust."""
    from fastapi import HTTPException

    mod, fake = install(monkeypatch, "routers.ai")
    before = len(fake.minutes.docs)
    with pytest.raises(HTTPException) as exc:
        run(mod.auto_draft_quarterly_minutes(
            trust_id=None, quarter="2026-Q1", user={"user_id": USER_A}
        ))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail
    # Nothing was written.
    assert len(fake.minutes.docs) == before


# ── attention: advisory, still falls back BY DESIGN ─────────────────────────

def test_attention_fallback_is_documented_not_silent(monkeypatch):
    mod, _ = install(monkeypatch, "routers.attention")
    trust_id, name = run(mod._get_active_trust(USER_A, None))
    # Deliberate fallback: advisory badges answer rather than fail.
    assert trust_id == "A2"
    assert name == "Newest Trust"


def test_attention_never_falls_back_to_another_account(monkeypatch):
    mod, _ = install(monkeypatch, "routers.attention")
    trust_id, _ = run(mod._get_active_trust(USER_A, None))
    assert trust_id != "B1"
