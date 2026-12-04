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

# Date expressions the model might fabricate
_DATE_PATTERNS = [
    re.compile(r"\btoday\s+is\s+([A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,\s]*\d{4})\b", re.IGNORECASE),
    re.compile(r"\bcurrent\s+date\s+is\s+([A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,\s]*\d{4})\b", re.IGNORECASE),
    re.compile(r"\bas\s+of\s+([A-Z][a-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,\s]*\d{4})\b", re.IGNORECASE),
    re.compile(r"\b(today)\s+is\s+(\w+)\s+(\d{1,2})\b", re.IGNORECASE),
]

# Asset claim patterns
_ASSET_COUNT_RE = re.compile(
    r"\b(\d+)\s+asset(?:s)?\b|\bno\s+asset(?:s)?\b|\bzero\s+asset(?:s)?\b",
    re.IGNORECASE,
)
_ASSET_TOTAL_RE = re.compile(
    r"\$\s*([\d,]+(?:\.\d{2})?)\s*(?:total|combined|aggregate)?\b|\b\$\s*([\d,]+(?:\.\d{2})?)\b",
    re.IGNORECASE,
)


async def _load_trust_analysis(trust_id: str, user_id: str) -> Optional[dict]:
    """Fetch the latest completed trust document analysis for citation validation."""
    try:
        analysis = await db.trust_document_analysis.find_one(
            {"trust_id": trust_id, "user_id": user_id, "status": "complete"},
            {"_id": 0, "extracted_fields": 1},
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

    _FALLBACK_LINE = (
        "\n\n[Grounding note: A legal citation in the previous response could not be "
        "verified against the trust instrument on file. Please verify any article or "
        "section reference before relying on it.]"
    )

    @staticmethod
    def _extract_citations(text: str) -> list[str]:
        """Return the raw citation strings found in the text."""
        seen = set()
        results = []
        for m in _SECTION_NUMBER_RE.finditer(text):
            raw = m.group(0).strip()
            key = raw.lower().replace(".", "").replace(",", "")
            if key not in seen:
                seen.add(key)
                results.append(raw)
        # Fallback: also catch plain "Article X" without a section
        for m in _ARTICLE_RE.finditer(text):
            raw = m.group(0).strip()
            key = raw.lower().replace(".", "").replace(",", "")
            if key not in seen:
                seen.add(key)
                results.append(raw)
        return results

    @staticmethod
    def _flatten_references(analysis_fields: dict) -> set[str]:
        """Flatten every article_reference in the trust analysis into normalised keys."""
        refs: set[str] = set()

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
                        refs.add(_norm(v.strip()))
                    else:
                        _walk(v)
            elif isinstance(obj, list):
                for item in obj:
                    _walk(item)

        _walk(analysis_fields)
        return refs

    @classmethod
    async def check(
        cls, text: str, trust_id: str, user_id: str
    ) -> tuple[str, bool]:
        analysis = await _load_trust_analysis(trust_id, user_id)
        fields = (analysis or {}).get("extracted_fields") or {}
        allowed = cls._flatten_references(fields)

        if not allowed:
            # No analysis on file — any citation is unverifiable, strip all.
            citations = cls._extract_citations(text)
            if citations:
                logger.warning(
                    f"CitationGuard: {len(citations)} citation(s) found but no "
                    f"trust_document_analysis on file for trust={trust_id}"
                )
                stripped = _SECTION_NUMBER_RE.sub("[citation removed — unverified]", text)
                stripped = _ARTICLE_RE.sub("[citation removed — unverified]", stripped)
                # Deduplicate consecutive removals
                stripped = re.sub(
                    r"\[citation removed — unverified\](?:\s*\[citation removed — unverified\])+",
                    "[citation removed — unverified]",
                    stripped,
                )
                stripped = stripped + cls._FALLBACK_LINE
                return stripped, True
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
            # Strip the offending citations and append fallback.
            def _repl(m):
                mk = (
                    m.group(0)
                    .lower()
                    .replace("§", "section")
                    .replace("sec.", "section")
                    .replace("art.", "article")
                    .replace(",", " ")
                    .replace(".", "")
                    .strip()
                )
                return "[citation removed — unverified]" if mk not in allowed else m.group(0)

            guarded = _SECTION_NUMBER_RE.sub(_repl, text)
            guarded = _ARTICLE_RE.sub(_repl, guarded)
            guarded = re.sub(
                r"\[citation removed — unverified\](?:\s*\[citation removed — unverified\])+",
                "[citation removed — unverified]",
                guarded,
            )
            return guarded + cls._FALLBACK_LINE, True

        return text, False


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
    async def check(cls, text: str, trust_id: str, user_id: str) -> tuple[str, bool]:
        snapshot = await _load_schedule_a_snapshot(trust_id, user_id)
        real_count = snapshot["count"]
        real_total = snapshot["total_value"]

        # If we couldn't read, don't block (fail-open for DB unavailability).
        if real_count < 0:
            return text, False

        flagged = False
        guarded = text

        # --- count claims ---
        for m in _ASSET_COUNT_RE.finditer(text):
            raw = m.group(0).lower()
            claimed = 0
            if "no" in raw or "zero" in raw:
                claimed = 0
            else:
                digit_match = re.search(r"\d+", raw)
                if digit_match:
                    claimed = int(digit_match.group(0))

            if claimed != real_count:
                logger.warning(
                    f"AssetGroundingGuard: CLAIM={claimed} vs DB={real_count} "
                    f"trust={trust_id}"
                )
                flagged = True

        # --- total-value claims (only if count > 0, because zero-asset trusts have no total) ---
        if real_count > 0:
            for m in _ASSET_TOTAL_RE.finditer(text):
                # Extract the numeric value
                num_str = m.group(1) or m.group(2)
                if not num_str:
                    continue
                try:
                    claimed_total = float(num_str.replace(",", ""))
                except ValueError:
                    continue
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

    @classmethod
    def _canonical_today(cls) -> str:
        """Return today's date as 'Month DD, YYYY' (US-style, legally material format)."""
        return datetime.now(timezone.utc).strftime("%B %d, %Y").replace(" 0", " ")

    @classmethod
    def _canonical_today_short(cls) -> str:
        """Return 'Month D' (no leading zero) for flexible matching."""
        # e.g. "December 4, 2026" -> "December 4"
        return datetime.now(timezone.utc).strftime("%B %-d")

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
            real_month = datetime.now(timezone.utc).strftime("%B").lower()
            real_day = datetime.now(timezone.utc).day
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
        cls, text: str, trust_id: str, user_id: str
    ) -> tuple[str, bool]:
        trust = await _load_trust_identity(trust_id, user_id)
        if not trust:
            return text, False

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

    # Gate 1: citations
    current, flags["citation"] = await CitationGuard.check(current, trust_id, user_id)

    # Gate 2: asset grounding
    current, flags["asset_grounding"] = await AssetGroundingGuard.check(current, trust_id, user_id)

    # Gate 3: dates (sync — no DB read)
    current, flags["date"] = DateGuard.check(current)

    # Gate 4: scope
    current, flags["scope"] = await ScopeGuard.check(current, trust_id, user_id)

    any_fired = any(flags.values())
    if any_fired and conversation_id:
        logger.info(
            f"GroundingGates fired for conv={conversation_id} trust={trust_id}: {flags}"
        )

    return current, flags
