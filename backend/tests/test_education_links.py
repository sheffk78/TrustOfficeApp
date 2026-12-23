"""Education-content integration (2026-12-11): matcher + prompt injection.

Jeff directive: weave TrustOffice education content (Trustee 101 course,
guides, checklists, knowledge articles) into Trust Assistant so it can point
members to the right video/article; links open in a new browser window
(frontend responsibility, tested there — here we pin backend behavior).
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.education_matcher import (  # noqa: E402
    format_education_block,
    match_education_content,
)


@pytest.fixture(scope="module")
def manifest():
    import json
    with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "education_links.json")) as f:
        return json.load(f)


# ── Manifest integrity ───────────────────────────────────────────────────

def test_manifest_is_real_content(manifest):
    assert len(manifest) >= 100, "education manifest lost content"
    kinds = {m["kind"] for m in manifest}
    assert "course-video" in kinds and "checklist" in kinds


def test_trustee101_lessons_have_real_routes(manifest):
    lessons = [m for m in manifest if (m.get("route_or_url") or "").startswith("/course/lesson/")]
    assert len(lessons) == 9, "Trustee 101 = 9 lessons, routes must be real"
    assert sorted(int(m["route_or_url"].rsplit("/", 1)[1]) for m in lessons) == list(range(1, 10))


# ── Matching behavior ────────────────────────────────────────────────────

def test_hems_question_matches_course_video():
    m = match_education_content("what is HEMS and how do distributions work")
    titles = [x["title"] for x in m]
    assert any("HEMS" in t for t in titles), "HEMS question should surface the HEMS video/guide"


def test_duties_question_matches_trustee101():
    m = match_education_content("im new — what are my duties as trustee")
    assert m and m[0]["route_or_url"].startswith("/course/lesson/"), "duties -> Trustee 101 lesson"


def test_gate_blocks_action_and_write_intents():
    """Action/write turns never get education links (member drives; no volunteering)."""
    import asyncio
    import os

    os.environ.setdefault("JWT_SECRET", "test-jwt-secret-education-links")
    os.environ.setdefault("CORS_ORIGINS", "https://app.trustoffice.app")
    import routers.chat as rc

    # DB-free isolation (session pollution fix 2026-12-12): this file used to
    # drive real Motor I/O inside asyncio.run() temp loops, which bound
    # database.client to a loop that closes at function exit — poisoning the
    # shared Motor pool for any suite whose app client rides the SAME module
    # singleton later in the process (golden k1/k2 4x RuntimeError: Event loop
    # is closed when both suites ran in one pytest run). The gate under test
    # sits ABOVE the db read — stub it out and never touch Mongo here.
    class _StubColl:
        def find(self, *a, **k):
            raise AssertionError("db must not be touched before the intent gate")

        def __aiter__(self):
            return iter(()).__aiter__()

    class _StubDB:
        knowledge_articles = _StubColl()

        def __getattr__(self, name):
            # 2026-12-23: this assignment used to leak into the rest of the
            # pytest process. rc.db was overwritten at test time and never
            # restored, so any LATER suite touching a non-stubbed collection
            # died with "_StubDB' object has no attribute 'users'". Delegating
            # unknown attributes to the real db keeps this test DB-free for the
            # gate it exercises without poisoning the process.
            return getattr(_real_db, name)

    _real_db = rc.db
    rc.db = _StubDB()
    try:
        return _run_gate_checks(rc)
    finally:
        rc.db = _real_db


def _run_gate_checks(rc):
    """The actual assertions, with rc.db stubbed for the duration."""
    import asyncio
    import os

    os.environ.setdefault("JWT_SECRET", "test-jwt-secret-education-links")
    os.environ.setdefault("CORS_ORIGINS", "https://app.trustoffice.app")

    async def _run():
        return await rc._education_library_block("what is HEMS", "create_distribution")

    block = asyncio.run(_run())
    assert block == "", "action intents must never carry education links"

    async def _run2():
        return await rc._education_library_block("what is HEMS", "ask_knowledge")

    block2 = asyncio.run(_run2())
    assert "EDUCATION LIBRARY" in block2, "knowledge intent carries matched links"


def test_greeting_never_matches():
    assert match_education_content("hello") == []


def test_no_links_without_route():
    for q in ("what is HEMS", "trust meeting minutes", "trustee duties"):
        for x in match_education_content(q):
            route = x.get("route_or_url") or ""
            assert route.startswith(("/", "http")) and route != "/", f"blind link for {x['title']}"


def test_article_candidate_roundtrip():
    m = match_education_content(
        "how do meeting minutes work",
        article_candidates=[{"id": "ka_test123", "title": "Trust Meeting Minutes",
                             "tags": ["minutes", "UTC 703"], "summary": "How to document."}],
    )
    hit = [x for x in m if x["route_or_url"] == "/knowledge/ka_test123"]
    assert hit, "live article candidate should match minutes question"


def test_max_three_and_dedupe():
    m = match_education_content(
        "meeting minutes templates and UTC 703 and court ready records",
        article_candidates=[{"id": "ka_a", "title": "Meeting Minutes", "tags": ["minutes"], "summary": ""}] * 2,
    )
    assert len(m) <= 3
    assert len({x["title"] for x in m}) == len(m), "duplicate titles collapsed"


def test_block_format_has_markdown_links():
    block = format_education_block(match_education_content("how do meeting minutes work in a trust"))
    assert block.startswith("- ["), "markdown link format for chat rendering"
    assert "](/course/lesson/" in block
    assert "None" not in block, "no raw None routes"


def test_empty_matches_no_block():
    assert format_education_block([]) == ""



# ============================================================================
# Stream-path education + preference interception parity (council lane A P1)
# The /ai/chat/stream generator (routers/chat.py) must:
#   - call _education_library_block(message, intent) with the SAME gate set as
#     the batch path (ask_knowledge + general_chat only),
#   - place preference interception (line ~4255) BEFORE the education block is
#     consumed at the LLM call so intercepted preference turns never carry
#     education text,
#   - emit education-block content only on non-intercepted turns.

def _read_chat_source():
    return open(
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "routers",
            "chat.py",
        )
    ).read()


def test_stream_path_uses_same_education_gate_as_batch():
    """Both LLM call sites (batch ~line 844, stream ~line 4418) feed the
    education block through the identical helper — the intent gate lives in
    _education_library_block itself, so one gate covers both paths."""
    src = _read_chat_source()
    assert src.count("await _education_library_block(") == 2, "batch + stream call sites"
    # batch site uses request.message, stream site uses message
    assert "await _education_library_block(request.message, intent)" in src
    assert "await _education_library_block(message, intent)" in src


def test_gate_test_does_not_leak_stub_db():
    """The stubbed db must not survive into later suites (2026-12-23).

    test_gate_blocks_action_and_write_intents replaces rc.db to avoid real
    Motor I/O. It used to leave that stub installed for the rest of the pytest
    process, which broke any later suite touching a non-stubbed collection
    ('_StubDB' object has no attribute 'users' / 'schedule_a_items' /
    'trust_unit_certificates'). This asserts the assignment is now scoped.
    """
    import routers.chat as rc

    before = getattr(rc, "db", None)
    assert type(before).__name__ != "_StubDB", (
        "rc.db is still a _StubDB after the gate test ran — the stub leaked "
        "out of its test and will break any later suite that reads another "
        "collection."
    )

    # And the restoration must be real: the prior object is a database-like
    # handle, not the stub.
    assert hasattr(before, "__getitem__") or hasattr(before, "list_collection_names"), (
        f"rc.db was left as {type(before)!r}, which does not look like a "
        f"database handle."
    )



def test_stream_path_preference_interception_precedes_llm_and_education():
    """Stream generator order: prepare context → preference interception →
    budget gate → LLM (education block rides the same user_message). The
    interception block must sit between context prep and the LLM call so an
    intercepted preference turn returns before any education injection."""
    src = _read_chat_source()
    intercept = src.index("await _preferences_response_text(user_id, message, intent)")
    budget = src.index("from ai_budget import guard_chat_ai_call, record_ai_usage", intercept)
    llm_call = src.index("generate_response_stream(", budget)
    assert intercept < budget < llm_call, (
        "stream order broken: interception must precede budget gate and LLM"
    )
    # intercepted turns return before the LLM stream begins
    ret = src.index("return", src.index("logger.info(f\"CHAT_STREAM_PREFERENCE", intercept))
    assert ret < llm_call


def test_stream_chat_stream_preference_marker_persists():
    """Regression beacon: the stream path's logged interception marker must
    exist — if the interception block is moved/removed, this fails."""
    src = _read_chat_source()
    assert "CHAT_STREAM_PREFERENCE" in src
