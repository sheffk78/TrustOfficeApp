"""Runtime grounding gates for Trust Assistant responses.

Four gates (not prompt text) that intercept assistant replies after generation
and before they reach the member. Each gate validates a specific failure class
discovered in the 2026-12-01 council review (COUNCIL-SYNTHESIS.md) by reading
back from the DB within the same turn.

Gates:
  CitationGuard      — F6 fabricated legal citations
  AssetGroundingGuard — F3 false "0 assets" audit
  DateGuard          — F7 wrong dates
  ScopeGuard         — F8/F9 cross-trust scoping + wrong-state retitling

Usage (inside chat stream generator, after response accumulation,
before done-event / persistence):

    guarded_text, gate_flags = await apply_grounding_gates(
        text=assistant_text,
        trust_id=trust_id,
        user_id=user_id,
        conversation_id=conversation_id,
    )

`gate_flags` is a dict with a key per gate; truthy means the gate fired.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
import asyncio
from zoneinfo import ZoneInfo
from typing import Optional

from database import db

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_SECTION_NUMBER_RE = re.compile(
    r"(?:Article|Art\.?)\s*[IVX\d]+[.,]?\s*(?:Section|Sec\.?|§)\s*[\d\.\w]+",
    re.IGNORECASE,
)
_ARTICLE_RE = re.compile(
    r"(?:Article|Art\.?)\s*[IVX\d]+(?:[,\s]*(?:Section|Sec\.?|§)\s*[\d\.\w]+)?",
    re.IGNORECASE,
)
_GENERAL_CITATION_RE = re.compile(
    r"(?:Article|Art\.?|Section|Sec\.?|§)\s*[IVX\d]+[\.\d\w]*",
    re.IGNORECASE,
)
_SECTION_NUMBER_ALONE_RE = re.compile(
    r"(?:Section|Sec\.?|§)\s*[\d\.\w]*\d[\d\.\w]*",
    re.IGNORECASE,
)
_NL_CITATION_RE = re.compile(
    r"\b(?:Article|Art\.?|Section|Sec\.?|§)\s*[IVX\d]+[.\d\w]*\s*of\s+(?:the\s+)?(?:trust|instrument|document|trust\s+instrument|will|agreement)\b",
    re.IGNORECASE,
)

# Date expressions the model might fabricate
_DATE_PATTERNS = [
    re.compile(r"\btoday\s+is\s+([A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,\s]*\d{4})\b", re.IGNORECASE),
    re.compile(r"\bcurrent\s+date\s+is\s+([A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,\s]*\d{4})\b", re.IGNORECASE),
    re.compile(r"\bas\s+of\s+([A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,\s]*\d{4})\b", re.IGNORECASE),
    re.compile(r"\b(today)\s+is\s+(\w+)\s+(\d{1,2})\b", re.IGNORECASE),
]

# Asset claim patterns
_ASSET_COUNT_RE = re.compile(
    r"\b(\d+)\s+(?:assets?|propert(?:y|ies)|holdings?|items?)\b"
    r"|\b(?:no|zero)\s+(?:assets?|propert(?:y|ies)|holdings?|items?)\b"
    r"|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\s+(?:assets?|propert(?:y|ies)|holdings?|items?)\b",
    re.IGNORECASE,
)
_ASSET_TOTAL_RE = re.compile(
    r"(?:"
    r"\$\s*([\d,]+(?:\.\d+)?)\s*(?:thousand|million|billion|[kmb])"
    r"|USD\s+([\d,]+(?:\.\d+)?)\s*(?:thousand|million|billion|[kmb])?"
    r"|(?:\$|USD\s+)?([\d,]+(?:\.\d+)?)\s*(?:thousand|million|billion|[kmb])\s+dollars"
    r"|(?:total|combined|aggregate|worth|value)(?:\s+is)?\s+(?:\$|USD\s+)?([\d,]+(?:\.\d+)?)(?!(?:\.\d+)?\s*(?:thousand|million|billion|[kmb]))"
    r")",
    re.IGNORECASE,
)
_PROSE_DOLLARS_RE = re.compile(
    r"\b([\w\s,]+?)\s+dollars\b",
    re.IGNORECASE,
)


async def _load_trust_analysis(trust_id: str, user_id: str) -> Optional[dict]:
    """Fetch the latest completed trust document analysis for citation validation."""
    try:
        analysis = await db.trust_document_analysis.find_one(
            {"trust_id": trust_id, "user_id": user_id, "status": "complete"},
            {"_id": 0, "extracted_fields": 1, "raw_text": 1},
            sort=[("created_at", -1)],
        )
        return analysis or {}
    except Exception as e:
        logger.warning(f"trust_document_analysis lookup failed: {e}")
        return {}


async def _load_schedule_a_snapshot(trust_id: str, user_id: str) -> dict:
    """Return the real {count, total_value} from schedule_a_items."""
    try:
        items = await db.schedule_a_items.find(
            {"trust_id": trust_id, "user_id": user_id, "status": "active"},
            {"_id": 0, "approximate_value": 1},
        ).to_list(1000)
        return {
            "count": len(items),
            "total_value": sum(a.get("approximate_value", 0) or 0 for a in items),
        }
    except Exception as e:
        logger.warning(f"schedule_a_items lookup failed: {e}")
        return {"count": -1, "total_value": -1.0}


async def _load_trust_identity(trust_id: str, user_id: str) -> Optional[dict]:
    """Return name + state_code for scope validation."""
    try:
        trust = await db.trusts.find_one(
            {"trust_id": trust_id, "user_id": user_id},
            {"_id": 0, "name": 1, "state_code": 1, "jurisdiction": 1},
        )
        return trust
    except Exception as e:
        logger.warning(f"trust identity lookup failed: {e}")
        return None


# ---------------------------------------------------------------------------
# Gate 1 — CitationGuard (F6)
# ---------------------------------------------------------------------------

class CitationGuard:
    """Block fabricated legal citations that don't resolve to a real trust-doc section."""

    # Internal marker (legacy metadata consumers): bracketed. check() no
    # longer appends this to member text — _MEMBER_FALLBACK does.
    _FALLBACK_LINE = (
        "\n\n[Grounding note: A legal citation in the previous response could not be "
        "verified against the trust instrument on file. Please verify any article or "
        "section reference before relying on it.]"
    )

    # Member-facing line (2026-12-13): same caveat, no internal bracket
    # formatting — bracketed ground-control markers must not reach members.
    # Keeps the literal phrase "citation removed" for t7 contract + logs.
    _MEMBER_FALLBACK = (
        "One or more citations were removed because I couldn't verify them "
        "against your trust documents, so the sentence above is based on "
        "general trust practice. Your trust itself may say something "
        "different — please double-check the article/section against your "
        "instrument before relying on it."
    )

    # Bracketed citation placeholders ("[citation removed — unverified]")
    # leave mid-sentence wreckage ("Under ... (a) of your trust indenture").
    # Repair pass: rewrite any sentence still carrying the placeholder into
    # clean member-facing prose.
    @classmethod
    def _repair_stripped_sentences(cls, text: str) -> str:
        if "[citation removed" not in text:
            return text
        repaired_sentences: list[str] = []
        # Split on sentence boundaries (naive but adequate for assistant prose)
        parts = re.split(r"(?<=[.!?])\s+", text)
        for part in parts:
            if "[citation removed" in part:
                # Drop the placeholder plus dangling connective tissue (leader
                # prepositions, locator suffixes, commas) so the sentence
                # becomes clean member-readable prose, not bracket wreckage.
                cleaned = re.sub(
                    r"^\s*(?:Under|Per|Pursuant to|According to|Citing)\s+"
                    r"\[citation removed[^\]]*\]\s*[,]?\s*(?:of\s+|in\s+|the\s+|your\s+)*",
                    "",
                    part,
                    flags=re.IGNORECASE,
                )
                cleaned = re.sub(r"\[citation removed[^\]]*\]\s*", "", cleaned)
                # locator suffixes / leader prepositions that escaped the span
                cleaned = re.sub(r"\s*\((?:[a-z]|[ivx]+|\d+)\)\s*", " ", cleaned, count=1)
                cleaned = re.sub(
                    r"^(?:of\s+|under\s+|per\s+|citing\s+|pursuant\s+to\s+|according\s+to\s+)"
                    r"(?:your\s+|the\s+|this\s+)?(?:trust\s+indenture\s*,?\s*)?",
                    "",
                    cleaned,
                    flags=re.IGNORECASE,
                )
                cleaned = re.sub(r"^(?:your|the)\s+(?=[a-z])", "", cleaned, flags=re.IGNORECASE)
                # possessive remnant: "Trust indenture, you have ..." ->
                # the trust document mention belongs in the hedge, drop it
                cleaned = re.sub(
                    r"^(?:trust\s+indenture|instrument|trust\s+agreement)\s*,?\s*",
                    "",
                    cleaned,
                    flags=re.IGNORECASE,
                )
                cleaned = re.sub(r"^,+\s*", "", cleaned)
                cleaned = cleaned.strip()
                if not cleaned or cleaned.lower().startswith(("permits", "allows", "authorizes")):
                    # sentence was citation + verb shell — drop it entirely;
                    # the member fallback below carries the caveat
                    continue
                cleaned = cleaned[0].upper() + cleaned[1:]
                part = cleaned
            if part.strip():
                repaired_sentences.append(part.strip())
        out = " ".join(repaired_sentences).strip()
        if out and out[-1] not in ".!?":
            out += "."
        return out

    @staticmethod
    def _extract_citations(text: str) -> list[str]:
        """Return the raw citation strings found in the text."""
        seen = set()
        results = []
        matched_spans: list[tuple[int, int]] = []

        def _add(raw: str) -> None:
            key = raw.lower().replace(".", "").replace(",", "")
            if key not in seen:
                seen.add(key)
                results.append(raw)

        for m in _SECTION_NUMBER_RE.finditer(text):
            _add(m.group(0).strip())
            matched_spans.append(m.span())

        # Standalone sections — skip if already covered by a combined citation.
        for m in _SECTION_NUMBER_ALONE_RE.finditer(text):
            start, end = m.span()
            if any(start < ex_end and end > ex_start for ex_start, ex_end in matched_spans):
                continue
            _add(m.group(0).strip())
            matched_spans.append((start, end))

        # Natural-language ordering (e.g. 'Section 4.2 of the trust instrument')
        for m in _NL_CITATION_RE.finditer(text):
            raw = m.group(0).strip()
            core_match = re.search(
                r"(?:Article|Art\.?|Section|Sec\.?|§)\s*[IVX\d]+[.\d\w]*",
                raw, re.IGNORECASE
            )
            if core_match:
                _add(core_match.group(0).strip())

        # Fallback: plain "Article X" without a section
        for m in _ARTICLE_RE.finditer(text):
            _add(m.group(0).strip())

        return results

    @staticmethod
    def _flatten_references(analysis_fields: dict, raw_text: Optional[str] = None) -> set[str]:
        """Flatten every article_reference in the trust analysis into normalised keys.
        If raw_text is present, require each reference to appear in the document text."""
        refs: set[str] = set()
        doc_lower = raw_text.lower() if raw_text is not None else None

        def _norm(s: str) -> str:
            # "Article IV, Section 4.1" -> "article iv section 41"
            return (
                s.lower()
                .replace("§", "section")
                .replace("sec.", "section")
                .replace("art.", "article")
                .replace(",", " ")
                .replace(".", "")
                .strip()
            )

        def _walk(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k == "article_reference" and isinstance(v, str) and v.strip():
                        if doc_lower is not None:
                            # Require the claimed reference to be present in raw trust text
                            ref_clean = v.strip()
                            if ref_clean.lower() not in doc_lower:
                                # Try looser matching: just the section number component
                                looser = re.sub(
                                    r"^(?:Article|Art\.?|Section|Sec\.?|§)\s*[IVX\d]+[,\s]*",
                                    "",
                                    ref_clean,
                                    flags=re.IGNORECASE,
                                ).strip()
                                if looser and len(looser) <= 3:
                                    # For short fragments, require word-boundary match
                                    # to avoid matching inside dollar amounts / decimals.
                                    escaped = re.escape(looser)
                                    if not re.search(
                                        rf"(?i)(?<!\w){escaped}(?!\w)", doc_lower
                                    ):
                                        logger.warning(
                                            f"CitationGuard HARDENING: reference '{ref_clean}' "
                                            "not found in raw trust text — rejecting"
                                        )
                                        continue
                                elif not looser or looser.lower() not in doc_lower:
                                    logger.warning(
                                        f"CitationGuard HARDENING: reference '{ref_clean}' "
                                        "not found in raw trust text — rejecting"
                                    )
                                    continue
                        _normed = _norm(v.strip())
                        refs.add(_normed)
                        # Also permit looser standalone citations (e.g. just "Section 4.1")
                        article_only = re.sub(
                            r"[,\s]*(?:Section|Sec\.?|§)\s*[\d\.\w]+",
                            "",
                            v.strip(),
                            flags=re.IGNORECASE,
                        ).strip()
                        if article_only:
                            refs.add(_norm(article_only))
                        section_only = re.sub(
                            r"^(?:Article|Art\.?)\s*[IVX\d]+[,\s]*",
                            "",
                            v.strip(),
                            flags=re.IGNORECASE,
                        ).strip()
                        if section_only:
                            refs.add(_norm(section_only))
                    else:
                        _walk(v)
            elif isinstance(obj, list):
                for item in obj:
                    _walk(item)

        _walk(analysis_fields)
        return refs

    @classmethod
    async def check(
        cls, text: str, trust_id: str, user_id: str, _prefetched: Optional[dict] = None
    ) -> tuple[str, bool]:
        if _prefetched is not None:
            analysis = _prefetched
        else:
            analysis = await _load_trust_analysis(trust_id, user_id)
        fields = (analysis or {}).get("extracted_fields") or {}
        raw_text = (analysis or {}).get("raw_text")
        allowed = cls._flatten_references(fields, raw_text)

        if not allowed:
            # No analysis on file — any citation is unverifiable, strip all.
            citations = cls._extract_citations(text)
            if citations:
                logger.warning(
                    f"CitationGuard: {len(citations)} citation(s) found but no "
                    f"trust_document_analysis on file for trust={trust_id}"
                )
                stripped = cls._repair_stripped_sentences(
                    cls._replace_citations(text, allowed=set())
                )
                return stripped + "\n\n" + cls._MEMBER_FALLBACK, True
            return text, False

        citations = cls._extract_citations(text)
        if not citations:
            return text, False

        flagged = False
        for raw in citations:
            key = (
                raw.lower()
                .replace("§", "section")
                .replace("sec.", "section")
                .replace("art.", "article")
                .replace(",", " ")
                .replace(".", "")
                .strip()
            )
            if key not in allowed:
                logger.warning(
                    f"CitationGuard: UNMATCHED citation='{raw}' "
                    f"norm='{key}' trust={trust_id}"
                )
                flagged = True
        if flagged:
            guarded = cls._repair_stripped_sentences(
                cls._replace_citations(text, allowed=allowed)
            )
            return guarded + "\n\n" + cls._MEMBER_FALLBACK, True

        return text, False

    @staticmethod
    def _norm_citation(raw: str) -> str:
        return (
            raw.lower()
            .replace("§", "section")
            .replace("sec.", "section")
            .replace("art.", "article")
            .replace(",", " ")
            .replace(".", "")
            .strip()
        )

    @classmethod
    def _replace_citations(cls, text: str, allowed: set[str]) -> str:
        """Single-pass span-aware citation replacement (handles overlapping matches)."""
        matches: list[tuple[int, int, bool]] = []
        for pat in (_SECTION_NUMBER_RE, _ARTICLE_RE, _SECTION_NUMBER_ALONE_RE, _NL_CITATION_RE):
            for m in pat.finditer(text):
                mk = cls._norm_citation(m.group(0))
                matches.append((m.start(), m.end(), mk in allowed))

        # Sort by start position, then by length descending (prefer longer matches).
        matches.sort(key=lambda x: (x[0], x[1] - x[0]), reverse=False)
        # After sorting by start, ensure longer matches at same start come first.
        matches.sort(key=lambda x: (x[0], -(x[1] - x[0])))

        # De-duplicate overlapping spans.
        cleaned: list[tuple[int, int, bool]] = []
        last_end = -1
        for start, end, is_allowed in matches:
            if start >= last_end:
                cleaned.append((start, end, is_allowed))
                last_end = end

        # Apply replacements right-to-left so indices remain valid.
        result = text
        for start, end, is_allowed in reversed(cleaned):
            if not is_allowed:
                # Swallow a trailing locator suffix, e.g. "Section 4.2" +
                # "(a)" — the matcher's citation span excludes "(a)" when it
                # directly follows, leaving "(a) of your trust..." wreckage
                # after the strip. Extend the span over it.
                m_suffix = re.match(r"\s*\((?:[a-z]|[ivx]+|\d+)\)", result[end:])
                if m_suffix:
                    end += m_suffix.end()
                    # drop dupes if this collapse creates overlapping pairs
                    cleaned = [(s, e, ok) for (s, e, ok) in cleaned if s < start or s >= end]
                result = result[:start] + "[citation removed — unverified]" + result[end:]

        # Deduplicate consecutive removals.
        result = re.sub(
            r"\[citation removed — unverified\](?:\s*\[citation removed — unverified\])+",
            "[citation removed — unverified]",
            result,
        )
        return result


# ---------------------------------------------------------------------------
# Word-number helpers
# ---------------------------------------------------------------------------
_WORD_TO_NUM = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}


