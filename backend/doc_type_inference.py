# Doc-type inference module: 3-tier classifier
# Tier 1: filename/extension + title keywords (free, deterministic)
# Tier 2: content-based classification via ai_haiku (PDF/DOCX/TXT)
# Tier 3: vision-based classification via OpenRouter multimodal (images)
#
# Scaffold for the council doc-recognition pillar (2026-10-29). Used by
# routers/vault.py at upload; the member can change the category afterwards
# (override always wins).

import asyncio
import base64
import json
import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

DOC_CATEGORIES = [
    "trust_instrument",
    "amendment",
    "schedule_a",
    "minutes",
    "tax_return",
    "k1",
    "ein_letter",
    "irs_determination",
    "financial_statement",
    "appraisal",
    "notice",
    "insurance",
    "deed",
    "asset_transfer",
    "bank_statement",
    "legal_opinion",
    "court_order",
    "other",
]

DOC_TYPE_HINTS = [
    # (category, regex patterns over "filename + title", lowercased)
    ("amendment", [r"\bamend", r"\brestat", r"first[- _]?amendment", r"second[- _]?amendment"]),
    ("trust_instrument", [r"trust\s+agreement", r"trust[-_]?agreement", r"declaration\s+of\s+trust", r"trust\s+instrument",
                          r"revocable\s+trust", r"irrevocable\s+trust", r"\btrust\b.*\bdated\b"]),
    ("schedule_a", [r"schedule\s+a"]),
    ("minutes", [r"minutes", r"meeting\s+minutes", r"resolution(s)?\b"]),
    ("tax_return", [r"1041", r"tax\s+return"]),
    ("k1", [r"\bk-?1\b", r"schedule\s+k"]),
    ("ein_letter", [r"\bein\b", r"cp575", r"cp\s?575", r"determination\s+letter.*ein"]),
    ("irs_determination", [r"501\s*\(?c\)?\s*\(?\s*3\s*\)?", r"determination\s+letter"]),
    ("financial_statement", [r"accounting\b", r"financial\s+statement", r"statement\s+of\s+account"]),
    ("appraisal", [r"appraisal", r"\bvaluation\b"]),
    ("notice", [r"\bnotice\b.*beneficiar", r"beneficiar.*\bnotice\b"]),
    ("insurance", [r"insurance\s+policy", r"\brider\b", r"\bpolicy\b"]),
    ("deed", [r"\bdeed\b", r"quitclaim", r"warranty\s+deed"]),
    ("asset_transfer", [r"\btransfer\b", r"\bassignment\b", r"\bbill[-_ ]of[-_ ]sale\b", r"\bconveyance\b", r"\bconvey", r"assignment[-_ ]of[-_ ]personal", r"transfer[-_ ]of[-_ ]personal"]),
    ("bank_statement", [r"bank\s+statement", r"account\s+statement", r"\bstatement\b.*\b(2023|2024|2025|2026)\b"]),
    ("legal_opinion", [r"legal\s+opinion", r"attorney\s+letter", r"counsel\s+letter"]),
    ("court_order", [r"court\s+order", r"\bjudgment\b", r"\bdecree\b"]),
]

EXT_PDF_IMAGE = ("pdf", "png", "jpg", "jpeg", "webp")


# ---------------------------------------------------------------------------
# Tier 1: filename / title regex (free, deterministic)
# ---------------------------------------------------------------------------

def infer_doc_type(file_name: str, title: str = "", content_type: str = "") -> str | None:
    """Return a DOC_CATEGORIES key inferred from the filename + title, or None.

    Deterministic and cheap (regex only, no LLM). Returns None when nothing
    matches confidently enough - the caller keeps the member-chosen category.
    """
    import re

    hay = f"{file_name or ''} {title or ''}".lower()
    if not hay.strip():
        return None
    for category, patterns in DOC_TYPE_HINTS:
        for pat in patterns:
            if re.search(pat, hay):
                return category
    return None


# ---------------------------------------------------------------------------
# Tier 2: content-based classification via ai_haiku
# ---------------------------------------------------------------------------

_CLASSIFICATION_PROMPT = (
    "You are a document classification assistant for a trust office.\n"
    "Analyze the document text and classify it into EXACTLY ONE of the following categories.\n\n"
    "Categories:\n"
    + "\n".join(f"  - {c}" for c in DOC_CATEGORIES)
    + "\n\n"
    "Return ONLY a JSON object with these exact fields:\n"
    '{\n  "category": "one_of_the_above",\n  "confidence": 0.0 to 1.0,\n  "needs_review": true or false,\n  "reason": "short explanation"\n}\n\n'
    "Rules:\n"
    "- Choose the best-fitting category.\n"
    "- asset_transfer = assignments/transfers/conveyances of personal property (equipment, vehicles, containers, IP, membership interests) INTO a trust; bill of sale and transfer instruments belong here.\n"
    "- deed = REAL property conveyance instruments only (land, houses). A transfer of personal property is NOT a deed.\n"
    "- confidence < 0.6 → needs_review must be true.\n"
    "- If the text is unreadable, garbled, or doesn't match any category, return category \"other\", confidence 0.0, needs_review true.\n"
    "- Return ONLY the JSON object, no markdown fences, no commentary.\n"
)


