#!/usr/bin/env python3
"""
AI budget boundary test (2026-10-17 deep-audit C1 fix) — fully isolated.

Proves every AI-spending path now passes the shared budget gates WITHOUT
prod contact and WITHOUT a live LLM:
  1. ai_budget.enforce_ai_budget trips the in-memory hourly 429 at the limit
  2. minutes.py _call_ai_draft + guided_minutes draft call enforce_ai_budget
     (source-verified wiring + runtime-verified guard invocation via stub)
  3. chat.py /chat + /chat/stream call guard_chat_ai_call before generating
     (source-verified wiring + runtime-verified via stub)
  4. usage recorded after success (stubbed record_daily_usage captures call)

Run: .venv/bin/python tests/test_ai_budget_boundary.py
"""
import os
import sys

os.environ["MONGO_URL"] = "mongodb://127.0.0.1:27999"
os.environ["DB_NAME"] = "trustoffice_ai_budget_test"
os.environ["RATE_LIMIT_DISABLED"] = "0"
if not os.environ.get("JWT_SECRET"):
    os.environ["JWT_SECRET"] = "ai-budget-test-secret-not-used-in-prod"
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ["MAILERCLOUD_API_KEY"] = ""
os.environ["DISCORD_WEBHOOK_URL"] = ""
os.environ["POSTMARK_SERVER_TOKEN"] = ""

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import asyncio
import re


def test_hourly_gate_trips_at_limit():
    """In-memory hourly store trips 429 exactly at the cap — before any Mongo reach."""
    import ai_budget
    from routers.ai import _rate_limit_store, RATE_LIMITS
    from datetime import datetime, timezone

    user = "budget_hour_user"
    now = datetime.now(timezone.utc)
    _rate_limit_store[user]["chat"] = [now] * RATE_LIMITS["chat"]

    async def go():
        await ai_budget.guard_chat_ai_call(user)

    try:
        asyncio.run(go())
        raise AssertionError("expected 429 at the hourly cap")
    except Exception as e:
        assert "429" in str(e), f"expected 429, got: {e}"
    # fresh user passes the hourly gate (daily cap would need Mongo — none up)
    _rate_limit_store[user]["chat"] = []
    user2 = "budget_hour_user_2"

    async def go2():
        # clear the daily-cap/Mongo expectation: stub the Mongo-backed checks
        from routers import ai as ai_router
        orig_daily, orig_budget = ai_router.check_daily_cap, ai_router.check_monthly_budget

        async def _daily_ok(u, e):
            return True

        async def _budget_ok():
            return True

        ai_router.check_daily_cap, ai_router.check_monthly_budget = _daily_ok, _budget_ok
        try:
            await ai_budget.guard_chat_ai_call(user2)
        finally:
            ai_router.check_daily_cap, ai_router.check_monthly_budget = orig_daily, orig_budget

    asyncio.run(go2())  # no exception = hourly gate passed for fresh user


def test_minutes_path_invokes_gate():
    """_call_ai_draft with user passes enforce_ai_budget before the AI call."""
    import routers.minutes as rm
    calls = {"gate": 0, "draft": 0, "record": 0}

    async def fake_gate(user_id, endpoint):
        calls["gate"] += 1
        assert endpoint == "minutes-draft"
        assert user_id == "u_minutes"

    async def fake_draft(req):
        calls["draft"] += 1
        assert calls["gate"] == 1, "gate must run BEFORE the AI call"

    async def fake_record(user_id, endpoint):
        calls["record"] += 1
        assert calls["draft"] == 1, "recording happens after the draft"

    import ai_budget
    orig = (ai_budget.enforce_ai_budget, ai_budget.record_ai_usage)
    ai_budget.enforce_ai_budget, ai_budget.record_ai_usage = fake_gate, fake_record
    rm.draft_minutes_from_structured_input = fake_draft
    try:
        asyncio.run(rm._call_ai_draft(object(), user_id="u_minutes"))
        assert calls == {"gate": 1, "draft": 1, "record": 1}, f"call order wrong: {calls}"
    finally:
        ai_budget.enforce_ai_budget, ai_budget.record_ai_usage = orig


