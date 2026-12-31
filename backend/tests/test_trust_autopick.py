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
            got = doc.get(key)
            if isinstance(want, dict):
                # Minimal Mongo operator support so date-range, $ne and the
                # name-resolution $regex behave like the real collection.
                # An operator we have not modelled raises: a fake that silently
                # "matches" unknown operators is how a green test stops meaning
                # anything (this bit me on the $regex name lookup).
                opts = want.get("$options", "")
                for op, arg in want.items():
                    if op == "$options":
                        continue
                    if op == "$ne":
                        if got == arg:
                            return False
                    elif op == "$gte":
                        if got is None or not got >= arg:
                            return False
                    elif op == "$lte":
                        if got is None or not got <= arg:
                            return False
                    elif op == "$regex":
                        import re
                        flags = re.IGNORECASE if "i" in opts else 0
                        if got is None or not re.search(arg, got, flags):
                            return False
                    else:
                        raise AssertionError(
                            f"fake Collection cannot model operator {op!r}; "
                            "add it rather than letting the query silently match"
                        )
            elif got != want:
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
        hits = [d for d in self.docs if self._matches(d, query)]

        class _Cur:
            def sort(self, *a, **k):
                return self

            def limit(self, *a, **k):
                return self

            async def to_list(self, n=None):
                return [dict(h) for h in (hits if n is None else hits[:n])]

        return _Cur()

    async def insert_one(self, doc):
        self.docs.append(dict(doc))
        return doc


class DB:
    # Every collection the resolvers touch, under its REAL name in the handler.
    # ``minutes`` is kept as an alias for minutes_records so older assertions
    # still read naturally.
    _COLLECTIONS = (
        "trusts", "minutes_records", "distribution_records", "schedule_a_items",
        "transactions", "compensation_payments", "benevolence_distributions",
        "attention_dismissals", "vault_documents", "users",
    )

    def __init__(self, trusts):
        self.trusts = Collection(trusts)
        for name in self._COLLECTIONS:
            if name != "trusts":
                setattr(self, name, Collection([]))
        self.minutes = self.minutes_records

    def __getattr__(self, name):
        # Handlers reach for collections lazily; an unknown one must not explode
        # the test with AttributeError — it should look like empty data.
        if name.startswith("_"):
            raise AttributeError(name)
        coll = Collection([])
        object.__setattr__(self, name, coll)
        return coll


USER_A, USER_B = "u_a", "u_b"
USER_C = "u_c"  # owns exactly ONE trust: the only case where auto-pick is safe