def _fallback_classification(reason: str) -> dict:
    return {
        "category": "other",
        "confidence": 0.0,
        "needs_review": True,
        "reason": reason,
    }


def _parse_classification_response(response: str) -> dict:
    cleaned = response.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned[3:]
    if cleaned.endswith("```"):
        cleaned = cleaned[:-3]
    cleaned = cleaned.strip()

    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError as e:
        # 2026-12-12: truncated-model-output salvage. If the answer was cut
        # mid-JSON (token cap), the leading fields may still be complete and
        # valid. Recover 'category' and 'confidence' when present; mark the
        # doc needs_review ONLY when we couldn't recover a usable category.
        # This keeps a truncated-but-correct classification from collapsing
        # to 'other' (which is what Jeff saw with a clear asset document).
        import re as _re
        cat_m = _re.search(r'"category"\s*:\s*"([a-z_]+)"', cleaned)
        conf_m = _re.search(r'"confidence"\s*:\s*([0-9.]+)', cleaned)
        if cat_m and cat_m.group(1) in DOC_CATEGORIES:
            cat = cat_m.group(1)
            conf = float(conf_m.group(1)) if conf_m else 0.5
            needs_rev = conf < 0.6
            logger.warning(f"Salvaged truncated classification JSON: category={cat}, confidence={conf} (parse error was: {e})")
            return {
                "category": cat,
                "confidence": conf,
                "needs_review": needs_rev,
                "reason": "recovered from truncated model output",
            }
        logger.warning(f"Failed to parse classification JSON: {e} — raw: {response[:200]}")
        return _fallback_classification(f"JSON parse error: {e}")

    category = result.get("category", "other")
    if category not in DOC_CATEGORIES:
        category = "other"

    confidence = result.get("confidence", 0.0)
    try:
        confidence = float(confidence)
    except (ValueError, TypeError):
        confidence = 0.0

    needs_review = result.get("needs_review", confidence < 0.6)
    if confidence < 0.6:
        needs_review = True

    return {
        "category": category,
        "confidence": confidence,
        "needs_review": needs_review,
        "reason": result.get("reason", "no reason provided"),
    }


async def infer_doc_type_from_content(text: str) -> dict:
    """Tier 2: classify document from extracted text using ai_haiku.
    Returns dict with keys: category, confidence, needs_review, reason.
    """
    try:
        from ai_client import ai_haiku
    except ImportError:
        logger.warning("ai_client not available for content classification")
        return _fallback_classification("ai_client unavailable")

    if ai_haiku is None:
        return _fallback_classification("ai_haiku unavailable")

    if not text or not text.strip():
        return _fallback_classification("empty text")

    prompt_text = text[:12000] if len(text) > 12000 else text

    try:
        response = await ai_haiku(
            system_prompt=_CLASSIFICATION_PROMPT,
            user_content=prompt_text,
            # 2026-12-12 (Jeff live-test): 400-token cap truncated the JSON —
            # thinking models (Gemini flash default) spend reasoning tokens
            # inside the completion budget, so the answer JSON got chopped
            # mid-string -> every PDF fell back to 'other'+needs_review.
            # 1500 leaves ample room for reasoning + the ~90-token answer.
            max_tokens=1500,
            temperature=0.2,
        )
    except Exception as e:
        logger.warning(f"ai_haiku call failed for content classification: {e}")
        return _fallback_classification(f"ai_haiku error: {e}")

    return _parse_classification_response(response)


# ---------------------------------------------------------------------------
# Tier 3: vision-based classification via OpenRouter multimodal
# ---------------------------------------------------------------------------

_VISION_CLASSIFICATION_PROMPT = (
    "You are a document classification assistant for a trust office.\n"
    "Look at the image and classify the document into EXACTLY ONE of the following categories.\n\n"
    "Categories:\n"
    + "\n".join(f"  - {c}" for c in DOC_CATEGORIES)
    + "\n\n"
    "Return ONLY a JSON object with these exact fields:\n"
    '{\n  "category": "one_of_the_above",\n  "confidence": 0.0 to 1.0,\n  "needs_review": true or false,\n  "reason": "short explanation"\n}\n\n'
    "Rules:\n"
    "- Choose the best-fitting category based on visible text, layout, and document type.\n"
    "- confidence < 0.6 → needs_review must be true.\n"
    "- If the image is unreadable or doesn't match any category, return category \"other\", confidence 0.0, needs_review true.\n"
    "- Return ONLY the JSON object, no markdown fences, no commentary.\n"
)