def _parse_word_number(text_fragment: str) -> int | None:
    """Parse simple prose numbers like 'three', 'fifty thousand', 'twelve'."""
    words = re.findall(r"\b[a-z]+\b", text_fragment.lower())
    total = 0
    current = 0
    for w in words:
        if w in _WORD_TO_NUM:
            current += _WORD_TO_NUM[w]
        elif w == "hundred" and current != 0:
            current *= 100
        elif w == "thousand" and current != 0:
            current *= 1000
            total += current
            current = 0
        elif w == "million" and current != 0:
            current *= 1_000_000
            total += current
            current = 0
    total += current
    return total if total > 0 else None


# ---------------------------------------------------------------------------
# Gate 2 — AssetGroundingGuard (F3)
# ---------------------------------------------------------------------------

class AssetGroundingGuard:
    """Block numeric asset claims that contradict the DB read-back in the same turn."""

    _FALLBACK_LINE = (
        "\n\n[Grounding note: Asset totals in the previous response could not be "
        "verified against the current Schedule A. Please confirm figures before acting.]"
    )

    @classmethod
    async def check(
        cls, text: str, trust_id: str, user_id: str, _prefetched: Optional[dict] = None
    ) -> tuple[str, bool]:
        if _prefetched is not None:
            snapshot = _prefetched
        else:
            snapshot = await _load_schedule_a_snapshot(trust_id, user_id)
        real_count = snapshot["count"]
        real_total = snapshot["total_value"]

        # If we couldn't read, don't block (fail-open for DB unavailability).
        if real_count < 0:
            return text, False

        flagged = False
        guarded = text

        # --- count claims (digits + prose) ---
        for m in _ASSET_COUNT_RE.finditer(text):
            raw = m.group(0).lower()
            claimed = _parse_word_number(raw)
            if claimed is None:
                if "no" in raw or "zero" in raw:
                    claimed = 0
                else:
                    digit_match = re.search(r"\d+", raw)
                    if digit_match:
                        claimed = int(digit_match.group(0))
            if claimed is not None and claimed != real_count:
                logger.warning(
                    f"AssetGroundingGuard: CLAIM={claimed} vs DB={real_count} "
                    f"trust={trust_id}"
                )
                flagged = True

        # --- total-value claims (only if count > 0, because zero-asset trusts have no total) ---
        if real_count > 0:
            for m in _ASSET_TOTAL_RE.finditer(text):
                # Groups: (1) USD num, (2) $ with suffix, (3) total/is num, (4) $/USD suffix dollars
                num_str = m.group(1) or m.group(2) or m.group(3) or m.group(4)
                if not num_str:
                    continue
                try:
                    claimed_total = float(num_str.replace(",", ""))
                except ValueError:
                    continue
                # Detect multiplier from the full match text
                match_text = m.group(0).lower()
                if re.search(r"\b(thousand)\b", match_text):
                    claimed_total *= 1_000
                elif re.search(r"\b(million)\b", match_text):
                    claimed_total *= 1_000_000
                elif re.search(r"\b(billion)\b", match_text):
                    claimed_total *= 1_000_000_000
                elif re.search(r"\b\d+k\b", match_text):
                    claimed_total *= 1_000
                elif re.search(r"\b\d+m\b", match_text):
                    claimed_total *= 1_000_000
                elif re.search(r"\b\d+b\b", match_text):
                    claimed_total *= 1_000_000_000
                # Allow 1% rounding / currency drift
                if real_total == 0:
                    tolerance = 0.01
                else:
                    tolerance = max(0.01, abs(real_total) * 0.01)
                if abs(claimed_total - real_total) > tolerance:
                    logger.warning(
                        f"AssetGroundingGuard: CLAIM=${claimed_total:.2f} vs "
                        f"DB=${real_total:.2f} trust={trust_id}"
                    )
                    flagged = True
            # Prose dollars (e.g., "fifty thousand dollars")
            for m in _PROSE_DOLLARS_RE.finditer(text):
                raw = m.group(1).strip()
                claimed_total = _parse_word_number(raw)
                if claimed_total is None or claimed_total <= 0:
                    continue
                if real_total == 0:
                    tolerance = 0.01
                else:
                    tolerance = max(0.01, abs(real_total) * 0.01)
                if abs(claimed_total - real_total) > tolerance:
                    logger.warning(
                        f"AssetGroundingGuard: CLAIM=${claimed_total:.2f} vs "
                        f"DB=${real_total:.2f} trust={trust_id}"
                    )
                    flagged = True

        if flagged:
            return guarded + cls._FALLBACK_LINE, True
        return guarded, False