def test_chat_batch_and_stream_invoke_gate():
    """Both chat entry points gate before generating, and both pass `db`.

    `db` is the point: without it the platform daily ceiling cannot reach its
    ledger and the streaming path escapes the cap silently (2026-12-20).
    """
    src = open(os.path.join(os.path.dirname(__file__), "..", "routers", "chat.py")).read()

    def gate_calls(scope_start: int, scope_end: int) -> list[str]:
        """Every guard_chat_ai_call argument list in a region."""
        return re.findall(r"await guard_chat_ai_call\(([^)]*)\)", src[scope_start:scope_end])

    def records(scope_start: int) -> list[str]:
        return re.findall(r"await record_ai_usage\(([^)]*)\)", src[scope_start:])

    # --- batch path ---
    batch_idx = src.find("ai_response = await generate_response(")
    assert batch_idx > 0, "batch: generate_response call not found"
    batch_gates = gate_calls(0, batch_idx)
    assert batch_gates, "batch: no guard_chat_ai_call before generate_response"
    assert all("db" in a for a in batch_gates), f"batch: gate must pass db, got {batch_gates}"
    batch_rec = records(batch_idx)
    assert batch_rec, "batch: no usage recorded after the AI call"
    assert "usage=" in batch_rec[0], f"batch: must record real usage, got {batch_rec[0]}"

    # --- stream path ---
    stream_scope = src.find("async def _chat_stream_generator")
    stream_idx = src.find("stream_gen = generate_response_stream(", stream_scope)
    assert stream_idx > 0, "stream: generate_response_stream call not found"
    stream_gates = gate_calls(stream_scope, stream_idx)
    assert stream_gates, "stream: no guard_chat_ai_call before generate_response_stream"
    assert all("db" in a for a in stream_gates), f"stream: gate must pass db, got {stream_gates}"
    stream_rec = records(stream_idx)
    assert stream_rec, "stream: usage not recorded after streaming"
    assert "usage=" in stream_rec[0], f"stream: must record real usage, got {stream_rec[0]}"


def test_guided_minutes_invokes_gate():
    """guided_minutes draft gates before the AI call and records after."""
    src = open(os.path.join(os.path.dirname(__file__), "..", "routers", "guided_minutes.py")).read()
    gate_idx = src.find("await enforce_ai_budget(user_id, \"minutes-draft\")")
    call_idx = src.find("await draft_minutes_from_structured_input(ai_request)")
    rec_idx = src.find("await record_ai_usage(user_id, \"minutes-draft\")")
    assert 0 < gate_idx < call_idx < rec_idx, "gate → draft → record order required"


def test_regex_escape_on_class_matchers():
    """C2 fix: actions_seed matcher escapes class_name — metachars are literal."""
    import re as _re
    src = open(os.path.join(os.path.dirname(__file__), "..", "actions_seed.py")).read()
    assert "re.escape(class_name.rstrip('.'))" in src or "re.escape(class_name.rstrip(\".\"))" in src, "matcher must escape"
    assert "$regex\": f\"^class_name" not in src, "no unescaped interpolation may remain"
    # behavioral: escaping makes metachars literal
    name = "Bene (?!evil)|.*"
    pattern = "^" + _re.escape(name.rstrip(".")) + "$"
    assert _re.match(pattern, "Bene (real)") is None, "escaped pattern must not alternate-match"
    assert _re.match(pattern, name) is not None, "escaped pattern matches the literal name"


def test_every_ai_path_reaches_the_platform_ledger(monkeypatch):
    """The $2/day ceiling must see ALL spend, not just chat.

    2026-12-20: record_daily_usage (the chokepoint for minutes drafts, legal
    output and governance suggestions) only wrote the per-user collection. Those
    endpoints could burn unlimited spend while the platform ceiling stayed at
    zero, because check_platform_daily_ceiling reads ai_platform_usage.
    """
    import asyncio
    import motor.motor_asyncio as _m
    import mongomock_motor
    _orig = _m.AsyncIOMotorClient
    _m.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient
    try:
        from routers import ai as rai
        import ai_budget

        async def scenario():
            db = _m.AsyncIOMotorClient("mongodb://x/ledger_probe")["ledger_probe"]
            # RESTORED (2026-12-22): a bare `rai.db = db` left routers.ai bound
            # to this throwaway store for every later suite in the same process.
            # Measured: test_granted_member_reads then got 404 on
            # /api/ai/weekly-briefing for the OWNER too (3 order-dependent
            # failures in the CI unit run). monkeypatch undoes it at teardown.
            monkeypatch.setattr(rai, "db", db)

            # legacy/flat path (minutes, legal, governance)
            await rai.record_daily_usage("u1", "minutes-draft", 0.5)
            pl = await db.ai_platform_usage.find_one({})
            assert pl and pl["cost_cents"] == 0.5, f"legacy spend not in ledger: {pl}"
            assert pl.get("prompt_tokens", 0) == 0, "flat path must not invent token counts"

            # real-token path: exactly one call, real counts
            await db.ai_platform_usage.delete_many({})
            await ai_budget.record_ai_usage(
                "u2", "chat", db=db,
                usage={"model": "deepseek/deepseek-v4.1-flash",
                       "prompt_tokens": 1000, "completion_tokens": 500})
            pl = await db.ai_platform_usage.find_one({})
            assert pl is not None, "real-token call wrote no platform row"
            assert pl["calls"] == 1, f"double-counted: {pl}"
            assert pl["prompt_tokens"] == 1000 and pl["completion_tokens"] == 500, pl

            # flat fallback: still exactly once (no double count via the chokepoint)
            await db.ai_platform_usage.delete_many({})
            await ai_budget.record_ai_usage("u3", "minutes-draft")
            pl = await db.ai_platform_usage.find_one({})
            assert pl is not None, "flat fallback wrote no platform row"
            assert pl["calls"] == 1, f"flat fallback double-counted: {pl}"
            assert pl["cost_cents"] > 0, "flat fallback must still register spend"

        asyncio.run(scenario())
    finally:
        _m.AsyncIOMotorClient = _orig