def _select_vision_model() -> str:
    """Pick the best vision-capable model from OpenRouter.
    Env OPENROUTER_VISION_MODEL overrides everything.
    Otherwise prefer google/gemini-3.8-flash if its catalog says it accepts image input,
    else fall back to google/gemini-2.5-flash-image.
    """
    env = os.environ.get("OPENROUTER_VISION_MODEL")
    if env:
        return env
    try:
        import urllib.request
        key = os.environ.get("OPENROUTER_API_KEY")
        if key:
            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for m in data.get("data", []):
                if m.get("id") == "google/gemini-3.8-flash":
                    arch = m.get("architecture", {})
                    modalities = arch.get("input_modalities", [])
                    if isinstance(modalities, list) and "image" in modalities:
                        return "google/gemini-3.8-flash"
    except Exception:
        pass
    return "google/gemini-2.5-flash-image"


async def infer_doc_type_from_image(image_bytes: bytes, content_type: str = "image/jpeg") -> dict:
    """Tier 3: classify document image using OpenRouter multimodal.
    Returns dict with keys: category, confidence, needs_review, reason.
    """
    try:
        from openrouter_client import _call_openrouter_vision
    except ImportError:
        logger.warning("openrouter_client not available for vision classification")
        return _fallback_classification("openrouter_client unavailable")

    if not image_bytes:
        return _fallback_classification("empty image")

    model = _select_vision_model()
    b64 = base64.b64encode(image_bytes).decode("utf-8")
    mime = content_type if content_type else "image/jpeg"

    try:
        response = await asyncio.to_thread(
            _call_openrouter_vision,
            model=model,
            system_prompt=_VISION_CLASSIFICATION_PROMPT,
            user_content="Classify this document image.",
            image_b64=b64,
            image_mime=mime,
            max_tokens=400,
            temperature=0.2,
        )
    except Exception as e:
        logger.warning(f"OpenRouter vision call failed: {e}")
        return _fallback_classification(f"vision error: {e}")

    return _parse_classification_response(response)


# ---------------------------------------------------------------------------
# Orchestrator: run the 3 tiers and decide
# ---------------------------------------------------------------------------

TEXT_CONTENT_TYPES = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "text/plain",
}


async def classify_upload(
    file_content: bytes,
    file_name: str,
    title: str,
    content_type: str,
) -> dict:
    """3-tier classification for an uploaded document.

    Returns a dict with keys:
        category, confidence, needs_review, via ('filename'|'content'|'vision'), reason
    """
    tier1 = infer_doc_type(file_name, title, content_type)
    is_text = content_type in TEXT_CONTENT_TYPES
    is_image = content_type.startswith("image/")

    tier2 = None
    if is_text and file_content:
        try:
            from trust_doc_analyzer import extract_text
            text = extract_text(file_content, filename=file_name or "")
        except Exception as e:
            logger.warning(f"extract_text failed during classification: {e}")
            text = None
        if text:
            tier2 = await infer_doc_type_from_content(text)
            if tier2:
                tier2["via"] = "content"

    if is_image and file_content:
        tier2 = await infer_doc_type_from_image(file_content, content_type)
        if tier2:
            tier2["via"] = "vision"

    # --- decision logic ---
    if tier1:
        if tier2 is None:
            return {
                "category": tier1,
                "confidence": 1.0,
                "needs_review": False,
                "via": "filename",
                "reason": "filename match; no content check applicable",
            }
        if tier2.get("category") == tier1:
            return {
                "category": tier1,
                "confidence": max(tier2.get("confidence", 1.0), 1.0),
                "needs_review": False,
                "via": "filename",
                "reason": f"filename and {tier2.get('via', 'content')} agree",
            }
        # tier2 disagrees
        if tier2.get("confidence", 0) >= 0.6 and not tier2.get("needs_review", True):
            return {
                "category": tier2["category"],
                "confidence": tier2["confidence"],
                "needs_review": False,
                "via": tier2.get("via", "content"),
                "reason": tier2.get("reason", "content-based override"),
            }
        return {
            "category": "other",
            "confidence": tier2.get("confidence", 0.0),
            "needs_review": True,
            "via": tier2.get("via", "content"),
            "reason": "tier2 disagreement with low confidence",
        }

    # No tier1 match
    if tier2:
        if tier2.get("confidence", 0) >= 0.6 and not tier2.get("needs_review", True):
            return {
                "category": tier2["category"],
                "confidence": tier2["confidence"],
                "needs_review": False,
                "via": tier2.get("via", "content"),
                "reason": tier2.get("reason", ""),
            }
        return {
            "category": "other",
            "confidence": tier2.get("confidence", 0.0),
            "needs_review": True,
            "via": tier2.get("via", "content"),
            "reason": tier2.get("reason", "low confidence"),
        }

    return {
        "category": "other",
        "confidence": 0.0,
        "needs_review": True,
        "via": None,
        "reason": "no classification signal",
    }