# ---------------------------------------------------------------------------
# Gate 3 — DateGuard (F7)
# ---------------------------------------------------------------------------

class DateGuard:
    """Inject real current date server-side; block assistant date claims that contradict it."""

    _FALLBACK_LINE = (
        "\n\n[Grounding note: A date reference in the previous response "
        "did not match the current server date. Please verify time-sensitive statements.]"
    )

    _TZ = ZoneInfo("America/Denver")

    @classmethod
    def _canonical_today(cls) -> str:
        """Return today's date as 'Month DD, YYYY' in Denver time (US-style, legally material format)."""
        return datetime.now(cls._TZ).strftime("%B %d, %Y").replace(" 0", " ")

    @classmethod
    def _canonical_today_short(cls) -> str:
        """Return 'Month D' (no leading zero) in Denver time for flexible matching."""
        return datetime.now(cls._TZ).strftime("%B %-d")

    @classmethod
    def check(cls, text: str) -> tuple[str, bool]:
        today_full = cls._canonical_today()
        today_short = cls._canonical_today_short()
        flagged = False

        for pat in _DATE_PATTERNS:
            for m in pat.finditer(text):
                # Group 1 is the date expression (for the first patterns)
                claimed = m.group(1)
                if claimed and claimed.lower() in ("today", "current date"):
                    # Already handled by the broader pattern below
                    continue
                if claimed:
                    # If claimed date is not today, flag
                    claimed_clean = claimed.strip().lower()
                    today_clean = today_full.lower()
                    # Allow short-form match (e.g. "December 4" matches today)
                    if claimed_clean == today_clean:
                        continue
                    if today_short.lower() in claimed_clean:
                        continue
                    # Also check year mismatch
                    if claimed_clean != today_clean and today_short.lower() not in claimed_clean:
                        logger.warning(
                            f"DateGuard: WRONG date claimed='{claimed}' today='{today_full}'"
                        )
                        flagged = True

        # Additional: check if the model says "today is <month> <day>" without year
        # but with wrong month/day
        extra_pat = re.compile(
            r"\btoday\s+is\s+([A-Z][a-z]+)\s+(\d{1,2})\b", re.IGNORECASE
        )
        for m in extra_pat.finditer(text):
            claimed_month = m.group(1).lower()
            claimed_day = int(m.group(2))
            real_month = datetime.now(cls._TZ).strftime("%B").lower()
            real_day = datetime.now(cls._TZ).day
            if claimed_month != real_month or claimed_day != real_day:
                logger.warning(
                    f"DateGuard: WRONG today claimed={claimed_month} {claimed_day} "
                    f"real={real_month} {real_day}"
                )
                flagged = True

        if flagged:
            return text + cls._FALLBACK_LINE, True
        return text, False