TRUSTS = [
    # A2 is newest for user_a: the old fallback would pick exactly this one.
    {"trust_id": "A1", "user_id": USER_A, "name": "Older Trust", "created_at": "2026-01-01"},
    {"trust_id": "A2", "user_id": USER_A, "name": "Newest Trust", "created_at": "2026-09-01"},
    {"trust_id": "B1", "user_id": USER_B, "name": "Other Account Trust", "created_at": "2026-09-01"},
    {"trust_id": "C1", "user_id": USER_C, "name": "Only Trust", "created_at": "2026-09-01"},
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

def install_database(monkeypatch):
    """Patch ``database.db`` — the handle the minutes handler ACTUALLY uses.

    The previous version of this test patched ``routers.ai.db``, but the handler
    does ``from database import db as _db`` inside the function body. So the
    patch never applied, ``_db`` was the real (unseeded, unreachable) database,
    and the 400 assertion passed purely because the guard fires before any DB
    access. Reintroducing the auto-pick bug left the test green — a mutation-
    proof fake. Patching the module the handler imports from is the fix.
    """
    import database
    fake = DB(TRUSTS)
    monkeypatch.setattr(database, "db", fake)
    return fake


def test_auto_draft_minutes_requires_trust_id(monkeypatch):
    """The dangerous one: omitting trust_id used to WRITE into the newest trust."""
    from fastapi import HTTPException

    import routers.ai as ai_mod

    fake = install_database(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        run(ai_mod.auto_draft_quarterly_minutes(
            trust_id=None, quarter="2026-Q1", user={"user_id": USER_A}
        ))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail
    # Nothing was written — specifically not into A2, the newest trust.
    assert fake.minutes_records.docs == []


def test_auto_draft_minutes_writes_into_the_selected_trust_not_the_newest(monkeypatch):
    """End-to-end on the real handler: the draft lands in the trust we named.

    With the auto-pick bug restored this test fails on ``trust_id`` — the draft
    is filed under A2 (newest) instead of A1 (selected) — which is exactly the
    misfile the fix exists to prevent. This is the assertion the old test was
    missing.
    """
    import routers.ai as ai_mod

    fake = install_database(monkeypatch)
    # Activity in BOTH trusts so either resolution succeeds and the only thing
    # under test is WHICH trust receives the draft.
    for tid in ("A1", "A2"):
        fake.distribution_records.docs.append({
            "trust_id": tid,
            "user_id": USER_A,
            "amount": 1000,
            "beneficiary_name": "Red Cross",
            "date": "2026-02-15",
        })

    result = run(ai_mod.auto_draft_quarterly_minutes(
        trust_id="A1", quarter="2026-Q1", user={"user_id": USER_A}
    ))

    assert result["quarter"] == "2026-Q1"
    assert len(fake.minutes_records.docs) == 1
    written = fake.minutes_records.docs[0]
    assert written["trust_id"] == "A1", "draft was filed into the wrong trust"
    assert written["user_id"] == USER_A
    assert written["status"] == "draft"


def test_auto_draft_minutes_rejects_a_foreign_trust(monkeypatch):
    """Explicit trust_id belonging to someone else must 404, not write."""
    from fastapi import HTTPException

    import routers.ai as ai_mod

    fake = install_database(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        run(ai_mod.auto_draft_quarterly_minutes(
            trust_id="B1", quarter="2026-Q1", user={"user_id": USER_A}
        ))
    assert exc.value.status_code == 404
    assert fake.minutes_records.docs == []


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


def test_attention_dismiss_write_path_refuses_when_trust_is_ambiguous(monkeypatch):
    """POST /attention/dismiss UPSERTS a dismissal — it must not guess the trust.

    A dismissal filed against the wrong trust silently hides a real compliance
    alert on the trust the user was actually looking at, for 30 days. The GET
    paths keep the advisory fallback on purpose; the write does not.
    """
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.attention")
    with pytest.raises(HTTPException) as exc:
        run(mod._get_active_trust(
            USER_A, None, raise_on_explicit_missing=True, write_path=True
        ))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_attention_dismiss_still_works_for_single_trust_account(monkeypatch):
    """The single-trust case must keep working — nothing to disambiguate."""
    mod, _ = install(monkeypatch, "routers.attention")
    trust_id, name = run(mod._get_active_trust(
        USER_C, None, raise_on_explicit_missing=True, write_path=True
    ))
    assert trust_id == "C1"
    assert name == "Only Trust"


# ── binder cover sheet + governance activity: disclosure surfaces ───────────

def test_binder_cover_sheet_refuses_when_trust_is_ambiguous(monkeypatch):
    """The cover sheet prints EIN + trustees. It must not print the wrong trust's.

    Previously it took whichever trust Mongo returned first and the comment
    claimed that was insertion order. MongoDB does not guarantee natural order
    without a sort, so the printed legal document could belong to either trust.
    """
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.binder")
    with pytest.raises(HTTPException) as exc:
        run(mod.get_binder_cover_sheet_data(trust_id=None, user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_binder_cover_sheet_resolves_explicit_trust(monkeypatch):
    mod, _ = install(monkeypatch, "routers.binder")
    resp = run(mod.get_binder_cover_sheet_data(trust_id="A1", user={"user_id": USER_A}))
    assert resp.trust_name == "Older Trust"


def test_binder_cover_sheet_works_for_single_trust_account(monkeypatch):
    mod, _ = install(monkeypatch, "routers.binder")
    resp = run(mod.get_binder_cover_sheet_data(trust_id=None, user={"user_id": USER_C}))
    assert resp.trust_name == "Only Trust"


def test_binder_cover_sheet_rejects_another_accounts_trust(monkeypatch):
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.binder")
    with pytest.raises(HTTPException) as exc:
        run(mod.get_binder_cover_sheet_data(trust_id="B1", user={"user_id": USER_A}))
    assert exc.value.status_code == 404


def test_governance_activity_refuses_when_trust_is_ambiguous(monkeypatch):
    """The activity timeline is member-visible audit history."""
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.governance")
    with pytest.raises(HTTPException) as exc:
        run(mod.get_activity(trust_id=None, limit=20, user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_governance_activity_works_for_single_trust_account(monkeypatch):
    mod, fake = install(monkeypatch, "routers.governance")
    out = run(mod.get_activity(trust_id=None, limit=20, user={"user_id": USER_C}))
    assert "activities" in out


# ── external document delivery: the OTHER write path ────────────────────────
def install_external(monkeypatch, trusts=None):
    """Patch the handle ``external_trust_docs`` imported at module scope."""
    import routers.external_trust_docs as ext

    fake = DB(trusts or TRUSTS)
    monkeypatch.setattr(ext, "db", fake)
    return ext, fake


def _payload(trust_name, trust_id=None, ein=None):
    import routers.external_trust_docs as ext

    return ext.DeliverDocumentsRequest(
        wingpoint_ref="WP-1",
        customer_email="a@example.com",
        trust_name=trust_name,
        trust_id=trust_id,
        ein=ein,
        documents=[],
    )


def test_external_delivery_never_writes_into_an_arbitrary_trust(monkeypatch):
    """The hole: unmatched payload used to resolve to ANY trust the user owned.

    That silently stored vault documents and overwrote the EIN on a trust the
    caller never named — the single worst write in the auto-pick family.
    """
    from fastapi import HTTPException

    ext, _ = install_external(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        run(ext._resolve_trust(USER_A, _payload("Some Other Trust Name")))
    assert exc.value.status_code == 404
    assert "not delivered" in exc.value.detail


def test_external_delivery_still_resolves_an_exact_name_match(monkeypatch):
    ext, _ = install_external(monkeypatch)
    trust = run(ext._resolve_trust(USER_A, _payload("Newest Trust")))
    assert trust["trust_id"] == "A2"
    assert trust["user_id"] == USER_A


def test_external_delivery_still_resolves_an_explicit_trust_id(monkeypatch):
    ext, _ = install_external(monkeypatch)
    trust = run(ext._resolve_trust(USER_A, _payload("irrelevant name", trust_id="A1")))
    assert trust["trust_id"] == "A1"


def test_external_delivery_rejects_another_accounts_trust_id(monkeypatch):
    """User A sending user B's trust_id must not resolve, even by name fallback."""
    from fastapi import HTTPException

    ext, _ = install_external(monkeypatch)
    with pytest.raises(HTTPException) as exc:
        run(ext._resolve_trust(USER_A, _payload("Other Account Trust", trust_id="B1")))
    # Name match is scoped to USER_A, so B1's name cannot rescue the payload.
    assert exc.value.status_code == 404
