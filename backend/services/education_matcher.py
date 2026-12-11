"""Trust Assistant education-content matcher (2026-12-11).

Weaves TrustOffice education content (Trustee 101 course, guides, checklists,
knowledge articles) into chat. Static entries come from data/education_links.json;
live knowledge articles are matched from the knowledge_articles collection so
links carry real ka_* ids (resolved by the router, not here).

Design rules (Jeff directive 2026-12-11 + tone council):
- Scoring: keyword overlap between the user message and item topic_keywords/title;
  kind bonus (course-video > checklist > guide) for near-ties.
- Only items scoring above threshold return; max 3. No match -> empty (TA never
  invents links, and never links to its own records here — record links stay
  in-app via the existing renderer).
- Timestamp honesty: items may cite real duration; never a fabricated timestamp.
"""

import json
import os
import re
from typing import Any, Dict, List

_DATA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "education_links.json")
_MIN_SCORE = 3.0
_MAX_ITEMS = 3

_MANIFEST: List[Dict[str, Any]] | None = None


def _load_manifest() -> List[Dict[str, Any]]:
    global _MANIFEST
    if _MANIFEST is None:
        try:
            with open(_DATA_PATH) as f:
                _MANIFEST = json.load(f)
        except Exception:
            _MANIFEST = []
    return _MANIFEST


def _tokens(text: str) -> set:
    return {t for t in re.findall(r"[a-z0-9]{3,}", text.lower()) if t not in {
        "the", "and", "for", "with", "what", "how", "does", "do", "is", "are",
        "can", "you", "your", "about", "should", "when", "who", "was", "were",
    }}


def _score_item(item: Dict[str, Any], msg_tokens: set, msg_lower: str) -> float:
    score = 0.0
    kws = item.get("topic_keywords") or []
    title = (item.get("title") or "").lower()
    for kw in kws:
        kw_l = kw.lower()
        if kw_l in msg_lower:
            score += 2.2  # exact keyword hit is a strong signal
        else:
            kt = _tokens(kw_l)
            if kt and kt & msg_tokens:
                score += 0.5 * len(kt & msg_tokens)
    title_t = _tokens(title)
    overlap_t = title_t & msg_tokens
    if overlap_t:
        score += 0.8 * len(overlap_t)
    if score >= 1.5:
        score += 1.0 if item.get("kind") == "course-video" else (0.6 if item.get("kind") == "checklist" else 0.4)
    return round(score, 3)


def match_education_content(user_message: str, user_tokens: set | None = None,
                            article_candidates: List[Dict[str, Any]] | None = None) -> List[Dict[str, Any]]:
    """Top education matches for a user message.

    article_candidates: [{'id','title','slug','category','summary'}] live DB rows
    (router passes them, keeping this module storage-free and sync-importable).
    Scored the same way; returned with route '/knowledge/{id}'.
    """
    msg_lower = (user_message or "").lower()
    msg_tokens = user_tokens or _tokens(msg_lower)
    scored: List[Dict[str, Any]] = []

    for item in _load_manifest():
        route = item.get("route_or_url") or ""
        if not (route.startswith("/") and route != "/" or route.startswith("http")):
            continue  # placeholder/unknown destination — never link blind
        if not item.get("topic_keywords"):
            continue  # manifest hygiene: no keywords means accidental broad matches
        s = _score_item(item, msg_tokens, msg_lower)
        if s >= _MIN_SCORE:
            scored.append({**item, "_score": s})

    for a in (article_candidates or []):
        fa = {
            "title": a.get("title") or "",
            "kind": "article",
            "route_or_url": f"/knowledge/{a.get('id')}",
            "topic_keywords": (a.get("tags") or [])[:6],
            "duration": None,
            "description": (a.get("summary") or "")[:140],
            "_score": 0.0,
        }
        s = _score_item(fa, msg_tokens, msg_lower)
        if s >= _MIN_SCORE:
            scored.append({**fa, "_score": s})

    scored.sort(key=lambda x: (-x["_score"], x["title"]))
    seen_titles: set = set()
    out: List[Dict[str, Any]] = []
    for it in scored:
        if it["title"] in seen_titles:
            continue
        seen_titles.add(it["title"])
        out.append(it)
        if len(out) >= _MAX_ITEMS:
            break
    return out


def format_education_block(matches: List[Dict[str, Any]]) -> str:
    """Render matched items as the '## Education Library' prompt block."""
    if not matches:
        return ""
    lines = []
    for m in matches:
        dur = f", {m['duration']}" if m.get("duration") else ""
        desc = (m.get("description") or "").strip()
        if len(desc) > 110:
            desc = desc[:107] + "..."
        kind = (m.get("kind") or "content").replace("-", " ")
        lines.append(f"- [{m['title']}]({m['route_or_url']}) — {kind}{dur}: {desc}")
    return "\n".join(lines)
