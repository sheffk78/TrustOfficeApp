"""Member reports must be VISIBLE to the bug loop, not merely stored.

The failure mode this guards against is subtle: a report can be inserted into
db.error_logs successfully and still never reach anyone, because the
Auto-Error-Fixer queries with a projection and a resolved:false filter. A report
with the right collection but the wrong identity/clock fields is fetched blank —
it looks filed and behaves invisible. An early draft did exactly that
(`_id`/`created_at` instead of `error_id`/`timestamp`).

So these tests assert against the orchestrator's actual query shape, copied from
~/.hermes/scripts/trustoffice-error-orchestrator.py:fetch_errors().

REVIEW REGRESSIONS (2026-12-20, after Astra): the first version of the surrounding
code passed its own tests while being dead in production. Each defect below now has
a test that would have caught it:

  * C8  production history entries are dicts; the original used m.role/m.content and
        the tests passed SimpleNamespace objects, masking an AttributeError that
        fired on every conversation with history.
  * C2  every member's bug shared one fingerprint (no traceback -> sha1 of a
        constant), so the orchestrator froze the first member's text forever.
  * C5  bare "can't"/"wrong"/"cannot" counted as a bug, so ordinary fiduciary
        questions were filed and paged the team.
  * C6  redaction missed spaced SSNs, parenthesised phones, grouped cards, EINs and
        DOBs; markdown headings blanked the report body entirely.
"""
from __future__ import annotations

import asyncio
import os
import sys

import mongomock_motor
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import member_reports as mr
from member_reports import _m, _scrub, report_fingerprint


# The exact projection the orchestrator uses. Kept in sync with fetch_errors().
ORCHESTRATOR_PROJECTION = {
    "error_id": 1, "timestamp": 1, "error_type": 1, "error_message": 1,
    "stack_trace": 1, "component_stack": 1, "url": 1, "user_agent": 1,
    "metadata": 1,
}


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
        await mr.file_report(
            user_id="u1",
            user_message="the save button does nothing",
        )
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
        return await mr.file_report(
            user_id="u1",
            user_message="I click Create Minutes and it spins forever",
            screen="/minutes/create",
            attempted_action="create initial trustee minutes",
            conversation_excerpt="USER: it spins forever\nASSISTANT: let me help",
        )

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


def test_two_members_get_two_records(mock_error_store):
    """C2: the orchestrator freezes error_message per fingerprint.

    With the default fingerprint, both members collapsed onto one document and
    only the first member's text was ever surfaced.
    """

    async def go():
        await mr.file_report(user_id="user_A", user_message="the minutes button spins forever")
        await mr.file_report(user_id="user_B", user_message="the minutes button spins forever")
        return await mock_error_store.error_logs.find({}).to_list(10)

    docs = run(go())
    assert len(docs) == 2, (
        f"two different members' reports merged into {len(docs)} record(s) — "
        "the second member's problem would never be surfaced"
    )
    by_user = {(d.get("metadata") or {}).get("reported_by") for d in docs}
    assert by_user == {"user_A", "user_B"}


def test_unresolved_and_not_pre_classified_as_noise(mock_error_store):
    """A member hitting a wall must not be auto-dismissed by the loop."""
    run(mr.file_report(
        user_id="u1",
        user_message="this is broken, I can't save anything",
    ))
    doc = run(mock_error_store.error_logs.find_one({}))
    assert doc["resolved"] is False
    assert (doc.get("metadata") or {}).get("noise_class") is None


# ---------------------------------------------------------------------------
# C5: precision of the report gate
# ---------------------------------------------------------------------------
# These are REAL QUESTIONS from a trust-administration product. Filing them as
# bugs pages the team for nothing and tells a paying member their legal question
# was a malfunction. The original signal list ("can't", "cannot", "wrong", "error",
# "failed", "stuck", "confusing") filed most of the below.
REAL_QUESTIONS = [
    "Is it wrong to name my spouse as sole trustee?",
    "What happens if a beneficiary cannot be located?",
    "Can I be both trustee and beneficiary?",
    "What if a beneficiary dies before the trust is distributed?",
    "How do I remove a trustee who refuses to act?",
    "Is a pour-over will necessary with a living trust?",
    "Should I name a corporate trustee instead of a family member?",
    "What is the difference between a revocable and irrevocable trust?",
    "Do I need to file a separate tax return for the trust?",
    "When should I update my trust after moving to another state?",
    "Am I required to notify beneficiaries every year?",
    "Where is the minutes button?",
    "How does the Schedule A work?",
    "I can't remember my EIN — where do I find it?",
    "I don't understand the difference between these two options",
    "What does 'funding the trust' mean exactly?",
    "how do I add a beneficiary?",
    "what is a successor trustee",
    "when are my 1041 filings due",
    "tell me about HEMS distributions",
]

