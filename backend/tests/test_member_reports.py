"""Member reports must be VISIBLE to the bug loop, not merely stored.

The failure mode this guards against is subtle: a report can be inserted into
db.error_logs successfully and still never reach anyone, because the
Auto-Error-Fixer queries with a projection and a resolved:false filter. A report
with the right collection but the wrong identity/clock fields is fetched blank —
it looks filed and behaves invisible. My first draft did exactly that
(`_id`/`created_at` instead of `error_id`/`timestamp`).

So these tests assert against the orchestrator's actual query shape, copied from
~/.hermes/scripts/trustoffice-error-orchestrator.py:fetch_errors().
"""
from __future__ import annotations

import asyncio
import inspect

import mongomock_motor
import pytest

import member_reports as mr


# The exact projection the orchestrator uses. Kept in sync with fetch_errors().
ORCHESTRATOR_PROJECTION = {
    "error_id": 1, "timestamp": 1, "error_type": 1, "error_message": 1,
    "stack_trace": 1, "component_stack": 1, "url": 1, "user_agent": 1,
    "metadata": 1,
}


def _db():
    return mongomock_motor.AsyncMongoMockClient()["reporttest"]


async def _file(**kwargs):
    db = _db()
    defaults = dict(user_id="user-1", user_message="I click Create Minutes and it spins forever")
    defaults.update(kwargs)
    result = await mr.file_report(**defaults)
    return db, result


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def mock_error_store(monkeypatch):
    """Point error_alerting's module-level db at an in-memory store.

    member_reports delegates to error_alerting.report_error on purpose (one error
    store, one id scheme, one alert policy). That module binds `db` at import and
    exposes no injection point, so the honest way to test the integration is to
    swap the module attribute — the same seam the app itself uses.
    """
    import error_alerting
    store = mongomock_motor.AsyncMongoMockClient()["reporttest"]
    monkeypatch.setattr(error_alerting, "db", store)
    # Suppress the outbound Discord/webhook side effect; we assert storage shape.
    monkeypatch.setattr(error_alerting, "_send_discord_alert", lambda *a, **k: None, raising=False)
    return store


# ---------------------------------------------------------------------------
# The report reaches the loop
# ---------------------------------------------------------------------------


def test_report_is_returned_by_the_orchestrator_query(mock_error_store):
    async def go():
        await mr.file_report( user_id="u1",
            user_message="the save button does nothing")
        # Byte-for-byte the query the cron uses.
        return await mock_error_store.error_logs.find(
            {"resolved": False}, ORCHESTRATOR_PROJECTION
        ).sort("timestamp", -1).to_list(100)

    rows = run(go())
    assert len(rows) == 1, f"orchestrator would see {len(rows)} reports, expected 1"
    row = rows[0]
    # If either of these is missing the report is fetched as a blank row and
    # never escalated.
    assert row.get("error_id"), "error_id missing — orchestrator cannot identify the report"
    assert row.get("timestamp"), "timestamp missing — orchestrator cannot age the report"
    assert row["error_type"].startswith(mr.MEMBER_REPORT_TYPE)
    # `resolved` is deliberately NOT in the projection, so its absence here is
    # correct — the {"resolved": False} filter already proved it unresolved.


def test_report_carries_the_detail_needed_to_fix_it(mock_error_store):
    async def go():
        return await mr.file_report( user_id="u1",
            user_message="I click Create Minutes and it spins forever",
            screen="/minutes/create",
            attempted_action="create initial trustee minutes",
            conversation_excerpt="USER: it spins forever\nASSISTANT: let me help")

    run(go())
    docs = run(mock_error_store.error_logs.find({}).to_list(10))
    assert len(docs) == 1
    doc = docs[0]
    ctx = doc["metadata"]
    assert ctx["source"] == "trust_assistant"
    assert ctx["reported_by"] == "u1"
    assert ctx["screen"] == "/minutes/create"
    assert ctx["attempted_action"] == "create initial trustee minutes"
    assert "spins forever" in ctx["conversation_excerpt"]


def test_report_is_never_classified_as_noise(mock_error_store):
    """A member hitting a wall must not be auto-dismissed by the loop."""
    run(mr.file_report(user_id="u1",
                      user_message="this is broken, I can't save anything"))
    doc = run(mock_error_store.error_logs.find_one({}))
    assert doc["resolved"] is False
    assert (doc.get("metadata") or {}).get("noise_class") is None


def test_ssn_and_long_numbers_are_redacted(mock_error_store):
    """The log is agent-read and surfaces in Discord — no member identifiers."""
    run(mr.file_report(
        user_id="u1",
        user_message="my ssn is 123-45-6789 and my acct is 123456789012"))
    doc = run(mock_error_store.error_logs.find_one({}))
    assert "123-45-6789" not in (doc["error_message"] or "")
    assert "123456789012" not in (doc["error_message"] or "")
    assert "[redacted-ssn]" in doc["error_message"]


# ---------------------------------------------------------------------------
# Detection & categorisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "I can't create minutes",
    "this button does nothing",
    "it keeps failing when I save",
    "the app is broken",
    "my beneficiary amounts look wrong",
])
def test_detects_real_problem_reports(text):
    assert mr.looks_like_report(text) is True


@pytest.mark.parametrize("text", [
    "how do I add a beneficiary?",
    "what is a successor trustee",
    "when are my 1041 filings due",
    "tell me about HEMS distributions",
])
def test_does_not_flag_ordinary_questions(text):
    assert mr.looks_like_report(text) is False


@pytest.mark.parametrize("text,expected", [
    ("I can't save my minutes", "cannot_complete"),
    ("the beneficiary total is wrong", "data_wrong"),
    ("I can't find the vault", "confusing"),
    ("it crashes when I upload", "bug"),
])
def test_categorisation(text, expected):
    assert mr.categorize(text) == expected


def test_model_category_wins_when_valid():
    assert mr.categorize("I can't save", model_category="complaint") == "complaint"
    assert mr.categorize("I can't save", model_category="nonsense") == "cannot_complete"


# ---------------------------------------------------------------------------
# Member-facing honesty
# ---------------------------------------------------------------------------


def test_confirmation_states_a_person_reviews_it_and_promises_no_fix_time():
    msg = mr.confirmation_message("bug", "mem_abc12345deadbeef")
    low = msg.lower()
    assert "mem_abc1" in msg           # a short reference they can quote
    assert "logged" in low or "recorded" in low
    # must not claim a fix, a timeline, or that it is resolved
    for forbidden in ("fixed", "resolved", "will be fixed by", "within 24"):
        assert forbidden not in low, f"confirmation must not promise: {forbidden}"


def test_prompt_block_tells_the_model_not_to_claim_it_fixed_a_bug():
    block = mr.prompt_block()
    low = block.lower()
    assert "never claim you have" in low
    assert "workaround" in low
    # the question-vs-bug distinction Jeff cares about
    assert "where is the minutes button" in low
    assert "spins forever" in low
