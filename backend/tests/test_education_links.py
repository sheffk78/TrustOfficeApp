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
    os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017/edu-link-test")
    os.environ.setdefault("DB_NAME", "edu-link-test")
    os.environ.setdefault("CORS_ORIGINS", "https://app.trustoffice.app")
    import routers.chat as rc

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