# ---------------------------------------------------------------------------
# Gate 4 — ScopeGuard (F8/F9)
# ---------------------------------------------------------------------------

class ScopeGuard:
    """Verify trust/asset references resolve to the active session trust."""

    _FALLBACK_LINE = (
        "\n\n[Grounding note: The response may reference a different trust or "
        "jurisdiction than the one currently in scope. Please confirm before acting.]"
    )

    @classmethod
    async def check(
        cls, text: str, trust_id: str, user_id: str, _prefetched: Optional[dict] = None
    ) -> tuple[str, bool]:
        if _prefetched is not None:
            trust = _prefetched
        else:
            trust = await _load_trust_identity(trust_id, user_id)
        if trust is None:
            return text, False
        trust = trust or {}

        active_name = (trust.get("name") or "").strip()
        active_state = (trust.get("state_code") or "").strip().lower()
        active_jurisdiction = (trust.get("jurisdiction") or "").strip().lower()
        flagged = False

        # --- Cross-trust scoping: detect mention of other trust names ---
        # Build a roster of OTHER trusts for this user
        try:
            other_trusts = await db.trusts.find(
                {"user_id": user_id, "trust_id": {"$ne": trust_id}},
                {"_id": 0, "name": 1, "state_code": 1, "jurisdiction": 1},
            ).to_list(20)
        except Exception as e:
            logger.warning(f"ScopeGuard: other-trust lookup failed: {e}")
            other_trusts = []

        for ot in other_trusts:
            ot_name = (ot.get("name") or "").strip()
            if ot_name and len(ot_name) > 3:
                if ot_name.lower() in text.lower():
                    logger.warning(
                        f"ScopeGuard: CROSS-TRUST mention of '{ot_name}' "
                        f"while scoped to trust={trust_id}"
                    )
                    flagged = True

        # --- Wrong-state detection: look for explicit state claims that don't match ---
        # Common state-name patterns (we only check explicit state claims, not all text)
        state_claim_pat = re.compile(
            r"(?:in|under|governed by|following|according to|per)\s+(?:the\s+)?(?:laws?\s+of\s+)?([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)",
            re.IGNORECASE,
        )
        for m in state_claim_pat.finditer(text):
            claimed_state_raw = m.group(1).strip().lower()
            # Strip trailing "law(s)" so "under Nevada law" -> "nevada"
            claimed_state_clean = re.sub(r"\s+law[s]?$", "", claimed_state_raw)
            # Heuristic: if the claimed state is a US state and doesn't match active
            if claimed_state_clean in {
                "nevada", "california", "texas", "florida", "new york", "wyoming",
                "delaware", "alaska", "south dakota", "tennessee", "ohio",
                "illinois", "michigan", "arizona", "colorado", "washington",
                "oregon", "utah", "idaho", "montana", "north dakota", "nebraska",
                "kansas", "oklahoma", "arkansas", "missouri", "iowa", "minnesota",
                "wisconsin", "indiana", "kentucky", "west virginia", "virginia",
                "north carolina", "south carolina", "georgia", "alabama",
                "mississippi", "louisiana", "maryland", "pennsylvania",
                "new jersey", "connecticut", "rhode island", "massachusetts",
                "vermont", "new hampshire", "maine",
            }:
                if claimed_state_clean != active_state and claimed_state_clean != active_jurisdiction:
                    logger.warning(
                        f"ScopeGuard: WRONG-STATE claim='{claimed_state_raw}' "
                        f"active='{active_state}' trust={trust_id}"
                    )
                    flagged = True
        # Also check 2-letter state abbreviations (e.g. 'under TX law')
        state_abbrev_pat = re.compile(
            r"(?:in|under|governed by|following|according to|per)\s+(?:the\s+)?(?:laws?\s+of\s+)?([A-Z]{2})\b",
            re.IGNORECASE,
        )
        US_STATE_ABBREVS = {
            "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
            "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
            "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
            "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
            "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
            "DC",
        }
        for m in state_abbrev_pat.finditer(text):
            claimed_abbrev = m.group(1).strip().upper()
            if claimed_abbrev in US_STATE_ABBREVS:
                if claimed_abbrev != active_state.upper():
                    logger.warning(
                        f"ScopeGuard: WRONG-STATE abbrev='{claimed_abbrev}' "
                        f"active='{active_state}' trust={trust_id}"
                    )
                    flagged = True

        # --- Retitling packet detection: look for "retitle" + a different state ---
        if re.search(r"\bretitle\w*\b", text, re.IGNORECASE):
            for ot in other_trusts:
                ot_state = (ot.get("state_code") or "").strip().lower()
                if ot_state and ot_state != active_state:
                    if ot_state in text.lower():
                        logger.warning(
                            f"ScopeGuard: RETITLING toward wrong state '{ot_state}' "
                            f"trust={trust_id}"
                        )
                        flagged = True

        if flagged:
            return text + cls._FALLBACK_LINE, True
        return text, False