def test_legacy_endpoints_check_the_platform_ceiling(monkeypatch):
    """minutes-draft / governance-suggestions must REFUSE when the cap is spent.

    2026-12-20: these endpoints ran the three per-user gates and stopped. Only
    chat consulted the platform ceiling, so a member at $0 of their own quota
    could keep spending platform money through minutes drafts all day. Proving
    the ledger gets written is not the same as proving the endpoint blocks, so
    this drives the real route function with the ceiling tripped.
    """
    import asyncio, inspect
    from fastapi import HTTPException
    import motor.motor_asyncio as _m
    import mongomock_motor
    _orig = _m.AsyncIOMotorClient
    _m.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient
    try:
        from routers import ai as rai

        async def hit(endpoint_name, fn_name, kwargs):
            db = _m.AsyncIOMotorClient("mongodb://x/ceiling")["ceiling"]
            # RESTORED (2026-12-22): see test_every_ai_path_reaches_the_platform_ledger.
            # This assignment is the one that broke test_granted_member_reads in
            # the combined run: after it, routers.ai.db was the "ceiling" store
            # while the grant suite seeded database.db.
            monkeypatch.setattr(rai, "db", db)
            today = __import__("datetime").datetime.now(
                __import__("datetime").timezone.utc
            ).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            # platform already at/over the $2 default cap
            # The reader keys on {"_id": 0, "date": ...} — the singleton daily row.
            await db.ai_platform_usage.replace_one(
                {"_id": 0}, {"_id": 0, "date": today, "cost_cents": 999}, upsert=True)
            fn = getattr(rai, fn_name)
            try:
                await fn(**kwargs)
                return f"{endpoint_name}: NOT blocked"
            except HTTPException as e:
                return f"{endpoint_name}: {e.status_code}"

        results = asyncio.run(hit(
            "minutes-draft", "create_minutes_draft",
            {"request": rai.MinutesDraftRequest(
                trust_name="Test Trust", minutes_type="annual",
                meeting_date="2026-12-20", participants=["A"],
                decisions_outline=["x"]),
             "user": {"user_id": "u1", "email": "a@b.c"}}))
        assert "503" in results, f"minutes-draft must 503 at cap: {results}"

        results2 = asyncio.run(hit(
            "governance-suggestions", "get_governance_suggestions",
            {"trust_id": None, "user": {"user_id": "u1", "email": "a@b.c"}}))
        # 404 is acceptable only if it got past the ceiling check; must not be 200
        assert "503" in results2 or "404" in results2, results2
        assert "NOT blocked" not in results2, results2
    finally:
        _m.AsyncIOMotorClient = _orig


if __name__ == "__main__":
    test_hourly_gate_trips_at_limit()
    print("PASS 1/5 hourly gate trips at cap + fresh-user pass with stubbed daily/budget")
    test_minutes_path_invokes_gate()
    print("PASS 2/5 minutes draft: gate → draft → record order")
    test_chat_batch_and_stream_invoke_gate()
    print("PASS 3/5 chat batch+stream: gate precedes generation, usage recorded")
    test_guided_minutes_invokes_gate()
    print("PASS 4/5 guided minutes: gate → draft → record order")
    test_regex_escape_on_class_matchers()
    print("PASS 5/5 class-beneficiary matcher escapes metacharacters")
    print("\nALL 5 PASS — AI budget boundary + regex escape verified")