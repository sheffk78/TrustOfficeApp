"""
Trust auto-pick tests.

Every path that WRITES or DISCLOSES trust-specific data now either takes an
explicit trust, resolves a single unambiguous one, or refuses. The bug class was
a bare ``find_one({"user_id": ...})`` — no sort, no trust_id — silently taking
whichever trust Mongo returned first: an EIN overwritten on the wrong trust, a
confirmation letter delivered for it, a minutes draft naming trust B while the
trustee worked on trust A, an approval card flipped to "approved" that executed
nothing.

Each test here is paired with a mutation in ``mutation_check_trust_autopick.py``
that reverts exactly ONE fix; the suite must go red. A test that stays green
with its bug restored is worthless, and two of these were exactly that until an
independent reviewer proved it by scratch mutation — they exercised a shared
helper rather than the route call site that actually carried the fix.

What still falls back, deliberately: attention GET/badge/brief counts (count-only,
trust-agnostic in effect) and page_agent's audit tag, which is left NULL on a
multi-trust account rather than guessed — asserted here so a future change is
conscious.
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


def test_onboarding_refuses_when_trust_is_ambiguous(monkeypatch):
    """Onboarding steps are per-trust; no sort meant ANY trust could be reported."""
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.governance")
    with pytest.raises(HTTPException) as exc:
        run(mod.get_onboarding(trust_id=None, user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_minutes_context_refuses_when_trust_is_ambiguous(monkeypatch):
    """The wizard context prefills a minutes record that then gets written."""
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.minutes")
    with pytest.raises(HTTPException) as exc:
        run(mod.get_minutes_context(trust_id=None, user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_guided_minutes_context_refuses_when_trust_is_ambiguous(monkeypatch):
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.guided_minutes")
    with pytest.raises(HTTPException) as exc:
        run(mod.get_guided_minutes_context(trust_id=None, user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_confirm_action_refuses_approval_without_a_trust(monkeypatch):
    """Approving an action on a trust-less conversation wrote nothing but reported success.

    The card was flipped to "approved" before the `if trust_id:` gate, so the
    member saw "Action approved" while no ledger row, asset or minute existed.
    """
    from fastapi import HTTPException

    mod, fake = install(monkeypatch, "routers.chat")
    # conversation with NO trust_id, holding one assistant action card
    fake.chat_conversations.docs[:] = [{
        "conversation_id": "c1",
        "user_id": USER_A,
        "trust_id": None,
        "messages": [{"role": "assistant", "action_card": {"type": "contribute_asset", "data": {}}}],
    }]

    class _Req:
        action = "approve"
        edited_data = None

    with pytest.raises(HTTPException) as exc:
        run(mod.confirm_action("c1", 0, _Req(), user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "no trust" in exc.value.detail.lower()


def test_attention_dismiss_route_refuses_when_trust_is_ambiguous(monkeypatch):
    """Route-level: drop write_path=True at the call site and this must go red.

    The resolver test alone passes even if /dismiss forgets to pass
    write_path=True — proven by the reviewer with a scratch mutation. So the
    call site itself is asserted here.
    """
    from fastapi import HTTPException

    mod, _ = install(monkeypatch, "routers.attention")

    class _Req:
        check_id = "missing_ein"
        trust_id = None

    with pytest.raises(HTTPException) as exc:
        run(mod.dismiss_attention(_Req(), user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_id is required" in exc.value.detail


def test_external_delivery_refuses_when_two_trusts_share_a_name(monkeypatch):
    """A name match must be unique — find_one silently took whichever came first.

    This path WRITES the confirmation letter and overwrites EIN, so an ambiguous
    name is a mis-filed legal document, not a cosmetic pick.
    """
    from fastapi import HTTPException

    mod, fake = install_external(monkeypatch, trusts=[
        {"trust_id": "S1", "user_id": USER_A, "name": "The Smith Family Trust", "ein": "11-1111111"},
        {"trust_id": "S2", "user_id": USER_A, "name": "The Smith Family Trust", "ein": "22-2222222"},
    ])
    with pytest.raises(HTTPException) as exc:
        run(mod._resolve_trust(USER_A, _payload(trust_id=None, trust_name="The Smith Family Trust")))
    assert exc.value.status_code == 400
    assert "Smith Family Trust" in exc.value.detail


def _collect_events(agen):
    """Drain an SSE generator into [(event, payload), ...] in one place."""
    import json as _json

    async def _drain():
        out = []
        async for frame in agen:
            line = frame.strip()
            if not line.startswith("event:"):
                continue
            head, _, body = line.partition("\n")
            payload = body[len("data:"):].strip() if body.startswith("data:") else "{}"
            out.append((head.split(":", 1)[1].strip(), _json.loads(payload or "{}")))
        return out

    return _drain()


def test_chat_stream_refuses_when_trust_is_ambiguous(monkeypatch):
    """The SSE route swallows the 400 into an `error` event — assert that event.

    /chat/stream resolves through the same write_path gate as /chat, but it can
    never raise: the HTTPException is converted to an SSE frame. So a test that
    looks for a raised 400 finds nothing and silently passes. Dropping
    write_path=True here (proven by the reviewer) leaves every test green.
    """
    import json as _json

    mod, _ = install(monkeypatch, "routers.chat")
    events = run(_collect_events(mod._chat_stream_generator(
        user_id=USER_A, message="hello", conversation_id=None, trust_id=None,
    )))
    errs = [e for e in events if e[0] == "error"]
    assert errs, f"expected an error SSE event, got {[e[0] for e in events]}"
    assert errs[0][1]["status_code"] == 400
    assert "trust_id is required" in errs[0][1]["message"]


def test_chat_resolves_trust_from_a_pinned_conversation(monkeypatch):
    """Continuing an existing thread must not require re-stating trust_id.

    Resolving the request before reading the conversation's pin made every
    multi-trust follow-up turn a 400 — the frontend only sends trust_id when a
    trust is active, so ordinary replies would break. The pin is the answer.
    """
    mod, fake = install(monkeypatch, "routers.chat")
    fake.chat_conversations.docs[:] = [{
        "conversation_id": "cA1", "user_id": USER_A, "trust_id": "A1",
    }]
    resolved, _name = run(mod._resolve_chat_trust(USER_A, None, "cA1"))
    assert resolved == "A1", "a pinned conversation must resolve to its own trust"


def test_chat_still_refuses_an_unpinned_multi_trust_request(monkeypatch):
    """The pin must not become a way around the gate: no conversation, no trust."""
    from fastapi import HTTPException

    mod, fake = install(monkeypatch, "routers.chat")
    with pytest.raises(HTTPException) as exc:
        run(mod._resolve_chat_trust(USER_A, None, None))
    assert exc.value.status_code == 400


def test_chat_resolves_trust_from_a_foreign_pin(monkeypatch):
    """A pin pointing at someone else's trust must be refused, not honoured.

    The pin is read straight from the conversation doc, so it has to pass the
    same ownership check as an explicit trust_id. Trusting it blindly would let
    a corrupted or migrated conversation write into another account's trust.
    """
    from fastapi import HTTPException

    mod, fake = install(monkeypatch, "routers.chat")
    fake.chat_conversations.docs[:] = [{
        "conversation_id": "cB1", "user_id": USER_A, "trust_id": "B1",
    }]
    with pytest.raises(HTTPException) as exc:
        run(mod._resolve_chat_trust(USER_A, None, "cB1"))
    assert exc.value.status_code in (403, 404), "a foreign pin must not resolve"


def _async_none():
    """A metering/budget stub that always passes."""
    async def _inner(*a, **k):
        return None

    return _inner


def test_ai_minutes_draft_refuses_to_name_an_arbitrary_trust(monkeypatch):
    """ai.py's draft names the trust + jurisdiction, so a guess is a wrong document.

    It used find_one with no sort and no trust_id: on a multi-trust account the
    draft could describe trust B while the trustee was working on trust A, and
    the AI call was logged under that same wrong id.
    """
    from fastapi import HTTPException
    import ai_service

    mod, _ = install(monkeypatch, "routers.ai")
    # Neutralise the metering layers so only the trust resolution is exercised.
    for name in ("check_rate_limit", "check_daily_cap", "check_monthly_budget"):
        monkeypatch.setattr(mod, name, _async_none(), raising=False)

    req = ai_service.MinutesDraftRequest(
        minutes_type="annual", meeting_date="2026-12-30",
        participants=["A"], decisions_outline=["d"], trust_name="",
    )
    with pytest.raises(HTTPException) as exc:
        run(mod.create_minutes_draft(req, user={"user_id": USER_A}))
    assert exc.value.status_code == 400
    assert "trust_name is required" in exc.value.detail


def test_ai_minutes_draft_still_resolves_a_single_trust_account(monkeypatch):
    """One trust is unambiguous, so the convenience path must keep working."""
    import ai_service

    mod, _ = install(monkeypatch, "routers.ai")
    for name in ("check_rate_limit", "check_daily_cap", "check_monthly_budget"):
        monkeypatch.setattr(mod, name, _async_none(), raising=False)
    monkeypatch.setattr(mod, "check_platform_daily_ceiling", _async_none(), raising=False)
    monkeypatch.setattr(mod, "log_ai_call", lambda *a, **k: None, raising=False)
    monkeypatch.setattr(mod, "record_daily_usage", _async_none(), raising=False)

    async def _draft(request):
        # The resolution we care about has already happened by now.
        assert request.trust_name == "Only Trust"
        return {"ok": True}

    monkeypatch.setattr(mod, "draft_minutes_from_structured_input", _draft, raising=False)

    req = ai_service.MinutesDraftRequest(
        minutes_type="annual", meeting_date="2026-12-30",
        participants=["A"], decisions_outline=["d"], trust_name="",
    )
    assert run(mod.create_minutes_draft(req, user={"user_id": USER_C})) == {"ok": True}


def test_page_agent_audit_leaves_trust_untagged_when_ambiguous(monkeypatch):
    """Audit attribution: tag the row when one trust, leave it NULL when unsure.

    Not worth refusing a request over — but the old code took the newest trust
    and filed the row as if the member had been working on it. NULL is honest.
    """
    from fastapi import HTTPException

    mod, fake = install(monkeypatch, "routers.page_agent")
    captured = {}

    async def _audit(**kw):
        captured.update(kw)

    class _Sub:
        is_read_only = False
        is_active = True
        status = "active"

    async def _sub(*a, **k):
        return _Sub()

    def _boom(*a, **k):
        raise HTTPException(status_code=502, detail="upstream down")

    monkeypatch.setattr(mod, "_audit_log", _audit, raising=False)
    monkeypatch.setattr(mod, "get_subscription_state", _sub, raising=False)
    monkeypatch.setattr(mod, "_call_openrouter", _boom, raising=False)

    class _Req:
        headers = {}

    body = mod.LLMProxyRequest(model="m", messages=[{"role": "user", "content": "hi"}])
    with pytest.raises(HTTPException):
        run(mod.page_agent_llm_proxy(_Req(), body, user={"user_id": USER_A}))
    assert "trust_id" in captured, "the failure path must still audit"
    assert captured["trust_id"] is None, "an ambiguous account must not be tagged"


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