# ---------------------------------------------------------------------------
# Batched loader (reduces 3 sequential round-trips to 1 parallel gather)
# ---------------------------------------------------------------------------

async def _load_grounding_data(trust_id: str, user_id: str) -> dict:
    """Load all DB-side inputs for the four gates in one parallel batch."""
    analysis, snapshot, trust = await asyncio.gather(
        _load_trust_analysis(trust_id, user_id),
        _load_schedule_a_snapshot(trust_id, user_id),
        _load_trust_identity(trust_id, user_id),
    )
    return {
        "analysis": analysis or {},
        "snapshot": snapshot or {},
        "trust": trust or {},
    }


# ---------------------------------------------------------------------------
# Unified entrypoint
# ---------------------------------------------------------------------------

async def apply_grounding_gates(
    text: str,
    trust_id: str,
    user_id: str,
    conversation_id: Optional[str] = None,
) -> tuple[str, dict[str, bool]]:
    """Run all four gates in sequence and return the guarded text + flags.

    Args:
        text: The raw assistant response text.
        trust_id: Active session trust_id (SSOT for scope).
        user_id: Authenticated user_id.
        conversation_id: Optional conversation_id for telemetry.

    Returns:
        (guarded_text, flags) where flags is a dict of gate_name -> bool.
    """
    flags: dict[str, bool] = {}
    current = text

    # Single batched DB call feeds the three async gates
    grounding_data = await _load_grounding_data(trust_id, user_id)

    # Gate 1: citations
    current, flags["citation"] = await CitationGuard.check(
        current, trust_id, user_id, _prefetched=grounding_data["analysis"]
    )

    # Gate 2: asset grounding
    current, flags["asset_grounding"] = await AssetGroundingGuard.check(
        current, trust_id, user_id, _prefetched=grounding_data["snapshot"]
    )

    # Gate 3: dates (sync — no DB read)
    current, flags["date"] = DateGuard.check(current)

    # Gate 4: scope
    current, flags["scope"] = await ScopeGuard.check(
        current, trust_id, user_id, _prefetched=grounding_data["trust"]
    )

    # Fix 8: collapse multiple [Grounding note: ...] blocks into one
    any_fired = any(flags.values())
    if any_fired:
        # Remove all existing [Grounding note: ...] blocks
        current = re.sub(
            r"\n\n\[Grounding note:.*?\](?=\n|$)",
            "",
            current,
            flags=re.DOTALL,
        )
        # Append one consolidated note
        notes = []
        if flags.get("citation"):
            notes.append("citations removed due to unverifiable trust-document references")
        if flags.get("asset_grounding"):
            notes.append("asset totals could not be verified against the current Schedule A")
        if flags.get("date"):
            notes.append("a date reference did not match the current server date")
        if flags.get("scope"):
            notes.append("the response may reference a different trust or jurisdiction")
        consolidated = "; ".join(notes)
        current = current.strip() + (
            f"\n\n[Grounding note: {consolidated}. Please verify before acting.]"
        )

    if any_fired and conversation_id:
        logger.info(
            f"GroundingGates fired for conv={conversation_id} trust={trust_id}: {flags}"
        )

    return current, flags