REAL_BUGS = [
    "I click Create Minutes and it spins forever",
    "The Save button is not working",
    "It won't let me add a beneficiary",
    "My upload keeps failing with an error message",
    "The page freezes when I open the vault",
    "Nothing happens when I click Generate",
    "It says field required but I filled everything in",
    "The total on my Schedule A shows the wrong amount",
    "The app crashed and I lost my changes",
    "This is so frustrating, the export button does nothing",
    "The dashboard shows a blank screen",
    "It keeps kicking me out when I try to save",
    "I can't create minutes",
    "this button does nothing",
    "it keeps failing when I save",
    "the app is broken",
    "my beneficiary amounts look wrong",
]


@pytest.mark.parametrize("question", REAL_QUESTIONS)
def test_real_questions_are_not_filed(question):
    assert mr.looks_like_report(question) is False, (
        f"ordinary fiduciary question would be filed as a bug and page the team: {question!r}"
    )


@pytest.mark.parametrize("bug", REAL_BUGS)
def test_real_bugs_are_filed(bug):
    assert mr.looks_like_report(bug) is True, f"real bug would not be filed: {bug!r}"


def test_empty_message_is_not_a_report():
    assert mr.looks_like_report("") is False
    assert mr.looks_like_report("   ") is False
    assert mr.looks_like_report(None) is False


def test_cant_with_a_system_verb_files():
    """'can't remember' is a person; 'can't save' is the software."""
    assert mr.looks_like_report("I can't save my minutes") is True
    assert mr.looks_like_report("I can't upload the deed") is True
    assert mr.looks_like_report("I can't remember my EIN") is False
    assert mr.looks_like_report("I cannot find the password I wrote down") is False


# ---------------------------------------------------------------------------
# C6: redaction
# ---------------------------------------------------------------------------


def test_ssn_is_redacted():
    out = _scrub("my ssn is 123-45-6789 and it spins", 500)
    assert "123-45-6789" not in out
    assert "[redacted-ssn]" in out


def test_spaced_ssn_is_redacted():
    """People type SSNs with spaces; the original only caught hyphens."""
    assert "123 45 6789" not in _scrub("ssn 123 45 6789", 500)


def test_parenthesised_phone_is_redacted():
    assert "555-1234" not in _scrub("call me at (801) 555-1234", 500)


def test_grouped_card_is_redacted():
    assert "4111" not in _scrub("card 4111 1111 1111 1111", 500)


def test_ein_is_redacted():
    assert "12-3456789" not in _scrub("ein 12-3456789", 500)


def test_dob_is_redacted():
    assert "04/12/1978" not in _scrub("born 04/12/1978", 500)


def test_email_is_redacted():
    assert "jane.doe@example.com" not in _scrub("email jane.doe@example.com", 500)


def test_long_account_number_is_redacted():
    assert "123456789012" not in _scrub("acct 123456789012", 500)


def test_headings_do_not_blank_the_report():
    """error_alerting strips '## Knowledge Base'-style sections wholesale.

    A member pasting page content (or writing their own heading) would have had
    their entire report body replaced with a placeholder, filing an empty report.
    """
    out = _scrub("## Knowledge Base\nI clicked save and it spins", 500)
    assert "Knowledge Base" in out
    assert "spins" in out
    assert not out.lstrip().startswith("#")


def test_scrub_preserves_ordinary_text():
    text = "I clicked Create Minutes and the page hung"
    assert _scrub(text, 500) == text


# ---------------------------------------------------------------------------
# C8: history shape
# ---------------------------------------------------------------------------


def test_history_reader_handles_dicts_and_objects():
    """Production passes dicts; tests passed objects. Both must work."""
    assert _m({"role": "user", "content": "hi"}, "role") == "user"
    assert _m({"role": "user", "content": "hi"}, "content") == "hi"

    class M:
        role = "assistant"
        content = "hello"

    assert _m(M(), "role") == "assistant"
    assert _m(M(), "content") == "hello"
    assert _m({}, "missing") is None
    assert _m(M(), "missing") is None


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------


def test_different_members_do_not_collide():
    fp_a = report_fingerprint("user_A", "bug", "the minutes button spins forever")
    fp_b = report_fingerprint("user_B", "bug", "the minutes button spins forever")
    assert fp_a != fp_b


def test_same_member_same_problem_dedupes():
    assert report_fingerprint("user_A", "bug", "it spins forever") == \
           report_fingerprint("user_A", "bug", "it spins   forever")


def test_same_member_different_problem_is_distinct():
    assert report_fingerprint("user_A", "bug", "the minutes button spins forever") != \
           report_fingerprint("user_A", "bug", "the export button does nothing")


# ---------------------------------------------------------------------------
# Categorisation
# ---------------------------------------------------------------------------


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


def test_prompt_block_tells_the_model_not_to_claim_it_fixed_a_bug():
    block = mr.prompt_block()
    low = block.lower()
    assert "never claim you have" in low
    assert "workaround" in low
    # the question-vs-bug distinction Jeff cares about
    assert "where is the minutes button" in low
    assert "spins forever" in low


def test_prompt_block_says_filing_is_automatic():
    """Filing is code, not the model — the model must not offer to do it."""
    block = mr.prompt_block()
    assert "already being logged" in block
    assert "you do not need to file" in block.lower()


def test_prompt_block_disambiguates_legal_questions():
    block = mr.prompt_block()
    assert "not a bug report" in block.lower()
