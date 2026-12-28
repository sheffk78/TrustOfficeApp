"""
Chat Service — Business logic for the Trust Assistant conversational AI

Handles intent classification, trust context assembly, knowledge base lookup,
action routing, and response generation with proper fiduciary guardrails.
"""
import os
import json
import logging
import math
import re
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone, timedelta

from action_registry import (
    ACTION_REGISTRY,
    get_action,
    requires_confirmation,
    get_required_fields,
)
from guided_minutes_chat_integration import dispatch_guided_minutes
from attention import doctrine_hint_for_action, scan_needs_attention, format_attention_summary
from database import db

logger = logging.getLogger(__name__)


def _normalize_trustees(trustees):
    """Normalize trustees field to a comma-joined string.

    Handles both legacy comma-separated strings and new list format.
    """
    if not trustees:
        return ""
    if isinstance(trustees, list):
        return ", ".join(t for t in trustees if t)
    return str(trustees)

# Path to prompt files
PROMPTS_DIR = os.path.join(os.path.dirname(__file__), "prompts")

# Knowledge base directory
KNOWLEDGE_DIR = os.path.join(os.path.dirname(__file__), "knowledge")

# Intent classification prompt
with open(os.path.join(PROMPTS_DIR, "intent_classifier.md"), "r") as f:
    INTENT_CLASSIFIER_PROMPT = f.read()

# Cap on document text injected into the action extractor (2026-12-24). A deed or
# trust instrument is a page or two; 12k chars covers it with room for a long
# legal description without letting a 50-page package blow the extractor's
# 800-token output budget or the model's context.
DOCUMENT_TEXT_LIMIT = 12000

# System prompt — split into core (always), actions (action intents), escalation (fiduciary)
with open(os.path.join(PROMPTS_DIR, "chat_system_core.md"), "r") as f:
    CHAT_SYSTEM_CORE = f.read()

with open(os.path.join(PROMPTS_DIR, "chat_system_actions.md"), "r") as f:
    CHAT_SYSTEM_ACTIONS = f.read()

with open(os.path.join(PROMPTS_DIR, "chat_system_escalation.md"), "r") as f:
    CHAT_SYSTEM_ESCALATION = f.read()

# Practice core (fiduciary frame + event map + capability index + jurisdiction
# guard) — loaded on EVERY intent, not gated on ACTION_INTENTS. A member
# asking "what are my duties as trustee?" (ask_knowledge) needs the fiduciary
# frame exactly as much as one asking for an action card. (P1, 2026-10-23)
with open(os.path.join(PROMPTS_DIR, "chat_system_practice.md"), "r") as f:
    CHAT_SYSTEM_PRACTICE = f.read()

# WingPoint doctrine overlay (2026-10-30) — appended ONLY when the requesting
# trust context grants the "wingpoint" audience. Lazy-loaded + cached (same
# pattern as the split-constitution reads above) so non-WP turns never pay
# for it and the file is read at most once per process.
CHAT_SYSTEM_WINGPOINT: Optional[str] = None


def _wingpoint_doctrine_prompt() -> str:
    global CHAT_SYSTEM_WINGPOINT
    if CHAT_SYSTEM_WINGPOINT is None:
        try:
            with open(os.path.join(PROMPTS_DIR, "chat_system_wingpoint.md"), "r") as f:
                CHAT_SYSTEM_WINGPOINT = f.read()
        except FileNotFoundError:
            CHAT_SYSTEM_WINGPOINT = ""
    return CHAT_SYSTEM_WINGPOINT

# Legacy full prompt kept for backward compatibility (unused in split mode)
with open(os.path.join(PROMPTS_DIR, "chat_system.md"), "r") as f:
    CHAT_SYSTEM_PROMPT = f.read()

# WingPoint course cache for the course-progress brief lines (Phase B #6).
# Filled lazily on the first WP turn; None means "not loaded yet", [] means
# "loaded but unavailable". (lesson_number, title) pairs.
_COURSE_LESSONS: Optional[list] = None

# Action extractor prompt
with open(os.path.join(PROMPTS_DIR, "action_extractor.md"), "r") as f:
    ACTION_EXTRACTOR_PROMPT = f.read()


def get_action_tool_schemas() -> str:
    """
    OpenAI-style function-tool schemas from the shared action layer.
    Injected into the action extractor prompt so the LLM can emit structured
    tool calls for any registered action instead of free-form JSON.
    """
    from action_layer import to_llm_tools
    try:
        return json.dumps(to_llm_tools(), indent=2)
    except Exception as e:
        logger.warning(f"Failed to build action tool schemas: {e}")
        return "[]"


def validate_extracted_action_payload(intent: str, payload: dict) -> dict:
    """
    Validate an extracted action payload against the action layer's schema.
    Accepts either a card type ending in `_preview`, an endpoint type, or a
    registered action-layer action name. Returns {valid: bool, errors: [...], coerced: dict|None}.
    """
    from action_layer import get_action, validate_params, ActionError
    from actions_seed import get_chat_intent_action

    # Normalize card types like `beneficiary_preview` -> endpoint `beneficiary`.
    endpoint_type = intent
    if endpoint_type.endswith("_preview"):
        endpoint_type = endpoint_type[: -len("_preview")]
    action_name = get_chat_intent_action(endpoint_type)
    if not action_name:
        action_name = intent
    act = get_action(action_name)
    if not act:
        return {"valid": False, "errors": [f"Unknown action '{intent}'"], "coerced": None}
    try:
        coerced = validate_params(act, payload or {})
        return {"valid": True, "errors": [], "coerced": coerced}
    except ActionError as e:
        return {"valid": False, "errors": [e.detail], "coerced": None}
    except Exception as e:
        return {"valid": False, "errors": [str(e)], "coerced": None}


# --------------------------------------------------------------------------- #
# Audience-tiered knowledge (WingPoint isolation, 2026-10-30)                  #
# --------------------------------------------------------------------------- #
# Every knowledge file carries (or defaults to) an audience. Retrieval and
# prompt assembly are GATED at the allowlist level: a file is injected into a
# prompt only when its audience is "universal" OR the requesting trust context
# explicitly grants that audience. WingPoint-only material must never be
# reachable through a code path that a non-WingPoint trust can trigger — the
# gate is structural (allowlist intersection), never prompt-instruction-only,
# and it FAILS CLOSED: no audiences context → universal files only.
KNOWN_AUDIENCES = ("universal", "wingpoint")

AUDIENCE_FRONT_MATTER_RE = re.compile(r"^---\s*$", re.MULTILINE)


def _normalize_audiences(value) -> list:
    """Normalize an audiences value to a list of known audience strings.

    Accepts None, a bare string, or a list; drops unknown/empty entries and
    de-duplicates while preserving order.
    """
    if value is None:
        return []
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, (list, tuple, set)):
        raw = list(value)
    else:
        return []
    out: list = []
    for v in raw:
        if not isinstance(v, str):
            continue
        v = v.strip().lower()
        if v in KNOWN_AUDIENCES and v not in out:
            out.append(v)
    return out


def _parse_front_matter(text: str) -> tuple:
    """Parse a light front-matter block from a knowledge markdown file.

    Supported shape (YAML-ish "key: value" lines, no nesting):
        ---
        title: ...
        audiences: wingpoint        # or ['wingpoint', 'universal']
        ---

    Returns (meta_dict, body). Files without front-matter return ({}, text) —
    they default to audience "universal" at the caller.
    """
    if not text.startswith("---"):
        return {}, text
    m = AUDIENCE_FRONT_MATTER_RE.search(text, 3)
    if not m:
        return {}, text
    header = text[3:m.start()]
    body = text[m.end():].lstrip("\n")
    meta: dict = {}
    for line in header.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().lower()
        value = value.strip()
        # Light list support: ['a', 'b'] or [a, b]
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            if inner:
                parsed = [p.strip().strip("'\"") for p in inner.split(",")]
                meta[key] = [p for p in parsed if p]
            else:
                meta[key] = []
        else:
            meta[key] = value.strip("'\"")
    return meta, body


# Cache of audience meta per file stem: {stem: audience_set}
_KNOWLEDGE_AUDIENCE_META: Optional[Dict[str, list]] = None


def _load_knowledge_base() -> Dict[str, str]:
    """Load all knowledge base markdown files into a dict.

    Audience-aware cache (WingPoint isolation, 2026-10-30): files are stored
    in per-audience partitions. A file without front-matter defaults to the
    "universal" audience — identical to the previous behavior. WingPoint-tier
    files live in their own partition so the universal slice is byte-identical
    to the pre-isolation corpus for all existing users.
    """
    universal: Dict[str, str] = {}
    wingpoint: Dict[str, str] = {}
    meta_by_stem: Dict[str, list] = {}
    if os.path.isdir(KNOWLEDGE_DIR):
        for fname in os.listdir(KNOWLEDGE_DIR):
            if not fname.endswith(".md"):
                continue
            path = os.path.join(KNOWLEDGE_DIR, fname)
            try:
                with open(path, "r") as f:
                    full_text = f.read()
            except Exception as e:
                logger.warning(f"Failed to load knowledge file {fname}: {e}")
                continue
            meta, body = _parse_front_matter(full_text)
            audiences = _normalize_audiences(meta.get("audiences"))
            stem = fname.replace(".md", "")
            meta_by_stem[stem] = audiences
            if not audiences:
                # No (or unparsable) front-matter → universal: byte-identical
                # to the legacy behavior for every pre-existing file.
                audiences = ["universal"]
            # Front-matter-stripped body goes into its audience partitions.
            if "universal" in audiences:
                universal[stem] = body
            if "wingpoint" in audiences:
                wingpoint[stem] = body
    global _KNOWLEDGE_AUDIENCE_META
    _KNOWLEDGE_AUDIENCE_META = meta_by_stem
    return {"universal": universal, "wingpoint": wingpoint}


# Audience-partitioned module cache (WingPoint isolation, 2026-10-30).
# The old single dict was identity-blind; this one keys each file to the
# audiences that may see it, so a non-WingPoint assembly can never receive
# a WP-tier file — the partition itself is the gate.
_KNOWLEDGE_BASE_CACHE: Optional[Dict[str, Dict[str, str]]] = None


def get_knowledge_base() -> Dict[str, Dict[str, str]]:
    """Get the audience-partitioned knowledge base, loading from disk if needed.

    Returns {"universal": {stem: body}, "wingpoint": {stem: body}}.
    """
    global _KNOWLEDGE_BASE_CACHE
    if _KNOWLEDGE_BASE_CACHE is None:
        _KNOWLEDGE_BASE_CACHE = _load_knowledge_base()
    return _KNOWLEDGE_BASE_CACHE


def _knowledge_for_audiences(audiences: Optional[list]) -> Dict[str, str]:
    """Return the KB slice a trust with `audiences` may see.

    Positive allowlist (fail closed): no/empty audiences → universal only.
    A tiered file is included ONLY when the caller's audience list contains it.
    """
    kb = get_knowledge_base()
    universal = dict(kb.get("universal", {}))
    granted = set(audiences or [])
    out = dict(universal)
    if "wingpoint" in granted:
        out.update(kb.get("wingpoint", {}))
    return out


# Unified intent classification sets — derived once, used by both
# _format_knowledge_context() and _build_system_prompt(). (MEDIUM-2 fix)
ACTION_INTENTS = {
    "add_asset", "contribute_asset", "update_asset", "log_minutes",
    "create_distribution", "evaluate_distribution", "create_beneficiary",
    "create_class_beneficiary", "remove_class_beneficiary", "update_beneficiary",
    "remove_beneficiary", "send_certificate", "cancel_distribution",
    "upload_document", "setup_compensation", "record_compensation_payment",
    "add_investment", "schedule_task", "add_transaction", "change_settings",
    "create_entity", "review_document", "dismiss_alert", "recommend_action",
    "check_deadlines", "health_check",
    "check_amendment_preconditions", "run_minutes_cadence",
    "log_distribution_minutes",
    "guided_minutes",
    # Member bug reports / complaints (2026-12-20). Not a write to trust records,
    # but it does file a record, so it lives with the action intents rather than
    # the passive read-only ones.
    "report_issue",
    # Trust Funding Preparation v1 (deterministic stage flow)
    "prepare_funding",
    # Wave 2 — Talk to Your Documents (read-only cards)
    "ask_document", "check_compliance", "financial_overview",
    # Wave 4 — Goals 3-5 (read-only cards)
    "change_brief", "deadline_inbox", "weekly_digest",
    # Live metals valuation (2026-12-28, Jeff directive). Read-only: quotes a
    # source-priced estimate; recording it is a separate asset_update.
    "value_metals",
}
ESCALATION_INTENTS = ACTION_INTENTS | {"ask_knowledge", "emergency"}
# SAFE read-only intents: no approval card, no confirmation.
SAFE_INTENTS = {"switch_trust", "ask_knowledge", "manage_preferences", "check_deadlines", "health_check",
                "recommend_action", "review_document", "check_amendment_preconditions",
                "run_minutes_cadence", "whats_needs_attention",
                "ask_document", "check_compliance", "financial_overview",
                "change_brief", "deadline_inbox", "weekly_digest", "report_issue",
                # Live metals valuation: read-only price quote, no trust write.
                "value_metals"}

# --------------------------------------------------------------------------- #
# Retrieval-ranked knowledge slice (P2a, 2026-10-23)
# --------------------------------------------------------------------------- #
# The P1 leftover: `_format_knowledge_context()` used to return a blob whose
# head was always the alphabetically-first relevant file, and the caller
# truncated that blob at 4,500 chars. The text that answered the member's
# question could be cut off simply because a less relevant file sorted
# earlier.
#
# The fix: score every candidate passage against the member's MESSAGE and the
# classified INTENT, then spend the same 4,500-char budget on the top-ranked
# passages. Relevance wins the budget; position does not.

# Char budget for the knowledge slice in the system prompt. Same as the
# blind truncation it replaces, so the prompt budget does not grow.
KNOWLEDGE_SLICE_BUDGET = 4500

# Trust Assistant reply budget (2026-12-19, prod incident: ~2/11 replies came back
# empty/truncated). Both OpenRouter models are REASONING models and reasoning
# tokens count against max_tokens, at a share set by reasoning effort
# (low≈20%, high≈80%; deepseek defaults to "high"). At the old 2000/high that
# left ~400 visible tokens — sometimes zero. We now ask for the LOWEST effort
# and size the budget so reasoning + answer both fit: 4000 → ~800 reasoning,
# ~3200 visible (~2400 words, far more than any chat reply needs). Still a sane
# ceiling: well under both models' output limits and worst-case cost is a few
# cents of output per reply. Intent/action extraction stays on its small budgets.
CHAT_REPLY_MAX_TOKENS = 4000
CHAT_REPLY_REASONING_EFFORT = "low"

# Minimum relevance score for a passage to earn a place in the slice. A
# passage must either match the member's own words or match the intent's
# concepts; a stray word overlap is not enough. This is what keeps an
# off-topic message from filling the prompt with unrelated doctrine.
_RELEVANCE_FLOOR = 6.0

# Topic-rank bonus, decaying by keyword-selection position (2026-12-26).
# Selected topics score 3.0 / 2.0 / 1.0 / 0.5 for rank 0..3+ and are added on top
# of the passage score. Deliberately below the 6.0 relevance floor so the bonus can
# only reorder passages that already qualify — it promotes the file the keyword map
# picked first, it cannot inject an unrelated file.
_TOPIC_RANK_BONUS = (3.0, 2.0, 1.0, 0.5)

# Words that carry no topical signal and would otherwise inflate every
# candidate's score.
_STOPWORDS = frozenset("""
a an and are as at be been being but by can could did do does doing for from
had has have having how i if in into is it its may me might mine my of on or
our ours out over own same shall she should so some such than that the their
theirs them then there these they this those to too under until up us was we
were what when where which while who whom why will with would you your yours
am im dont doesnt didnt isnt arent wasnt werent cant couldnt shouldnt wouldnt
""".split())

# Intent -> the concepts that intent is about. These add to the query so a
# "log_minutes" turn ranks the minutes doctrine, not the tax doctrine.
INTENT_CONCEPTS = {
    "ask_knowledge": [],
    "log_minutes": ("minutes", "resolution", "documentation", "decision"),
    "create_distribution": ("distribution", "hems", "beneficiary", "standard"),
    "evaluate_distribution": ("distribution", "hems", "beneficiary", "standard"),
    "create_beneficiary": ("beneficiary", "notice", "communication"),
    "remove_beneficiary": ("beneficiary", "notice", "communication"),
    "add_asset": ("asset", "schedule", "contribution"),
    "contribute_asset": ("asset", "schedule", "contribution"),
    "add_investment": ("investment", "prudent", "policy"),
    "record_compensation_payment": ("compensation", "trustee"),
    "setup_compensation": ("compensation", "trustee"),
    "check_deadlines": ("deadline", "tax", "calendar", "filing"),
    "check_amendment_preconditions": ("amendment", "amend", "restate", "modify", "trust agreement"),
    "log_distribution_minutes": ("minutes", "distribution", "documentation", "record"),
    "run_minutes_cadence": ("minutes", "cadence", "annual", "quarterly", "meeting"),
    "health_check": ("score", "risk", "defensib"),
    "review_document": ("document", "review", "vault"),
    "upload_document": ("document", "vault"),
    "emergency": ("crisis", "escalation", "urgent"),
    "whats_needs_attention": ("attention", "scan", "missing", "catch up"),
    "change_brief": ("change", "brief", "changed", "recent changes", "what changed", "update", "new"),
    "deadline_inbox": ("deadline", "inbox", "upcoming", "due", "calendar", "filing", "what is due"),
    "weekly_digest": ("weekly", "digest", "this week", "week summary", "report", "summary"),
}


def _stem(word: str) -> str:
    """A light suffix stripper.

    Not a full Porter stemmer (no dependency needed), but enough that
    "accounting"/"accountings"/"accounted" collapse to one term, and
    "distributions"/"distribution" do too. Without this, a question about
    "trustee accounting" cannot match a section titled "Annual
    Accountings", and the ranking silently misses the right passage.
    """
    w = word
    for suffix, repl in (
        ("ies", "y"),
        ("sses", "ss"),
        ("ing", ""),
        ("edly", ""),
        ("ed", ""),
        ("es", ""),
        ("s", ""),
    ):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[: len(w) - len(suffix)] + repl
            break
    return w


def _content_tokens(text: str) -> list:
    """Lowercase word tokens with stopwords removed, lightly stemmed."""
    words = re.findall(r"[a-z][a-z0-9'-]{2,}", (text or "").lower())
    return [_stem(w) for w in words if w not in _STOPWORDS]


def _split_kb_passages(content: str) -> list:
    """Split a knowledge file into (heading, text) passages.

    Splits on "## " and "### " headings, keeping the heading text in the
    passage body (so the excerpt is self-describing) but returning the
    heading separately for scoring.
    """
    if not content:
        return []
    matches = list(re.finditer(r"(?m)^(#{2,3})\s+(.+?)\s*$", content))
    if not matches:
        return [("", content.strip())]
    out = []
    pre = content[: matches[0].start()].strip()
    if pre:
        out.append(("", pre))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        body = content[m.start(): end].strip()
        if body:
            out.append((m.group(2).strip(), body))
    return out


# Cache of term -> number of knowledge passages containing it. Used to
# weight a match by how SELECTIVE the term is. Built lazily once per KB.
_TERM_DF_CACHE: dict = {}
_TERM_IDF_CACHE: dict = {}
_TOTAL_PASSAGES = 0


def _term_document_frequency(term: str) -> int:
    """How many knowledge passages contain `term` (0 if the KB is not loaded)."""
    if not _TERM_DF_CACHE:
        kb = get_knowledge_base()
        counts: dict = {}
        total_passage_count = 0
        # ALL partitions feed the IDF statistics so a WP-tier passage ranks
        # on the same scale when it is legitimately granted, but the SLICE
        # gating in _knowledge_for_audiences is what controls reachability.
        for partition in kb.values():
            for content in partition.values():
                for _, text in _split_kb_passages(content):
                    total_passage_count += 1
                    for t in set(_content_tokens(text)):
                        counts[t] = counts.get(t, 0) + 1
        _TERM_DF_CACHE.update(counts)
        global _TOTAL_PASSAGES
        _TOTAL_PASSAGES = max(1, total_passage_count)
        _TERM_IDF_CACHE.update(
            {
                t: math.log((_TOTAL_PASSAGES + 1) / (c + 0.5))
                for t, c in counts.items()
            }
        )
    return _TERM_DF_CACHE.get(term, 0)


def _term_idf(term: str) -> float:
    """Inverse document frequency for a term in the knowledge corpus.

    A term that appears in nearly every passage contributes almost nothing;
    a term that appears in one passage contributes a lot. This is what makes
    the ranking follow the QUESTION rather than the frequency of common
    words like "trustee".
    """
    if not _TERM_IDF_CACHE:
        _term_document_frequency(term)  # populates both caches
    return _TERM_IDF_CACHE.get(term, 0.0)


def _passage_index(kb: Dict[str, str]) -> Dict[str, list]:
    """Flat-topic passage index: topic -> [(heading, text, token_set)].

    Building the ranked slice used to re-split every KB file and re-tokenize
    every passage on EVERY turn (profiler 2026-10-30: 3,161 tokenizations +
    978 passage scores per knowledge question, ~90ms, all repeated although
    the corpus is static). The index computes those once per corpus state.

    `kb` here is the FLAT {topic: content} dict `_ranked_knowledge_slice`
    already operates on (the merged, audience-filtered view). The cache key
    is the corpus identity: topic count + per-topic content hash, so a
    corpus swap (deploy, re-ingest, invalidation) — including an
    audience-grant change that adds or removes tiered topics — rebuilds
    once, and stale text can never shadow new corpus content.
    """
    global _PASSAGE_INDEX_CACHE
    fingerprint = (len(kb), tuple(sorted((t, hash(c)) for t, c in kb.items() if c)))

    cached = _PASSAGE_INDEX_CACHE
    if cached and cached.get("fingerprint") == fingerprint:
        return cached["index"]

    index: Dict[str, list] = {}
    for topic, content in kb.items():
        if not content or topic in index:
            continue
        entry = []
        for heading, text in _split_kb_passages(content):
            entry.append((heading, text, frozenset(_content_tokens(text))))
        index[topic] = entry

    _PASSAGE_INDEX_CACHE = {"fingerprint": fingerprint, "index": index}
    return index


def _index_body_tokens(index: Dict[str, list], topic: str, content: str) -> set:
    """Whole-body token set for a topic, from (or folded into) the index."""
    entry = index.get(topic)
    if entry is not None:
        body = set()
        for _h, _t, ptoks in entry:
            body |= ptoks
        return body
    # Topic absent from the index (e.g. injected after index build): fall
    # back to computing it, without caching, so behavior matches legacy.
    return set(_content_tokens(content))


_PASSAGE_INDEX_CACHE: Optional[dict] = None


def _score_passage(
    message_tokens: set,
    intent_tokens: set,
    topic: str,
    heading: str,
    text: str,
    passage_tokens: Optional[frozenset] = None,
    pinned: bool = False,
) -> float:
    """Score a passage's relevance to the member's message and intent.

    The score is deliberately simple and explainable:
      - how many of the member's own content words appear in the passage
      - how many appear in the passage's heading (a heading match means the
        passage is ABOUT the question, not merely adjacent to it)
      - how many intent concepts appear (so a minutes turn prefers minutes)
      - how many appear in the file name (the file name is how the corpus is
        organized, so it is a strong prior)
    """
    # PASSAGE INDEX (2026-10-30 efficiency): callers with a prebuilt index
    # pass `passage_tokens`; recompute only when absent (legacy callers).
    ptoks = passage_tokens if passage_tokens is not None else frozenset(
        _content_tokens(text)
    )
    heading_tokens = set(_content_tokens(f"{topic} {heading}"))
    topic_tokens = set(_content_tokens(topic))

    msg_hits = message_tokens & ptoks
    msg_heading_hits = message_tokens & heading_tokens
    intent_hits = intent_tokens & (ptoks | heading_tokens)
    topic_hits = message_tokens & topic_tokens

    # IDF WEIGHTING: the word that carries the question ("accounting",
    # "successor") is more diagnostic than the common words around it
    # ("trustee", "how", "often"). Every matched message term is weighted
    # by how SELECTIVE it is across the corpus: a term that appears in one
    # passage is worth far more than a term in fifty.
    #
    # This is what makes the ranking about the question rather than about
    # how many times a common word happens to appear.
    weighted_msg = 0.0
    weighted_heading = 0.0
    for term in message_tokens & set(ptoks):
        weighted_msg += _term_idf(term)
    for term in message_tokens & heading_tokens:
        weighted_heading += _term_idf(term)
    weighted_topic = sum(_term_idf(t) for t in topic_hits)
    weighted_intent = sum(
        _term_idf(t) for t in intent_tokens & (set(ptoks) | heading_tokens)
    )

    if not msg_hits and not intent_hits and not topic_hits:
        return 0.0
    # Heading and topic-name matches weigh more than a passing mention in
    # the body: they mean the passage is the answer, not a neighbour.
    score = (
        1.0 * weighted_msg
        + 2.0 * weighted_heading
        + 0.5 * weighted_intent
        + 1.5 * weighted_topic
    )
    # A PINNED topic was chosen by the hand-coded keyword map, so it is a
    # relevant file by construction. It gets a floor so it cannot be
    # out-ranked by an incidental mention elsewhere, but it does not get to
    # skip the ranking: a pinned file still has to match the question to
    # take a slot.
    if pinned:
        score += 2.0
    return score


def _ranked_knowledge_slice(
    user_message: str,
    intent: str,
    kb: Dict[str, str],
    selected: list,
    budget: int = KNOWLEDGE_SLICE_BUDGET,
) -> str:
    """Build the KB slice by relevance instead of by file position.

    Returns "" when nothing scores (so the caller falls back to the previous
    behaviour rather than injecting an empty slice).
    """
    if not kb:
        return ""
    message_tokens = set(_content_tokens(user_message))
    if not message_tokens:
        # Nothing topical to rank against. A greeting must not fill the
        # prompt with arbitrary knowledge.
        return ""
    intent_tokens = set()
    for concept in INTENT_CONCEPTS.get(intent, ()):
        intent_tokens.update(_content_tokens(concept))
    # The intent name itself is a signal too.
    intent_tokens.update(_content_tokens(intent.replace("_", " ")))

    candidates = []
    # Candidate files: the keyword-selected topics, plus every file whose
    # name matches the message, so a topical file that the hand-coded
    # keyword map missed can still win on relevance.
    # PASSAGE INDEX (2026-10-30 efficiency pass): splitting every KB file
    # and tokenizing every passage per turn cost the profiler ~90ms and
    # 3,161 tokenizations on ONE knowledge question, all repeated for every
    # turn although the corpus is static between turns. The index caches
    # (topic -> [(heading, text, passage_token_set)]) per corpus state; the
    # fingerprint rides the KB object so a corpus swap rebuilds once.
    index = _passage_index(kb)
    topics = list(dict.fromkeys(list(selected) + sorted(kb.keys())))
    # TOPIC-RANK BONUS (2026-12-26): `pinned` used to be a flat +2.0 for every
    # keyword-selected topic, which erased the ordering the keyword map worked out.
    # Measured: "What must exist for a settlor to create a trust under the Uniform
    # Trust Code?" selected 24-utc-01 first (it matched four phrases), but
    # 18-state-compliance-utah and 24-utc-05 both carried the same +2.0 and outranked
    # it on passage adjacency, so source_top2 failed with the right document present.
    # A topic that matched several specific phrases of THIS question is a stronger
    # statement of intent than one passage happening to share tokens, so let the
    # keyword rank break the tie for the leading slots. Bounded and decaying: it
    # nudges the top of the list, it does not let a weak keyword entry bury a
    # strongly-matching passage further down.
    _rank_bonus = {t: _TOPIC_RANK_BONUS[min(i, len(_TOPIC_RANK_BONUS) - 1)]
                   for i, t in enumerate(selected)}
    # PREFIX NORMALIZATION (2026-12-27): callers pass `selected` as bare stems
    # (from topic_keywords), but for WingPoint grants the kb keys are
    # `wingpoint/<stem>`. The membership test below and the rank bonus both
    # compared a bare stem against prefixed keys, so a keyword-selected
    # WingPoint file was never treated as pinned: it lost the selection bonus
    # AND could be skipped entirely by the body-token gate. Normalize both
    # directions so selection means the same thing in either partition.
    def _bare(topic: str) -> str:
        return topic.split("/", 1)[-1] if "/" in topic else topic

    _selected_bare = {_bare(t) for t in selected}
    _rank_bonus_bare = {_bare(t): _TOPIC_RANK_BONUS[min(i, len(_TOPIC_RANK_BONUS) - 1)]
                        for i, t in enumerate(selected)}
    for topic in topics:
        content = kb.get(topic)
        if not content:
            continue
        topic_tokens = set(_content_tokens(topic))
        _entry = index.get(topic)
        _is_selected = _bare(topic) in _selected_bare
        if topic_tokens and not (message_tokens & topic_tokens) and not _is_selected:
            # Not keyword-selected and its name says nothing about the
            # question. Still worth scanning when the BODY matches the
            # question: a file named "06-state-compliance" is the right
            # answer to "how often must I account?" even though its name
            # does not contain the word. The index carries each file's
            # whole-body token set so this check costs one set intersection.
            body_tokens = _index_body_tokens(index, topic, content)
            if not (message_tokens & body_tokens) and not (intent_tokens & body_tokens):
                continue
        pinned = _is_selected
        for heading, text, _ptokens in (_entry or []):
            score = _score_passage(
                message_tokens, intent_tokens, topic, heading, text,
                passage_tokens=_ptokens, pinned=pinned,
            )
            score += _rank_bonus_bare.get(_bare(topic), 0.0)
            if score < _RELEVANCE_FLOOR:
                continue
            candidates.append((score, topic, heading, text))

    if not candidates:
        return ""

    # Highest score first; ties broken by topic name for determinism. When an
    # audience-tiered corpus is in play, granted (e.g. `wingpoint/`-prefixed)
    # topics tie-break FIRST so the members' granted doctrine outranks
    # incidental universal matches on equal score.
    def _tie_break(c):
        topic = c[1]
        tier_rank = 0 if topic.startswith("wingpoint/") else 1
        return (c[0], tier_rank, topic)

    candidates.sort(key=_tie_break, reverse=True)

    parts = []
    used = 0
    per_topic: dict = {}
    # FAMILY CAP (2026-10-30, golden-eval finding): the 50 state-compliance
    # files are one template with state-specific deltas, and their shared
    # boilerplate sections score nearly identically — without a family cap
    # they flood the whole 4,500-char budget on generic doctrine questions
    # (e.g. "requirements to create a valid trust" retrieved 8× the same
    # state-file section and crowded out 24-utc-01, the file that actually
    # answers it). The beneficiary-communication template copies are the same
    # pattern. A question that names a specific state is unaffected: its
    # keyword-selected (pinned) topic still ranks with the +2.0 pinned bonus.
    # Cap is 1: on a generic question even ONE boilerplate excerpt adds little
    # beyond the doctrinal file that outranks it; the family's real answers
    # surface only when the member names their state (cap waived).
    _FAMILY_RE = re.compile(r"^(18-state-compliance-.+|31-trustee-101-beneficiary-communication-templates-\d+)$")
    _FAMILY_RE_STATE_NAMED = re.compile(r"\b(alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|montana|nebraska|nevada|new\s+hampshire|new\s+jersey|new\s+mexico|new\s+york|north\s+carolina|north\s+dakota|ohio|oklahoma|oregon|pennsylvania|rhode\s+island|south\s+carolina|south\s+dakota|tennessee|texas|utah|vermont|virginia|washington|west\s+virginia|wisconsin|wyoming)\b")
    _family_cap_waived = bool(_FAMILY_RE_STATE_NAMED.search((user_message or "").lower()))
    per_family: dict = {}
    for score, topic, heading, text in candidates:
        if used >= budget:
            break
        # Keep the slice from being 20 excerpts of the same file: allow at
        # most 3 passages per file before moving on.
        # Raised 2 -> 3 on 2026-12-26. At 2, the canonical doctrine files were
        # truncated before reaching the section that answers the question:
        # 24-utc-05, 24-utc-07, 24-utc-08, 22-quarterly-review-guide and
        # 17-spendthrift-trust all ranked #1 while their graded key fact sat just
        # past the second excerpt. Measured: 26/40 -> 28/40 (65% -> 70%). Cap 4
        # measured identical to cap 3, so 3 is the plateau — no reason to spend
        # more of the budget on repetition.
        if per_topic.get(topic, 0) >= 3:
            continue
        # ...and at most 2 passages per template family (state files, comm
        # template copies), so 50 near-identical boilerplates can't crowd
        # out the single file that actually answers the question. The 50
        # state files are ONE template: the family key is the template
        # prefix ("18-state-compliance"), NOT rsplit("-", 1) — that split
        # turned "north-carolina" into family "…-north" and let California,
        # North Carolina, Rhode Island and South Carolina pass as four
        # distinct families on exactly the generic questions this cap
        # exists to stop. A member naming their state still gets the file
        # via the waiver.
        if not _family_cap_waived and _FAMILY_RE.match(topic):
            family = (
                "18-state-compliance"
                if topic.startswith("18-state-compliance-")
                else "31-comm-templates"
            )
            if per_family.get(family, 0) >= 1:
                continue
            per_family[family] = per_family.get(family, 0) + 1
        block = f"### {topic}"
        if heading:
            block += f" — {heading}"
        block += f"\n{text}"
        if used + len(block) > budget:
            remaining = budget - used
            if remaining <= 200:
                break
            block = block[:remaining].rstrip() + "…"
        parts.append(block)
        used += len(block)
        per_topic[topic] = per_topic.get(topic, 0) + 1
    if not parts:
        return ""
    return "\n\n".join(parts)


def _format_knowledge_context(
    user_message: str = "",
    intent: str = "",
    audiences: Optional[list] = None,
) -> str:
    """Format relevant knowledge base entries into a single context string.

    AUDIENCE GATE (WingPoint isolation, 2026-10-30): `audiences` is the
    allowlist granted by the requesting trust context. Only UNIVERSAL files
    — plus files whose audience is explicitly granted — can enter the slice.
    Empty/None audiences → universal only, byte-identical to the legacy
    behavior for every existing (non-WingPoint) user. Fail closed.

    The Trust Assistant's product/workflow files are long. If we blindly append
    every file and then truncate the combined context, the newer workflow guide
    can be pushed out of the prompt by unrelated foundational files. Keep the
    feature and workflow guides pinned (for action intents), then add the most
    relevant topical files. For knowledge/chat intents, skip product files to
    save tokens and avoid drowning out trust-type knowledge.
    """
    kb = _knowledge_for_audiences(audiences)
    if not kb:
        return "No curated knowledge base entries available."

    query = f"{intent} {user_message}".lower()

    # Product files are only pinned for action-oriented intents. For knowledge
    # questions and casual chat, they waste ~9K chars of context and crowd out
    # the trust-type knowledge the user actually needs.
    # Uses the module-level ACTION_INTENTS set (unified with _build_system_prompt).
    if intent in ACTION_INTENTS:
        pinned_topics = ["15-trustoffice-scenarios", "14-trustoffice-page-playbooks", "13-trustoffice-workflows", "12-trustoffice-features"]
    else:
        pinned_topics = []

    topic_keywords = {
        "16-minutes-types-and-templates": ["minutes", "meeting", "create minutes", "draft minutes", "initial minutes", "first meeting", "trustee meeting", "document a", "resolution", "annual review", "quarterly", "template", "minute template", "minute templates", "template types", "types of minutes"],
        "07-distributions": ["distribution", "distribute", "beneficiary payment", "hems", "pay beneficiary"],
        "05-trust-minutes": ["minutes", "meeting", "decision", "resolution", "document a decision"],
        "09-guided-minutes": ["draft minutes", "guided minutes", "meeting template"],
        "04-schedule-a-assets": ["asset", "schedule a", "property", "deed", "account", "inventory"],
        "02-1041-tax-returns": ["1041", "tax", "k-1", "irs", "filing", "ein"],
        "06-state-compliance": ["state", "compliance", "jurisdiction", "law"],
        "08-defensibility-score": ["score", "defensibility", "trust health", "dashboard", "risk", "alert"],
        "10-getting-started": ["start", "onboarding", "first", "setup", "new trustee"],
        "11-video-library": ["video", "lesson", "course", "trustee 101"],
        "03-trustee-duties": ["duty", "fiduciary", "trustee", "responsibility"],
        "01-hems-standard": ["hems", "health", "education", "maintenance", "support"],
        # --- Trust type knowledge (17-* series) ---
        "17-revocable-living-trust": ["revocable", "living trust", "revocable living", "probate", "inter vivos", "grantor trust", "revocable trust"],
        "17-irrevocable-life-insurance-trust": ["ilit", "life insurance trust", "irrevocable life insurance", "crummey", "insurance trust", "policy proceeds", "gift tax annual exclusion", "notice of withdrawal"],
        "17-dynasty-trust": ["dynasty", "perpetuity", "generation-skipping", "gst exemption", "dynasty trust", "multi-generational", "perpetual trust"],
        "17-charitable-remainder-trust": ["charitable remainder", "crt", "charitable trust", "remainder beneficiary", "5% payout", "annuity trust", "unitrust", "charitable remainder annuity", "charitable remainder unitrust"],
        "17-charitable-lead-trust": ["charitable lead", "clt", "charitable lead annuity", "charitable lead unitrust", "income to charity", "remainder to family"],
        "17-special-needs-trust": ["special needs", "supplemental needs", "ssi", "medicaid", "disability trust", "third-party special needs", "first-party special needs", "payback", "able account", "d4a", "sole benefit"],
        "17-spendthrift-trust": ["spendthrift", "creditor protection", "spendthrift clause", "alienation", "voluntary alienation", "involuntary alienation"],
        "17-asset-protection-trust": ["asset protection", "dapt", "fapt", "domestic asset protection", "foreign asset protection", "self-settled spendthrift", "alaska trust", "nevada trust", "south dakota trust", "fraudulent transfer"],
        "17-blind-trust": ["blind trust", "conflict of interest", "blind trust", "independent trustee", "political trust", "ethics trust"],
        "17-land-trust": ["land trust", "illinois land trust", "florida land trust", "property anonymity", "beneficial interest", "title by trustee"],
        "17-qtip-trust": ["qtip", "qualified terminal interest", "marital deduction", "surviving spouse income", "terminal interest", "qtip election", "estate tax return", "form 706"],
        "17-generation-skipping-trust": ["generation-skipping", "gst", "skip-generation", "gst tax", "gst exemption", "form 709", "grandchildren trust", "generation skipping transfer"],
        "17-bypass-trust": ["bypass trust", "credit shelter", "a-b trust", "exemption trust", "family trust", "portability", "applicable exemption amount", "bypass", "credit shelter trust"],
        "17-grat": ["grat", "grantor retained annuity", "annuity trust", "zeroed-out grat", "estate freeze", "irc 2701", "grantor retained annuity trust"],
        "17-qualified-personal-residence-trust": ["qprt", "qualified personal residence", "personal residence trust", "retained right to occupy", "home to trust", "residence trust", "irc 2702"],
        "17-testamentary-trust": ["testamentary", "will trust", "death trust", "probate trust", "testamentary trust"],
        "17-totten-trust": ["totten", "bank account trust", "payable on death", "pod account", "totten trust"],
        "17-marital-deduction-trust": ["marital deduction", "marital trust", "marital share", "spousal trust", "marital deduction trust", "unlimited marital deduction"],
        "17-minors-trust": ["minor's trust", "2503(c)", "minors trust", "gift to minor", "custodial trust", "child trust"],
        "17-irrevocable-trust-general": ["irrevocable", "irrevocable trust", "irrevocable general", "non-grantor trust", "irrevocable structure"],
        # --- State-specific compliance (18-* series) ---
        "18-state-compliance-california": ["california", "ca compliance", "ca tax", "ca probate", "ca trust", "probate code 16061"],
        "18-state-compliance-texas": ["texas", "tx compliance", "tx trust", "texas trust", "franchise tax"],
        "18-state-compliance-florida": ["florida", "fl compliance", "fl trust", "florida trust code", "florida trust"],
        "18-state-compliance-new-york": ["new york", "ny compliance", "ny trust", "ny tax", "it-205", "ny estate tax"],
        "18-state-compliance-illinois": ["illinois", "il compliance", "il trust", "il-1041", "illinois probate"],
        "18-state-compliance-nevada": ["nevada", "nv compliance", "nv trust", "nevada trust", "nv perpetuity"],
        "18-state-compliance-south-dakota": ["south dakota", "sd compliance", "sd trust", "south dakota trust", "sd perpetuity"],
        "18-state-compliance-delaware": ["delaware", "de compliance", "de trust", "delaware trust", "chancery", "de perpetuity"],
        "18-state-compliance-arizona": ["arizona", "az compliance", "az trust", "arizona trust"],
        "18-state-compliance-washington": ["washington", "wa compliance", "wa trust", "washington trust", "wa estate tax"],
        # --- State-specific compliance: Phase B expansion (40 additional states) ---
        "18-state-compliance-alabama": ["alabama", "al compliance", "al trust", "alabama trust code", "form 41"],
        "18-state-compliance-alaska": ["alaska", "ak compliance", "ak trust", "alaska trust", "alaska asset protection"],
        "18-state-compliance-arkansas": ["arkansas", "ar compliance", "ar trust", "arkansas trust code", "form ar1002f"],
        "18-state-compliance-colorado": ["colorado", "co compliance", "co trust", "colorado trust", "form 105"],
        "18-state-compliance-connecticut": ["connecticut", "ct compliance", "ct trust", "connecticut trust", "form ct-1041"],
        "18-state-compliance-georgia": ["georgia", "ga compliance", "ga trust", "georgia trust", "form 501"],
        "18-state-compliance-hawaii": ["hawaii", "hi compliance", "hi trust", "hawaii trust", "form n-40"],
        "18-state-compliance-idaho": ["idaho", "id compliance", "id trust", "idaho trust", "form 66"],
        "18-state-compliance-indiana": ["indiana", "indiana compliance", "indiana trust", "form it-41"],
        "18-state-compliance-iowa": ["iowa", "ia compliance", "ia trust", "iowa trust", "form ia 1041"],
        "18-state-compliance-kansas": ["kansas", "ks compliance", "ks trust", "kansas trust", "ksa 58a"],
        "18-state-compliance-kentucky": ["kentucky", "ky compliance", "ky trust", "kentucky trust", "form 741"],
        "18-state-compliance-louisiana": ["louisiana", "la compliance", "la trust", "louisiana trust code", "form it-541"],
        "18-state-compliance-maine": ["maine", "maine trust", "maine compliance", "form 1041me", "18-b"],
        "18-state-compliance-maryland": ["maryland", "md compliance", "md trust", "maryland trust act", "form 504"],
        "18-state-compliance-massachusetts": ["massachusetts", "ma compliance", "ma trust", "massachusetts trust", "mgl 203e"],
        "18-state-compliance-michigan": ["michigan", "mi compliance", "mi trust", "michigan trust code", "form mi-1041"],
        "18-state-compliance-minnesota": ["minnesota", "mn compliance", "mn trust", "minnesota trust", "form m2"],
        "18-state-compliance-mississippi": ["mississippi", "ms compliance", "ms trust", "mississippi trust", "form 81-100"],
        "18-state-compliance-missouri": ["missouri", "mo compliance", "mo trust", "missouri trust", "form mo-1041"],
        "18-state-compliance-montana": ["montana", "mt compliance", "mt trust", "montana trust", "montana asset protection"],
        "18-state-compliance-nebraska": ["nebraska", "ne compliance", "nebraska trust", "form 1041n"],
        "18-state-compliance-new-hampshire": ["new hampshire", "nh compliance", "nh trust", "new hampshire trust", "nh perpetuity"],
        "18-state-compliance-new-jersey": ["new jersey", "nj compliance", "nj trust", "new jersey trust", "nj inheritance tax"],
        "18-state-compliance-new-mexico": ["new mexico", "nm compliance", "nm trust", "new mexico trust", "form fid-1"],
        "18-state-compliance-north-carolina": ["north carolina", "nc compliance", "nc trust", "north carolina trust", "form d-407"],
        "18-state-compliance-north-dakota": ["north dakota", "nd compliance", "nd trust", "north dakota trust"],
        "18-state-compliance-ohio": ["ohio", "oh compliance", "oh trust", "ohio trust code", "form it 1041"],
        "18-state-compliance-oklahoma": ["oklahoma", "oklahoma trust", "oklahoma compliance", "oklahoma trust code", "form 513"],
        "18-state-compliance-oregon": ["oregon", "oregon trust", "oregon compliance", "form or-41", "ors 130"],
        "18-state-compliance-pennsylvania": ["pennsylvania", "pa compliance", "pa trust", "pennsylvania trust", "pa inheritance tax"],
        "18-state-compliance-rhode-island": ["rhode island", "ri compliance", "ri trust", "rhode island trust", "form ri-1041"],
        "18-state-compliance-south-carolina": ["south carolina", "sc compliance", "sc trust", "south carolina trust", "form sc1041"],
        "18-state-compliance-tennessee": ["tennessee", "tn compliance", "tn trust", "tennessee trust", "hall tax"],
        "18-state-compliance-utah": ["utah", "ut compliance", "ut trust", "utah trust", "form tc-41"],
        "18-state-compliance-vermont": ["vermont", "vt compliance", "vt trust", "vermont trust", "form fit-161"],
        "18-state-compliance-virginia": ["virginia", "va compliance", "va trust", "virginia trust", "form 770"],
        "18-state-compliance-west-virginia": ["west virginia", "wv compliance", "wv trust", "west virginia trust", "form it-141"],
        "18-state-compliance-wisconsin": ["wisconsin", "wi compliance", "wi trust", "wisconsin trust", "chapter 701"],
        "18-state-compliance-wyoming": ["wyoming", "wy compliance", "wy trust", "wyoming trust", "wyoming dynasty trust"],
        # --- Communication templates (19-*) ---
        "19-beneficiary-communication-templates": ["beneficiary communication", "distribution letter", "approval letter", "denial letter", "annual accounting", "resignation notice", "beneficiary notice", "trustee communication", "communication template", "write to beneficiary", "notify beneficiary"],
        # --- Trust lifecycle stages (20-*) ---
        "20-trust-lifecycle-stages": ["lifecycle", "initial setup", "first 90 days", "ongoing administration", "trust termination", "wind down", "trust modification", "amendment", "decanting", "final return", "trust stages", "lifecycle stage"],
        # --- Crisis escalation (21-*) ---
        "21-crisis-escalation": ["fraud", "theft", "stolen", "unauthorized", "lawsuit", "litigation", "subpoena", "court order", "audit", "creditor claim", "incapacity", "trustee death", "missing beneficiary", "exploitation", "foreclosure", "emergency", "crisis", "urgent", "police", "law enforcement", "adult protective", "dispute", "threatened"],
        # --- Quarterly review guide (22-*) ---
        "22-quarterly-review-guide": ["quarterly review", "quarterly", "quarter", "review checklist", "what do i do for", "quarterly meeting", "trust review", "annual review", "annual meeting"],
        # --- Beneficiary types and allocation models (23-*) ---
        "23-beneficiary-types-and-allocations": ["beneficiary type", "class beneficiary", "individual beneficiary", "organization beneficiary", "allocation", "units", "percentage", "per capita", "per stirpes", "distribution convention", "allocation mode", "unit mode", "percentage mode", "total allocation", "mixed allocation", "reserved pool", "beneficiary share", "trust units", "authorized units", "which beneficiary type", "should i use a class", "after-born", "descendants class", "children class", "issue", "heirs at law", "blood relatives"],

        # --- UTC doctrine series (24-*). Added 2026-12-26 -------------------
        # These nine files were in the knowledge base with NO keyword entry, so
        # the prompt slice could never surface them; they appeared only when
        # doctrine retrieval happened to fire. Measured effect: utc-01, utc-09,
        # t101-02 and t101-04 all failed on source_top2 with the correct file
        # present but outside the top 2. Keywords below are drawn from each
        # file's own heading and section titles.
        "24-utc-01-definitions-scope": ["uniform trust code", "utc", "settlor", "what must exist", "create a trust", "definitions", "scope of the code", "governing law", "testamentary", "transfer property to a trust"],
        "24-utc-02-trustee-duties": ["trustee duties", "duty of loyalty", "duty of impartiality", "duty to inform", "duty to account", "duties in plain english", "what are my duties", "core duties"],
        "24-utc-03-distributions": ["distribution standard", "distributions", "spending the trust", "discretionary distribution", "distribute to beneficiary", "how much can i distribute", "happiness health education maintenance support", "hems standard"],
        "24-utc-04-accounting-reports": ["accounting", "accounting to beneficiary", "what reports", "report to beneficiaries", "records", "duty to account", "beneficiary statement", "annual accounting", "reporting requirements"],
        "24-utc-05-amendments-revocation": ["irrevocable", "amend", "amending", "revoke", "revocation", "modify a trust", "can it be changed", "change or amend", "unchangeable", "modification"],
        "24-utc-06-successor-trustees-vacancy": ["successor trustee", "vacancy", "resign as trustee", "resignation", "removal of trustee", "getting out", "step down", "replace a trustee", "who takes over"],
        "24-utc-07-creditors-protection": ["creditor", "creditors", "spendthrift", "spendthrift clause", "judgment creditor", "protect the trust", "asset protection", "can a creditor reach", "attachment"],
        "24-utc-08-termination": ["terminate", "termination", "close the trust", "closing the books", "distribute the remaining property", "final distribution", "wind up", "final report", "claim window", "end the trust"],
        "24-utc-09-notification-register": ["notices", "notice requirements", "notification register", "what notices", "required notices", "by when", "deadlines", "send to beneficiaries", "notify"],

        # --- Trustee 101 course lessons (26-32). Added 2026-12-26 ----------
        # Same gap: in the knowledge base, absent from topic_keywords.
        "26-trustee-101-minute-templates": ["minute template", "minute templates", "meeting minutes", "ratification", "board minutes", "trust meeting", "minutes for", "resolution"],
        "27-trustee-101-hems-decision-framework": ["hems", "hems decision", "health education maintenance support", "distribution decision", "decision framework", "should i approve this distribution", "distribution request"],
        "28-trustee-101-separation-checklist": ["commingling", "commingle", "separation checklist", "keep accounts separate", "separate accounts", "personal vs trust", "trust account", "separate funds"],
        "29-trustee-101-trust-tax-calendar": ["tax calendar", "tax deadline", "tax deadlines", "april 15", "filing deadline", "1041", "k-1", "trust tax return", "taxes due", "when are taxes due", "fiscal year"],
        "30-trustee-101-investment-policy-statement": ["prudent investor", "prudent investor rule", "investment policy", "investment policy statement", "investment", "investments", "portfolio", "ips", "diversification", "asset allocation"],
        "31-trustee-101-beneficiary-communication-templates-01": ["beneficiary communication", "communication template", "write to beneficiary", "letter to beneficiary"],
        "31-trustee-101-beneficiary-communication-templates-02": ["beneficiary communication letter", "notice letter template", "beneficiary letter"],
        "31-trustee-101-beneficiary-communication-templates-03": ["beneficiary communication template", "distribution letter template"],
        "31-trustee-101-beneficiary-communication-templates-04": ["beneficiary communication sample", "accounting letter template"],
        "31-trustee-101-beneficiary-communication-templates-05": ["beneficiary communication form", "annual letter template"],
        "32-trustee-101-family-governance-framework": ["family governance", "governance framework", "family meeting", "succession", "family charter", "next generation"],

        # Pinned by name elsewhere but never keyword-addressable for knowledge
        # intents; explicit entries keep the pinned set reachable after ranking.
        "12-trustoffice-features": ["trustoffice feature", "what can trustoffice do", "product features", "features"],
        "13-trustoffice-workflows": ["workflow", "workflows", "how do i in trustoffice", "step by step"],
        "14-trustoffice-page-playbooks": ["page playbook", "playbook", "which page"],
        "15-trustoffice-scenarios": ["scenario", "common scenario", "what if"],
        "16-trust-amendments": ["amendment guide", "amend the trust document", "restatement"],
        "18-benevolence-policy-requirements": ["benevolence policy", "benevolence", "charitable distribution policy"],

        # --- WingPoint course series (40-78). Added 2026-12-27 --------------
        # Fifteen of the WingPoint lesson/outline files were in the KB with NO
        # keyword entry, so the prompt slice could never select them: measured
        # on the golden set, 13 of 20 failing source_top2 expectations named
        # files absent from this map. Keywords are drawn from each file's own
        # title, section headings, and the vocabulary members actually use.
        "40-wingpoint-wp-tax-101-lesson-01-what-you-were-never-told": ["tax 101", "what you were never told", "tax truth", "tax questions", "start of the course"],
        "43-wingpoint-wp-tax-101-companion-03-supplement-w4-response-kit": ["w4 response", "w-4 response", "response kit", "irs letter response", "supplement"],
        "45-wingpoint-wp-tax-101-lesson-05-correcting-the-record": ["correcting the record", "correct the record", "amend a return", "correct a filing", "fix the record"],
        "50-wingpoint-wp-tax-101-research-research-508c1a-why-the-door-exists": ["why the door exists", "508c1a", "research", "constitutional boundary", "government cannot"],
        "52-wingpoint-wp-tax-101-outline-TAX-TRUTH-COURSE-OUTLINE": ["tax truth outline", "course outline", "tax 101 outline", "what does the tax course cover", "awakening course"],
        "54-wingpoint-wp-tax-101-companion-01-Statutory-Definitions-Quick-Reference": ["statutory definitions", "quick reference", "definitions quick reference"],
        "55-wingpoint-wp-tax-101-companion-02-W4-Decision-Guide": ["w4 decision", "w-4 decision", "which w4", "w4 guide"],
        "56-wingpoint-wp-tax-101-companion-03-Corrected-Filing-Checklist": ["corrected filing", "corrected filing checklist", "filing checklist"],
        "58-wingpoint-wp-tax-101-companion-05-Reading-Path-Guide": ["reading path", "reading guide", "where to start reading"],
        "59-wingpoint-wp-defend-lesson-01-why-challenges-come": ["why challenges come", "defend lesson 1", "challenges", "why do challenges"],
        "60-wingpoint-wp-defend-lesson-02-your-power-position": ["power position", "your power position", "defend lesson 2"],
        "61-wingpoint-wp-defend-lesson-03-irs-notices-what-to-expect": ["irs notice", "irs notices", "what to expect", "notice from the irs", "form 4852"],
        "62-wingpoint-wp-defend-lesson-04-when-they-push-back": ["when they push back", "push back", "pushed back"],
        "63-wingpoint-wp-defend-lesson-05-when-the-world-pushes-back": ["when the world pushes back", "world pushes back"],
        "64-wingpoint-wp-defend-lesson-06-tickets-courts-administrative-process": ["tickets", "traffic ticket", "courts", "administrative process", "court process"],
        "65-wingpoint-wp-defend-lesson-07-your-records-are-your-defense": ["your records", "records are your defense", "records as defense", "keep records"],
        "66-wingpoint-wp-defend-lesson-08-finding-the-right-counsel": ["right counsel", "finding counsel", "need an attorney", "need a lawyer", "competent counsel", "find a lawyer", "when do i need help"],
        "67-wingpoint-wp-defend-lesson-09-court-cases-and-precedent": ["court cases", "precedent", "case law"],
        "68-wingpoint-wp-defend-lesson-10-quiet-confidence-clean-hands": ["quiet confidence", "clean hands", "defend lesson 10"],
        "70-wingpoint-wp-inner-work-lesson-01-the-construct-itself": ["the construct", "construct itself", "inner work lesson 1", "inner work"],
        "72-wingpoint-wp-inner-work-lesson-03-victimhood-sovereignty": ["victimhood", "sovereignty", "victim", "inner work lesson 3"],
        "74-wingpoint-wp-inner-work-lesson-05-consent-problem-inside": ["consent", "consent problem", "inner work lesson 5"],
        "75-wingpoint-wp-inner-work-lesson-06-releasing-the-story": ["releasing the story", "the story", "inner work lesson 6"],
        "76-wingpoint-wp-inner-work-lesson-07-standing": ["standing", "who you are standing as", "standing in", "nothing to prove", "inner work lesson 7"],
        "78-wingpoint-wp-inner-work-outline-outline-inner-work-enemy-construct": ["inner work outline", "enemy construct", "inner work series", "what courses are in inner work", "clean hands in equity"],
    }

    selected = []
    for topic in pinned_topics:
        if topic in kb:
            selected.append(topic)

    # Rank keyword matches by STRENGTH, not by dict declaration order (2026-12-26).
    # The old loop appended every matching topic in the order topic_keywords happens
    # to be written, then the caller took the first five. Selection was therefore a
    # function of where an entry sits in the source file, not of how well it answers
    # the question. Measured: "What must exist for a settlor to create a trust under
    # the Uniform Trust Code?" matched 18-state-compliance-utah (declared earlier)
    # above 24-utc-01-definitions-scope (the correct file), so source_top2 failed
    # with the right document already retrieved.
    #
    # Scoring, highest first:
    #   3 = a multi-word phrase matched (specific intent, not a stray word)
    #   2 = two or more distinct single-word keywords matched
    #   1 = one single-word keyword matched
    # Ties break on the LONGEST matched keyword, then alphabetically for stability
    # so results do not shuffle between runs.
    scored = []
    for order, (topic, keywords) in enumerate(topic_keywords.items()):
        if topic not in kb:
            continue
        matched = [k for k in keywords if k in query]
        if not matched:
            continue
        phrase_hits = [k for k in matched if " " in k]
        if phrase_hits:
            score, longest = 3, max(len(k) for k in phrase_hits)
        elif len(set(matched)) >= 2:
            score, longest = 2, max(len(k) for k in matched)
        else:
            score, longest = 1, max(len(k) for k in matched)
        scored.append((-score, -longest, order, topic))

    scored.sort()
    for _, _, _, topic in scored:
        selected.append(topic)

    # De-duplicate while preserving order, then add one fallback conceptual file.
    selected = list(dict.fromkeys(selected))
    if not pinned_topics and "03-trustee-duties" in kb and not selected:
        # For knowledge/chat intents with no topic match, add trustee duties as a baseline.
        selected.append("03-trustee-duties")
    elif len(selected) == len([t for t in pinned_topics if t in kb]) and "03-trustee-duties" in kb:
        selected.append("03-trustee-duties")

    def relevant_excerpt(topic: str, content: str) -> str:
        """Return a compact excerpt, preferring the section matching this request."""
        section_hints = {
            "15-trustoffice-scenarios": [
                ("beneficiary", "## Scenario: Beneficiary Asks for Money"),
                ("tax", "## Scenario: Tax Season / Upcoming Filing"),
                ("1041", "## Scenario: Tax Season / Upcoming Filing"),
                ("k-1", "## Scenario: Tax Season / Upcoming Filing"),
                ("missed", "## Scenario: Missed Deadline / Overdue Task"),
                ("overdue", "## Scenario: Missed Deadline / Overdue Task"),
                ("score", "## Scenario: Low Defensibility Score"),
                ("health", "## Scenario: Low Defensibility Score"),
                ("commingling", "## Scenario: Commingling / Personal vs Trust Funds Confusion"),
                ("mixed funds", "## Scenario: Commingling / Personal vs Trust Funds Confusion"),
                ("new trustee", "## Scenario: New Trustee — First 30 Days"),
                ("start", "## Scenario: New Trustee — First 30 Days"),
                ("annual review", "## Scenario: Annual Review"),
                ("prove", "## Scenario: Need to Prove a Decision Was Proper"),
                ("defensible", "## Scenario: Need to Prove a Decision Was Proper"),
                ("resign", "## Scenario: Trustee Resignation / Succession"),
                ("step down", "## Scenario: Trustee Resignation / Succession"),
                ("successor", "## Scenario: Trustee Resignation / Succession"),
                ("handing over", "## Scenario: Trustee Resignation / Succession"),
                ("co-trustee", "## Scenario: Co-Trustee Disagreement"),
                ("disagree", "## Scenario: Co-Trustee Disagreement"),
                ("deadlock", "## Scenario: Co-Trustee Disagreement"),
                ("terminate", "## Scenario: Trust Termination / Final Distribution"),
                ("closing the trust", "## Scenario: Trust Termination / Final Distribution"),
                ("final distribution", "## Scenario: Trust Termination / Final Distribution"),
                ("beneficiary died", "## Scenario: Beneficiary Death or Change in Circumstances"),
                ("per stirpes", "## Scenario: Beneficiary Death or Change in Circumstances"),
                ("incapacitated", "## Scenario: Beneficiary Death or Change in Circumstances"),
                ("compensation", "## Scenario: Trustee Compensation Questions"),
                ("pay myself", "## Scenario: Trustee Compensation Questions"),
                ("trustee pay", "## Scenario: Trustee Compensation Questions"),
            ],
            "14-trustoffice-page-playbooks": [
                ("dashboard", "## Dashboard"),
                ("trust assistant", "## Trust Assistant"),
                ("calendar", "## Governance Calendar"),
                ("governance calendar", "## Governance Calendar"),
                ("minutes", "## Minutes"),
                ("distribution", "## Distributions"),
                ("vault", "## Vault"),
                ("beneficiar", "## Beneficiaries"),
                ("schedule a", "## Schedule A"),
                ("asset", "## Schedule A"),
                ("compensation", "## Compensation"),
                ("settings", "## Settings"),
                ("tax calendar", "## Tax Calendar"),
                ("trust health", "## Trust Health"),
                ("risk", "## Risk Dashboard"),
                ("communication", "## Communications"),
                ("audit", "## Audit Trail"),
            ],
            "13-trustoffice-workflows": [
                ("distribution", "## Workflow: Prepare and Document a Distribution"),
                ("calendar", "## Workflow: Use the Governance Calendar"),
                ("dashboard", "## Workflow: Use Dashboard Alerts and Governance Insights"),
                ("vault", "## Workflow: Use the Document Vault"),
                ("minutes", "## Workflow: Run and Document Trustee Meetings"),
                ("beneficiar", "## Workflow: Add and Maintain Beneficiaries"),
                ("compensation", "## Workflow: Trustee Compensation"),
                ("transaction", "## Workflow: Track Trust Money Movement"),
                ("schedule a", "## Workflow: Maintain Schedule A / Trust Assets"),
                ("asset", "## Workflow: Maintain Schedule A / Trust Assets"),
                ("contribute", "## Workflow: Maintain Schedule A / Trust Assets"),
                ("settings", "## Workflow: Update Trust Settings and Tax Calendar"),
                ("tax", "## Workflow: Update Trust Settings and Tax Calendar"),
            ],
        }
        limits = {
            "15-trustoffice-scenarios": 3000,
            "14-trustoffice-page-playbooks": 2500,
            "13-trustoffice-workflows": 2200,
            "12-trustoffice-features": 1400,
        }
        limit = limits.get(topic, 900)
        for keyword, heading in section_hints.get(topic, []):
            if keyword in query:
                start = content.find(heading)
                if start >= 0:
                    next_heading = content.find("\n## ", start + 4)
                    excerpt = content[start: next_heading if next_heading >= 0 else len(content)]
                    return excerpt[:limit]
        return content[:limit]

    sections = []
    for topic in selected[:5]:
        content = kb[topic]
        sections.append(f"### {topic}\n{relevant_excerpt(topic, content)}")

    # --- Retrieval-ranked slice (P2a, 2026-10-23) -------------------------
    # The keyword selection above picks WHICH files are relevant, but the
    # excerpt inside each file is still chosen by string position, and the
    # caller truncated the whole blob at 4,500 chars from the top. That
    # blind truncation meant the answer could be cut off simply because a
    # less-relevant file came first alphabetically.
    #
    # Now: rank every candidate passage by relevance to THIS message and
    # intent, and take the top slice within the same budget. The relevant
    # text wins the budget instead of losing it to position.
    #
    # AUDIENCE ORDERING (2026-10-30, revised): when WP-tier slices are granted,
    # tag the granted (non-universal) topics so they tie-break FIRST in the
    # same char budget — the member came for their WingPoint doctrine. The old
    # revision prefixed `wingpoint/` onto a dict that no longer had a
    # "wingpoint" partition key (_knowledge_for_audiences returns the flat
    # merged slice), so the ordering branch was dead code and WP files ranked
    # as ordinary topics.
    ranking_kb = dict(kb)
    if audiences and ("wingpoint" in audiences):
        # Prefix WP-partition topics with `wingpoint/` so the slice tie-break
        # (below, in _ranked_knowledge_slice) sorts the granted doctrine first.
        # A merged-slice key can collide with a universal stem of the same name,
        # so the WP copy REPLACES the universal entry rather than sharing a key.
        granted_partitions = get_knowledge_base().get("wingpoint", {}) or {}
        ranking_kb = {
            **{f"wingpoint/{stem}": body for stem, body in granted_partitions.items()},
            **{k: v for k, v in ranking_kb.items() if k not in granted_partitions},
        }
    ranked = _ranked_knowledge_slice(user_message, intent, ranking_kb, selected)
    if ranked:
        return ranked

    # --- FTS5 fallback: if keyword matching found fewer than 3 files, use the
    # SQLite FTS5 index for semantic search. This catches cases where the
    # user's phrasing doesn't match our hand-coded keyword mappings.
    if len(sections) < 3:
        try:
            from services import trust_knowledge
            # Resolve paths the same way knowledge_retrieval.py does:
            # parents[0]=chat_service.py dir (backend), parents[1]=app root.
            # In Railway: /app/KNOWLEDGE/, locally: TrustOfficeApp/KNOWLEDGE/
            brand_root = os.path.dirname(os.path.dirname(__file__))
            registry_path = os.environ.get(
                "TRUST_KNOWLEDGE_REGISTRY",
                os.path.join(brand_root, "KNOWLEDGE", "trustoffice-registry.yaml"),
            )
            db_path = os.environ.get(
                "TRUST_KNOWLEDGE_DB",
                os.path.join(brand_root, "data", "trust_knowledge.db"),
            )
            # Skip FTS if the registry doesn't exist (don't try to build index)
            if os.path.isfile(registry_path):
                if not os.path.isfile(db_path):
                    trust_knowledge.build_index(registry_path, KNOWLEDGE_DIR, db_path)
                fts_result = trust_knowledge.retrieve(
                    user_message,
                    {
                        "db_path": db_path,
                        "limit": 3,
                        "status": "live",
                        # AUDIENCE GRANT (2026-10-30): the FTS fallback must
                        # respect the same allowlist as the prompt slice —
                        # no grant here means universal docs only.
                        "allowed_audiences": list(audiences or []),
                    },
                )
                existing = "\n".join(sections)
                for item in fts_result.get("results", [])[:2]:
                    item_title = item.get("title", "")
                    item_snippet = item.get("snippet", "")
                    if item_snippet and item_title not in existing:
                        sections.append(f"### FTS: {item_title}\n{item_snippet[:600]}")
            elif logger:
                logger.debug("FTS5 fallback skipped: registry YAML not found at %s", registry_path)
        except Exception as fts_err:
            if logger:
                logger.warning("FTS5 knowledge retrieval failed: %s", fts_err)

    return "\n\n".join(sections)


def _coerce_dict(raw, default=None):
    """Coerce an LLM JSON payload into a dict.

    Prompted models sometimes reply with a JSON scalar (e.g. a JSON-encoded
    string like ``"general_chat"``) or an array instead of the object the
    code expects. ``json.loads`` of a JSON string yields a Python ``str``,
    and a later ``.get(...)`` call then raises ``AttributeError: 'str' object
    has no attribute 'get'``. This helper degrades gracefully: it returns
    ``default`` when the parsed value isn't a dict rather than crashing.
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (list, tuple)) and len(raw) == 1 and isinstance(raw[0], dict):
        return raw[0]
    return default if default is not None else {}

def _parse_llm_json(text, default=None):
    """Parse an LLM reply that should be a JSON object.

    Models frequently wrap JSON in markdown fences (```json ... ```) or pad it
    with prose. json.loads on the raw text then raises JSONDecodeError and the
    caller silently falls back — e.g. classify_intent degrading every write
    intent to general_chat. Strip fences and grab the first {...} block before
    parsing. Returns default (dict) when nothing parseable remains.
    """
    if default is None:
        default = {}
    if not text or not text.strip():
        return default
    clean = text.strip()
    if clean.startswith("```json"):
        clean = clean[7:]
    elif clean.startswith("```"):
        clean = clean[3:]
    if clean.endswith("```"):
        clean = clean[:-3]
    clean = clean.strip()
    try:
        return _coerce_dict(json.loads(clean), default)
    except json.JSONDecodeError:
        pass
    start = clean.find("{")
    end = clean.rfind("}")
    if start != -1 and end > start:
        try:
            return _coerce_dict(json.loads(clean[start:end + 1]), default)
        except json.JSONDecodeError:
            return default
    return default


async def classify_intent(user_message: str, ai_client_module) -> dict:
    """
    Classify the user's message into an intent type.
    Uses the existing AI client (OpenRouter Gemini → Ollama emergency fallback).
    """
    from ai_client import ai_draft

    content = f"""Classify this user message for a trust administration assistant.

{INTENT_CLASSIFIER_PROMPT}

USER MESSAGE: {user_message}

Respond with JSON only — no other text."""

    try:
        response = await ai_draft(
            system_prompt="You are an intent classifier for a trust administration AI assistant. Respond with valid JSON only.",
            user_content=content,
            max_tokens=500,
            temperature=0.1,
        )
        if response:
            # Parse JSON from response. Strip markdown fences first — models
            # wrap JSON in ```json blocks, which made classify degrade every
            # write intent to general_chat in prod. Guard against scalar
            # replies so a non-dict never leaks into the caller's .get().
            result = _parse_llm_json(response, {"intent": "general_chat", "confidence": 0.3, "entities": {}})
            return result
    except Exception as e:
        logger.error(f"Intent classifier error: {type(e).__name__}: {e}")

    # Default fallback
    return {"intent": "general_chat", "confidence": 0.3, "entities": {}}


async def extract_action_data(
    user_message: str,
    intent: str,
    entities: dict,
    ai_client_module,
    document_text: str = "",
    document_titles: Optional[list] = None,
) -> dict:
    """
    Extract structured data from the user message for creating records.
    Only called for write-intents (add_asset, contribute_asset, log_minutes, create_distribution, create_beneficiary, create_class_beneficiary, remove_class_beneficiary, create_entity).

    document_text (2026-12-24, Jeff directive): text of documents shared in this
    conversation. Without it the extractor only ever saw the raw chat message, so
    "transfer the property in this deed into my trust" produced a card with no
    grantor, no APN, no legal description, and no value — the deed's actual
    contents never reached the extractor even though the reply text could see
    them (trust_brief renders conversation docs). Extraction from an uploaded
    document is the whole point of the upload flow.

    The prompt now includes the registered action-layer tool schemas. The LLM
    may emit either a tool-call JSON block or the legacy free-form extracted
    object; both are parsed and validated against validate_params. Invalid
    payloads fall back to an empty extraction with validation_errors surfaced
    to the caller.
    """
    from ai_client import ai_draft

    tool_schemas = get_action_tool_schemas()

    # Build the document block only when we actually have text — keeps the
    # no-document path byte-identical to before this change.
    doc_block = ""
    if document_text and document_text.strip():
        titles = ", ".join(document_titles or []) or "uploaded document"
        doc_block = (
            f"\n\nUPLOADED DOCUMENT TEXT ({titles}) — extract field values from this "
            f"document when the user refers to it:\n--- DOCUMENT START ---\n"
            f"{document_text[:DOCUMENT_TEXT_LIMIT]}\n--- DOCUMENT END ---"
        )

    content = f"""{ACTION_EXTRACTOR_PROMPT}

Available action tools (use the matching tool name and parameters when possible):
{tool_schemas}

INTENT: {intent}
USER MESSAGE: {user_message}
CLASSIFIED ENTITIES: {json.dumps(entities)}{doc_block}

Respond with JSON only — no other text."""

    try:
        response = await ai_draft(
            system_prompt="You are a data extractor for a trust administration assistant. Respond with valid JSON only.",
            user_content=content,
            max_tokens=800,
            temperature=0.1,
        )
        if response:
            # Try tool-call shape first: {name, arguments}.
            parsed = _parse_llm_json(response, {})
            extracted = None
            if isinstance(parsed, dict):
                if "arguments" in parsed and isinstance(parsed.get("arguments"), dict):
                    extracted = parsed["arguments"]
                elif "parameters" in parsed and isinstance(parsed.get("parameters"), dict):
                    extracted = parsed["parameters"]
                elif "extracted" in parsed:
                    extracted = parsed.get("extracted")
                else:
                    # Some intents use a bare-object extraction; wrap it.
                    extracted = parsed
            if not isinstance(extracted, dict):
                extracted = {}
            validation = validate_extracted_action_payload(intent, extracted)
            if validation["valid"] and validation["coerced"]:
                extracted = validation["coerced"]
            missing = []
            suggested = None
            if not validation["valid"]:
                missing = validation["errors"]
            result = {
                "action_type": intent,
                "extracted": extracted,
                "missing_required": missing,
                "suggested_clarification": suggested,
                "validation_errors": validation["errors"],
                "tool_schema_validated": validation["valid"],
            }
            return result
    except Exception as e:
        logger.error(f"Action extractor error: {type(e).__name__}: {e}")

    return {"action_type": intent, "extracted": {}, "missing_required": [], "suggested_clarification": None, "validation_errors": [], "tool_schema_validated": False}


async def build_trust_context(user_id: str, trust_id: str, intent: str = "") -> dict:
    """
    Assemble the trust context for the AI: trust profile, deadlines,
    recent activity, beneficiaries, pending reviews.

    When intent is provided and is a lightweight knowledge/chat intent,
    skip the expensive MongoDB queries (beneficiaries, money summary,
    structure summary, vault, recent activity) that aren't needed for
    general questions. This saves 8+ DB round-trips per message.
    """
    # Intents that need full context — action-oriented or health-checking.
    LIGHTWEIGHT_INTENTS = {"ask_knowledge", "general_chat", "emergency", "whats_needs_attention"}
    lightweight = intent in LIGHTWEIGHT_INTENTS

    context = {}

    # 1. Trust profile (always needed — minimal cost)
    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0}
    )
    if trust:
        is_wp_trust = (
            trust.get("source") == "wingpoint"
            or bool(trust.get("wingpoint_ref"))
        )
        context["trust"] = {
            "name": trust.get("name", "Unknown Trust"),
            "type": trust.get("trust_type", "Not specified"),
            "jurisdiction": trust.get("jurisdiction", ""),
            "state_code": trust.get("state_code", ""),
            "beneficiary_standard": trust.get("beneficiary_standard", ""),
            "start_date": trust.get("start_date", ""),
            "status": trust.get("status", "active"),
            "trustees": _normalize_trustees(trust.get("trustees", "")),
            # WingPoint-aware identity (2026-10-30): doctrine state rides in
            # the identity block so the brief shows benevolence/508 status.
            "benevolence_enabled": bool(trust.get("benevolence_enabled", False)),
            "tax_status": trust.get("tax_status", "private"),
        }
        # Multi-trust orientation (2026-12-01): the active trust identity and
        # a capped roster of the user's other non-demo trusts ride in the context
        # so the system prompt can instruct the model to stay scoped and to ask
        # before switching context.
        context["active_trust"] = {
            "trust_id": trust.get("trust_id"),
            "name": trust.get("name", "Unknown Trust"),
            "type": trust.get("trust_type", ""),
        }
        try:
            roster_cursor = db.trusts.find(
                {"user_id": user_id, "is_demo": {"$ne": True}},
                {"_id": 0, "trust_id": 1, "name": 1, "trust_type": 1},
            ).sort("created_at", -1).limit(12)
            roster = [
                {"trust_id": t.get("trust_id"), "name": t.get("name", ""), "type": t.get("trust_type", "")}
                async for t in roster_cursor
            ]
            context["trust_roster"] = [
                r for r in roster
                if r.get("trust_id") and r["trust_id"] != trust.get("trust_id")
            ][:11]
        except Exception as e:
            logger.warning(f"trust roster lookup failed for {user_id}: {e}")
            context["trust_roster"] = []
        # Provenance surface (2026-10-30): audiences is the KNOWLEDGE
        # allowlist, derived ONLY from the trust's own provenance markers —
        # never from request data. A WP-provisioned trust grants the
        # "wingpoint" knowledge audience; everything else stays empty, and
        # empty means universal-only downstream (fail closed).
        context["audiences"] = ["wingpoint"] if is_wp_trust else []
    else:
        context["trust"] = {"name": "Unknown Trust"}
        context["active_trust"] = None
        context["trust_roster"] = []
        context["audiences"] = []

    # 1a. Plan persona (Phase B #4, council 2026-10-30): execution-forward for
    # trustee-plan members, education-framed for WingPoint members. The persona
    # keys on the USER-DOCUMENT identity SSOT (services.wingpoint_identity.
    # is_wingpoint_user — wp_ref / source / created_via) with the trust's own
    # provenance as a fallback when the user doc is missing or unmarked but the
    # trust is WP-provisioned. This is a PROMPT frame only: write authority is
    # still owned by the action layer's plan write-gate — the persona never
    # grants or revokes capability. Fail-safe default is the trustee persona.
    try:
        _user_doc = await db.users.find_one(
            {"user_id": user_id},
            {"_id": 0, "wp_ref": 1, "source": 1, "created_via": 1, "email": 1},
        )
    except Exception as e:
        logger.warning(f"plan persona user lookup failed for {user_id}: {e}")
        _user_doc = None
    from services.wingpoint_identity import is_wingpoint_user
    is_wp_member = is_wingpoint_user(_user_doc)
    if not is_wp_member and "wingpoint" in (context.get("audiences") or []):
        # Trust is WP-provisioned but the user doc carries no marker (legacy
        #/admin-created trust holder). Same education frame, sourced from the
        # trust — the brief must not contradict what the audience gate grants.
        is_wp_member = True
    context["plan_persona"] = {
        "is_wingpoint": bool(is_wp_member),
        # Execution frame: WP members are full TrustOffice subscribers — their
        # plans execute writes. The difference is FRAMING (teach-while-doing,
        # connect answers back to the course doctrine), not capability.
        "execution_frame": "education" if is_wp_member else "execution",
    }

    # 1a-2. Course-progress awareness (Phase B #6, council 2026-10-30): WP
    # personas' Trust Brief carries a 2-line Trustee-101 progress summary.
    # READ-ONLY, email-keyed into the course_leads collection the courses
    # router already maintains; queried ONLY for WP members so non-WP turns
    # keep their pre-Phase-B query cost. Progress data drives the "next
    # lesson" line — never a nag, never a deadline.
    context["course_progress"] = None
    _user_email = ((_user_doc or {}).get("email") or "")
    if is_wp_member and _user_email:
        try:
            _lead = await db.course_leads.find_one(
                {"email": _user_email.strip().lower()},
                {"_id": 0, "lessons_watched": 1, "lesson_1_watched": 1,
                 "course_purchased": 1},
            )
            if _lead:
                _watched = int(_lead.get("lessons_watched") or 0)
                # Curriculum is static — cache the (lesson, title) pairs once
                # instead of importing the router on every WP turn.
                global _COURSE_LESSONS
                if _COURSE_LESSONS is None:
                    try:
                        from routers.courses import CURRICULUM as _CURRICULUM
                        _COURSE_LESSONS = [
                            (m["lesson"], m["title"]) for m in _CURRICULUM
                        ]
                    except Exception as e:
                        logger.warning(f"curriculum load failed: {e}")
                        _COURSE_LESSONS = []
                _total = len(_COURSE_LESSONS)
                _next_pair = next(
                    ((n, t) for n, t in _COURSE_LESSONS if n > _watched), None
                )
                _next = (
                    {"lesson": _next_pair[0], "title": _next_pair[1]}
                    if _next_pair else None
                )
                context["course_progress"] = {
                    "lessons_watched": _watched,
                    "total_lessons": _total,
                    "course_purchased": bool(_lead.get("course_purchased")),
                    "next_lesson": _next if _watched > 0 else None,
                }
        except Exception as e:  # never let a progress lookup break the turn
            logger.warning(f"course progress lookup failed for {user_id}: {e}")
            context["course_progress"] = None

    # 1b. State compliance facts (one indexed find on the state's profile).
    # The jurisdiction guard in the practice core needs utc_adopted /
    # accounting_frequency / notice_required to speak conditionally instead of
    # asserting a state-law rule from memory. The profile is keyed by state
    # code, so this is a single indexed lookup, and it is fetched on every
    # intent (including the lightweight path) because the guard is always-on.
    # (P1, 2026-10-23)
    state_code = (trust or {}).get("state_code", "") if trust else ""
    if state_code:
        try:
            profile = await db.state_compliance_profiles.find_one(
                {"_id": str(state_code).upper()},
                {"_id": 0, "state_name": 1, "utc_adopted": 1,
                 "accounting_frequency": 1, "notice_required": 1,
                 "notice_timing_days": 1, "utc_note": 1,
                 "utc_adoption_year": 1, "trustee_removal_standard": 1,
                 "spendthrift_default": 1, "state_profile_verified": 1},
            )
        except Exception as e:  # never let a compliance lookup break the turn
            logger.warning(f"state_compliance_profiles lookup failed for {state_code}: {e}")
            profile = None
        if profile:
            context["state_compliance"] = {
                "state_code": str(state_code).upper(),
                "state_name": profile.get("state_name", ""),
                "utc_adopted": profile.get("utc_adopted", ""),
                "accounting_frequency": profile.get("accounting_frequency", ""),
                "notice_required": profile.get("notice_required"),
                "utc_note": profile.get("utc_note", ""),
                "utc_adoption_year": profile.get("utc_adoption_year"),
                "trustee_removal_standard": profile.get("trustee_removal_standard", ""),
                "spendthrift_default": profile.get("spendthrift_default"),
                "state_profile_verified": profile.get("state_profile_verified", False),
            }
        else:
            # Trust has a state on file but no compliance profile — the guard
            # must treat this as "unknown adoption status", not as "full".
            context["state_compliance"] = {
                "state_code": str(state_code).upper(),
                "state_name": "",
                "utc_adopted": "",
                "accounting_frequency": "",
                "notice_required": None,
            }
    else:
        context["state_compliance"] = {}

    # 2. Defensibility Score (always included — one query, cheap)
    health = await db.health_score_snapshots.find_one(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "score_value": 1, "color": 1, "base_score": 1, "risk_penalty": 1},
        sort=[("calculated_at", -1)]
    )
    if health:
        context["health_score"] = {
            "total": health.get("score_value", 0),
            "color": health.get("color", "red"),
            "base_score": health.get("base_score", health.get("score_value", 0)),
            "risk_penalty": health.get("risk_penalty", 0),
        }
    else:
        context["health_score"] = {"total": 0, "color": "red", "base_score": 0, "risk_penalty": 0}

    # For lightweight intents (ask_knowledge, general_chat, emergency), skip
    # the expensive sections 3-11 below. The AI only needs trust profile +
    # health score for general knowledge questions. This saves 8+ DB queries.
    now = datetime.now(timezone.utc)

    # 1c. Benevolence policy + summary (WingPoint doctrine state, 2026-10-30).
    # These brief keys are referenced by _build_system_prompt (_fmt_benevolence_policy)
    # but were never populated — the "## Benevolence Policy" block always showed
    # the not-on-file fallback even when a policy existed. Two lightweight
    # queries when the trust has benevolence mode; skipped entirely on the
    # three lightweight intents to keep the lightweight path cheap.
    context["benevolence_policy"] = None
    context["benevolence_summary"] = None
    if not lightweight and (trust or {}).get("benevolence_enabled"):
        try:
            benpol = await db.benevolence_policies.find_one(
                {"trust_id": trust_id, "user_id": user_id}, {"_id": 0}
            )
            if benpol and benpol.get("current_version_id"):
                version = await db.benevolence_policy_versions.find_one(
                    {
                        "policy_version_id": benpol["current_version_id"],
                        "user_id": user_id,
                    },
                    {"_id": 0},
                )
                if version:
                    benpol["current_version"] = {
                        "version_label": version.get("version_label", ""),
                        "version_number": version.get("version_number"),
                        "status": version.get("status", ""),
                        "charitable_class": version.get("charitable_class", ""),
                        "per_recipient_annual_limit": version.get("per_recipient_annual_limit"),
                        "approval_threshold": version.get("approval_threshold"),
                        "assistance_types": version.get("assistance_types", []),
                    }
                    context["benevolence_policy"] = benpol
            if benpol:
                ben_records = await db.benevolence_records.find(
                    {"trust_id": trust_id, "user_id": user_id},
                    {"_id": 0, "amount": 1, "date": 1},
                ).to_list(1000)
                context["benevolence_summary"] = {
                    "total_count": len(ben_records),
                    "total_amount": sum(r.get("amount", 0) or 0 for r in ben_records),
                }
        except Exception as e:  # never let a benevolence lookup break the turn
            logger.warning(f"benevolence policy/summary lookup failed for {trust_id}: {e}")
            context["benevolence_policy"] = None
            context["benevolence_summary"] = None

    if lightweight:
        context["upcoming_deadlines"] = []
        context["pending_items"] = []
        context["recent_activity"] = []
        context["beneficiaries"] = []
        context["class_beneficiaries"] = []
        context["entities"] = []
        context["tax_deadlines"] = []
        context["vault_documents"] = []
        # Recent uploads awareness: even lightweight intents should know what
        # was just uploaded so the assistant can reference it naturally.
        recent_docs = await db.vault_documents.find(
            {"trust_id": trust_id, "user_id": user_id},
            {"_id": 0, "file_content": 0, "file_content_type": 0, "file_size_bytes": 0, "storage_path": 0},
        ).sort("created_at", -1).to_list(5)
        context["recent_vault_uploads"] = [
            {
                "doc_id": d.get("doc_id", ""),
                "title": d.get("title", "Untitled"),
                "category": d.get("category", "other"),
                "category_label": d.get("category_label", "Other"),
                "uploaded_at": d.get("created_at", ""),
            }
            for d in recent_docs
        ]
        context["money_summary"] = {}
        # Structure counts (2026-12-22): the knowledge path used to set this to
        # {} and the brief rendered "0 entities, 0 beneficiaries, 0 Schedule A
        # assets" — telling a member with a populated schedule that they own
        # nothing. Counts-only build (indexed count + $group, no document scan)
        # so "what does my trust own?" is answerable without the full read cost.
        try:
            context["structure_summary"] = await _build_structure_summary(
                trust_id, user_id, lightweight=True
            )
        except Exception:
            logger.warning("structure summary unavailable (lightweight path)", exc_info=True)
            context["structure_summary"] = {"partial": True}

        # Fetch trust document analysis — it's a single find_one query and is
        # essential for knowledge questions about the trust's own provisions.
        # Without this, the AI would say "I don't have your trust instrument"
        # even when it's fully analyzed in the DB. (CRITICAL-2 fix)
        analysis = await db.trust_document_analysis.find_one(
            {"trust_id": trust_id, "user_id": user_id, "status": "complete"},
            {"_id": 0, "extracted_fields": 1},
            sort=[("created_at", -1)]
        )
        if analysis:
            fields = analysis.get("extracted_fields", {})
            if not isinstance(fields, dict):
                fields = {}
            dist_std = fields.get("distribution_standard", {})
            # LLM extraction is inconsistent across analysis runs: older docs
            # store distribution_standard as a plain string (the standard's
            # language itself), newer ones as {exact_language, type,
            # article_reference}. Accept both (2026-09-22 chat 500 incident).
            if not isinstance(dist_std, dict):
                dist_std = {"exact_language": dist_std if isinstance(dist_std, str) else ""}
            context["trust_document"] = {
                "grantor": fields.get("grantor_name", "") if isinstance(fields.get("grantor_name"), str) else "",
                "trust_type": fields.get("trust_type", "") if isinstance(fields.get("trust_type"), str) else "",
                "distribution_standard": dist_std.get("exact_language", ""),
                "distribution_standard_type": dist_std.get("type", "") if isinstance(dist_std.get("type"), str) else "",
                "distribution_article": dist_std.get("article_reference", "") if isinstance(dist_std.get("article_reference"), str) else "",
                "beneficiary_names": fields.get("beneficiary_names", []) if isinstance(fields.get("beneficiary_names"), list) else [],
            }
        else:
            context["trust_document"] = {}

        # Getting-started state (2026-12-20): a brand-new member's first question
        # is "what am I supposed to do?" — that lands on a lightweight intent, so
        # the walkthrough state must be present HERE, not only on the full path.
        # One indexed lookup, same cheap cost class as the trust profile above.
        try:
            from getting_started import load_progress
            context["getting_started"] = await load_progress(db, user_id)
        except Exception:
            logger.warning("getting_started context unavailable (lightweight path)", exc_info=True)

        return context

    # 3. Upcoming deadlines (next 14 days)
    two_weeks = (now + timedelta(days=14)).isoformat()
    deadlines = await db.governance_tasks.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "completed_at": None,
            "due_date": {"$lte": two_weeks},
        },
        {"_id": 0, "task_type": 1, "due_date": 1, "description": 1, "priority": 1}
    ).sort("due_date", 1).limit(10).to_list(10)

    context["upcoming_deadlines"] = []
    for d in deadlines:
        context["upcoming_deadlines"].append({
            "type": d.get("task_type", "task"),
            "due_date": d.get("due_date", ""),
            "description": d.get("description", ""),
            "priority": d.get("priority", "normal"),
        })

    # 4. Pending items
    pending_items = []

    # Pending distributions
    pending_dists = await db.distribution_records.find(
        {"trust_id": trust_id, "user_id": user_id, "approved_at": None},
        {"_id": 0, "beneficiary_name": 1, "amount": 1, "date": 1}
    ).sort("date", -1).limit(5).to_list(5)
    for pd in pending_dists:
        pending_items.append({
            "type": "pending_distribution",
            "summary": f"${pd.get('amount', 0):,.2f} to {pd.get('beneficiary_name', 'unknown')}",
            "date": pd.get("date", ""),
        })

    # Overdue tasks
    overdue_tasks = await db.governance_tasks.find(
        {
            "trust_id": trust_id, "user_id": user_id,
            "completed_at": None, "due_date": {"$lt": now.isoformat()}
        },
        {"_id": 0, "task_type": 1, "due_date": 1, "description": 1}
    ).sort("due_date", 1).limit(5).to_list(5)
    for ot in overdue_tasks:
        pending_items.append({
            "type": "overdue_task",
            "summary": ot.get("description", ot.get("task_type", "Overdue task")),
            "due_date": ot.get("due_date", ""),
        })

    context["pending_items"] = pending_items

    # 5. Recent activity (last 30 days)
    thirty_days_ago = (now - timedelta(days=30)).isoformat()
    recent = []

    # Minutes
    recent_mins = await db.minutes_records.find(
        {"trust_id": trust_id, "user_id": user_id, "created_at": {"$gte": thirty_days_ago}},
        {"_id": 0, "minutes_type": 1, "meeting_date": 1, "created_at": 1}
    ).sort("created_at", -1).limit(3).to_list(3)
    for rm in recent_mins:
        recent.append({
            "type": "minutes",
            "label": f"{rm.get('minutes_type', 'Meeting').title()} minutes recorded",
            "date": rm.get("meeting_date", rm.get("created_at", ""))[:10],
        })

    # Distributions
    recent_dists = await db.distribution_records.find(
        {"trust_id": trust_id, "user_id": user_id, "created_at": {"$gte": thirty_days_ago}},
        {"_id": 0, "beneficiary_name": 1, "amount": 1, "date": 1, "approved_at": 1}
    ).sort("created_at", -1).limit(3).to_list(3)
    for rd in recent_dists:
        status = "approved" if rd.get("approved_at") else "pending"
        recent.append({
            "type": "distribution",
            "label": f"${rd.get('amount', 0):,.2f} to {rd.get('beneficiary_name', 'beneficiary')} ({status})",
            "date": rd.get("date", "")[:10],
        })

    context["recent_activity"] = recent

    # 6. Active beneficiaries
    beneficiaries = await db.trust_unit_certificates.find(
        {"trust_id": trust_id, "user_id": user_id, "status": "active"},
        {"_id": 0, "holder_name": 1, "units": 1}
    ).to_list(20)
    context["beneficiaries"] = [
        {
            "name": b.get("holder_name", "Unknown"),
            "units": b.get("units", 0),
        }
        for b in beneficiaries
    ]

    # 6b. Class beneficiaries
    class_bens = await db.class_beneficiaries.find(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "class_type": 1, "class_type_label": 1, "percentage": 1, "description": 1}
    ).to_list(20)
    context["class_beneficiaries"] = [
        {
            "class_type": cb.get("class_type", ""),
            "label": cb.get("class_type_label", cb.get("class_type", "")),
            "percentage": cb.get("percentage", 0),
            "description": cb.get("description", ""),
        }
        for cb in class_bens
    ]

    # 6c. Entities (Structures) — so the AI knows what structures exist
    entities = await db.entities.find(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "entity_id": 1, "name": 1, "entity_type": 1, "legal_name": 1,
         "governing_law": 1, "ein": 1, "formation_date": 1, "trustee_names": 1,
         "member_names": 1, "manager_names": 1}
    ).to_list(20)
    context["entities"] = [
        {
            "name": e.get("name", ""),
            "entity_type": e.get("entity_type", ""),
            "legal_name": e.get("legal_name", ""),
            "governing_law": e.get("governing_law", ""),
            "ein": e.get("ein"),
            "formation_date": e.get("formation_date"),
            "trustee_names": e.get("trustee_names", ""),
            "member_names": e.get("member_names", ""),
            "manager_names": e.get("manager_names", ""),
        }
        for e in entities
    ]

    # 7. Tax calendar
    upcoming_tax = await db.tax_calendar.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "status": {"$in": ["pending", "upcoming"]},
            "due_date": {"$gte": now.isoformat()[:10]},
        },
        {"_id": 0, "filing_name": 1, "due_date": 1, "status": 1}
    ).sort("due_date", 1).limit(5).to_list(5)
    context["tax_deadlines"] = [
        {
            "filing": t.get("filing_name", "Tax filing"),
            "due_date": t.get("due_date", ""),
        }
        for t in upcoming_tax
    ]

    # 8. Trust Document Analysis (if available)
    analysis = await db.trust_document_analysis.find_one(
        {"trust_id": trust_id, "user_id": user_id, "status": "complete"},
        {"_id": 0, "extracted_fields": 1},
        sort=[("created_at", -1)]
    )
    if analysis:
        fields = analysis.get("extracted_fields", {})
        if not isinstance(fields, dict):
            fields = {}
        dist_std = fields.get("distribution_standard", {})
        # LLM extraction is inconsistent across analysis runs: older docs store
        # several fields as plain strings where newer ones store objects. Accept
        # both shapes everywhere (2026-09-22 chat 500 incidents — this block
        # crashed for 16 real docs when the intent was action-oriented, i.e.
        # the non-lightweight path; the lightweight path was fixed in a4bd4e4).
        if not isinstance(dist_std, dict):
            dist_std = {"exact_language": dist_std if isinstance(dist_std, str) else ""}
        trustee_powers = fields.get("trustee_powers", [])
        if not isinstance(trustee_powers, list):
            trustee_powers = []
        removal = fields.get("removal_provisions", {})
        if not isinstance(removal, dict):
            removal = {"summary": removal if isinstance(removal, str) else ""}
        termination = fields.get("termination_rules", {})
        if not isinstance(termination, dict):
            termination = {"summary": termination if isinstance(termination, str) else ""}
        context["trust_document"] = {
            "grantor": fields.get("grantor_name", "") if isinstance(fields.get("grantor_name"), str) else "",
            "trust_type": fields.get("trust_type", "") if isinstance(fields.get("trust_type"), str) else "",
            "distribution_standard": dist_std.get("exact_language", ""),
            "distribution_standard_type": dist_std.get("type", "") if isinstance(dist_std.get("type"), str) else "",
            "distribution_article": dist_std.get("article_reference", "") if isinstance(dist_std.get("article_reference"), str) else "",
            "trustee_powers": [
                {"power": p.get("power", ""), "article": p.get("article_reference", "")}
                for p in trustee_powers
                if isinstance(p, dict)
            ],
            "removal_provisions": removal.get("summary", ""),
            "termination_rules": termination.get("summary", ""),
            "beneficiary_names": fields.get("beneficiary_names", []) if isinstance(fields.get("beneficiary_names"), list) else [],
        }
        dist_rules = fields.get("distribution_rules", {})
        if not isinstance(dist_rules, dict):
            dist_rules = {}
        powers_detail = fields.get("trustee_powers_detail", {})
        if not isinstance(powers_detail, dict):
            powers_detail = {}
        context["trust_document"]["distribution_rules"] = dist_rules
        context["trust_document"]["trustee_powers_detail"] = powers_detail
        # Amendment-clause capture (2026-10-29, check_amendment_preconditions):
        # the analysis schema has no dedicated amendment field; older runs may
        # have stashed it under any key mentioning "amend" - surface the best
        # candidate rather than losing it to the whitelist.
        _amp_txt = ""
        for k, v in fields.items():
            if "amend" in k.lower():
                cand = v.get("summary") if isinstance(v, dict) else v
                if isinstance(cand, str) and cand.strip():
                    _amp_txt = cand.strip()
                    break
        context["trust_document"]["amendment_provisions"] = _amp_txt

    # 8b. Computed blocks for the two new readonly intents (2026-10-29).
    # check_amendment_preconditions: deterministic preconditions from the
    # document analysis + governance state, narrated by the model - never
    # legal advice, always framed as "what this trust says".
    if intent == "check_amendment_preconditions":
        pre: dict[str, Any] = {"intent_note": "deterministic precondition check"}
        fields_pre = context.get("trust_document") or {}
        checks = []
        has_doc = bool(fields_pre.get("grantor") or fields_pre.get("distribution_standard"))
        checks.append({
            "check": "Trust instrument on file",
            "status": "ready" if has_doc else "missing",
            "detail": "" if has_doc else "Upload the trust instrument in Documents so the assistant reads the actual amendment clause.",
        })
        amp = fields_pre.get("amendment_provisions")
        if isinstance(amp, dict):
            amp = amp.get("summary", "")
        if isinstance(amp, str) and amp.strip():
            checks.append({"check": "Amendment clause already extracted", "status": "ready", "detail": amp.strip()[:280]})
        else:
            checks.append({"check": "Amendment clause extracted", "status": "not_found", "detail": "No amendment provision was found in the document analysis; the precondition review reads the instrument text directly."})
        if not fields_pre.get("distribution_standard"):
            checks.append({"check": "Distribution standard on file", "status": "missing", "detail": "The amendment review cannot assess affected beneficiary rights without it."})
        trustees = (context.get("trust") or {}).get("trustees") or []
        checks.append({
            "check": "Current trustee(s) identified",
            "status": "ready" if trustees else "missing",
            "detail": ", ".join(t for t in trustees if t) if trustees else "No trustee on file - the executed amendment must name the current trustee(s).",
        })
        status_bit = (context.get("trust") or {}).get("status", "")
        pre["revocability_note"] = (
            "Trust status on file: " + (status_bit or "unknown")
            + ". If revocable, the grantor may amend - verify the instrument and the state rule with counsel. "
            "If irrevocable, amendment power comes ONLY from the instrument amendment clause."
        )
        pre["checks"] = checks
        pre["reminder"] = ("This review explains what the documents on file say about amending this trust. "
                           "It is not legal advice; the executed amendment itself should be reviewed by an attorney in this state.")
        context["amendment_preconditions"] = pre

    # run_minutes_cadence: last minutes record + the state profile's accounting
    # frequency -> deterministic cadence suggestion the model renders as a card.
    if intent == "run_minutes_cadence":
        last = await db.minutes_records.find(
            {"trust_id": trust_id, "user_id": user_id},
            {"_id": 0, "meeting_date": 1, "minutes_type": 1, "created_at": 1, "status": 1},
        ).sort("created_at", -1).limit(1).to_list(1)
        last_minutes = last[0] if last else None
        freq = (context.get("state_compliance") or {}).get("accounting_frequency", "")
        last_date = (last_minutes or {}).get("meeting_date") or (last_minutes or {}).get("created_at", "")
        days_since = None
        if last_date:
            try:
                d0 = str(last_date)[:10]
                days_since = (datetime.now(timezone.utc) - datetime.fromisoformat(d0 + "T00:00:00+00:00")).days
            except Exception:
                days_since = None
        context["minutes_cadence"] = {
            "last_minutes_date": str(last_date or "")[:10] or None,
            "last_minutes_type": (last_minutes or {}).get("minutes_type"),
            "last_minutes_status": (last_minutes or {}).get("status"),
            "days_since_last_minutes": days_since,
            "state_accounting_frequency": freq or "unknown",
            "suggestion_note": ("Suggest the next minutes entry from this data: the state profile accounting frequency "
                                "and the date of the last minutes. Never invent a missed deadline - an overdue cadence is a "
                                "suggestion the member confirms."),
        }

    # 9. Vault document metadata (titles, categories, descriptions — no file content)
    # This is queried for every request but only injected into the prompt when relevant
    # (see _should_include_vault_context). Keeping it in the context dict is cheap because
    # we exclude file_content — just metadata.
    vault_docs = await db.vault_documents.find(
        {"trust_id": trust_id, "user_id": user_id},
        {
            "_id": 0,
            "file_content": 0,
            "file_content_type": 0,
            "file_size_bytes": 0,
            "storage_path": 0,
        },
    ).sort("created_at", -1).to_list(50)

    context["vault_documents"] = [
        {
            "doc_id": d.get("doc_id", ""),
            "title": d.get("title", "Untitled"),
            "category": d.get("category", "other"),
            "category_label": d.get("category_label", "Other"),
            "date": d.get("date", ""),
            "description": d.get("description", ""),
            "tags": d.get("tags", []),
            "file_name": d.get("file_name", ""),
        }
        for d in vault_docs
    ]

    # 10. Money section summary (distributions, compensation, investments, transactions)
    # Recent vault uploads (last 5) — lightweight + full branch both need this.
    context["recent_vault_uploads"] = context["vault_documents"][:5]

    context["money_summary"] = await _build_money_summary(trust_id, user_id, now)

    # 11. Structure section summary (entities, beneficiaries, schedule A, communications)
    context["structure_summary"] = await _build_structure_summary(trust_id, user_id)

    # 12. Member preferences (Jeff 2026-12-11): per-user operating-preference
    # file rendered into the prompt via _build_system_prompt. Soft-fail: prefs
    # must never break a chat turn.
    try:
        from services.user_preferences import get_preferences_text
        prefs_text = await get_preferences_text(db, user_id)
        if prefs_text:
            context["member_preferences"] = prefs_text
    except Exception:
        pass

    # 13. Getting-started walkthrough state (2026-12-20). Read live from
    # db.user_onboarding so the Assistant always speaks to the member's actual
    # position in the checklist rather than a memorized step list — change the
    # checklist and this follows automatically.
    try:
        from getting_started import load_progress
        context["getting_started"] = await load_progress(db, user_id)
    except Exception:
        logger.warning("getting_started context unavailable (full path)", exc_info=True)

    return context


async def _build_money_summary(trust_id: str, user_id: str, now: datetime) -> dict:
    """Build a concise summary of Money section data for the AI prompt.

    Returns counts and aggregate amounts — not raw records — to keep the prompt small.
    All queries filter by user_id.
    """
    year_start = datetime(now.year, 1, 1, tzinfo=now.tzinfo).isoformat()
    thirty_days_ago = (now - timedelta(days=30)).isoformat()

    # Distributions: total count + YTD amount
    dist_total = await db.distribution_records.count_documents(
        {"trust_id": trust_id, "user_id": user_id}
    )
    dist_ytd_docs = await db.distribution_records.find(
        {"trust_id": trust_id, "user_id": user_id, "date": {"$gte": year_start}},
        {"_id": 0, "amount": 1},
    ).to_list(1000)
    dist_ytd_total = sum(d.get("amount", 0) or 0 for d in dist_ytd_docs)

    # Compensation: active plans + YTD payments
    active_plans = await db.compensation_plans.count_documents(
        {"trust_id": trust_id, "user_id": user_id, "is_active": True}
    )
    ytd_payments = await db.compensation_payments.find(
        {"trust_id": trust_id, "user_id": user_id, "date": {"$gte": year_start}},
        {"_id": 0, "amount": 1},
    ).to_list(1000)
    comp_ytd_total = sum(p.get("amount", 0) or 0 for p in ytd_payments)

    # Investments: active count + total current value
    investments = await db.investments.find(
        {"trust_id": trust_id, "user_id": user_id, "is_active": True},
        {"_id": 0, "current_value": 1, "asset_type": 1},
    ).to_list(1000)
    inv_count = len(investments)
    inv_total_value = sum(i.get("current_value", 0) or 0 for i in investments)

    # Recent transactions: count in last 30 days
    recent_txn_count = await db.transactions.count_documents(
        {"trust_id": trust_id, "user_id": user_id, "date": {"$gte": thirty_days_ago}}
    )

    return {
        "distributions_total": dist_total,
        "distributions_ytd_amount": round(dist_ytd_total, 2),
        "compensation_active_plans": active_plans,
        "compensation_ytd_paid": round(comp_ytd_total, 2),
        "investments_count": inv_count,
        "investments_total_value": round(inv_total_value, 2),
        "recent_transactions_30d": recent_txn_count,
    }


async def _build_structure_summary(trust_id: str, user_id: str, lightweight: bool = False) -> dict:
    """Build a concise summary of Structure section data for the AI prompt.

    Returns counts and aggregate values — not raw records — to keep the prompt small.
    All queries filter by user_id.

    lightweight=True (2026-12-22): the knowledge/chat path must NOT claim the
    trust owns nothing just because we skipped the expensive reads. That path
    previously passed structure_summary={} into the brief, which rendered as
    "0 entities, 0 beneficiaries, 0 Schedule A assets" — a false statement of
    fact to a member whose Schedule A was fully populated. On the lightweight
    path we now fetch the COUNTS ONLY (indexed count_documents + one $group
    aggregate, no document scans) and mark the result partial so the renderer
    omits anything we genuinely did not load instead of printing a zero.
    """
    # Entities: count + type breakdown
    if lightweight:
        entity_count = await db.entities.count_documents(
            {"trust_id": trust_id, "user_id": user_id}
        )
        type_counts: dict[str, int] = {}
    else:
        entities = await db.entities.find(
            {"trust_id": trust_id, "user_id": user_id},
            {"_id": 0, "entity_type": 1},
        ).to_list(100)
        entity_count = len(entities)
        type_counts = {}
        for e in entities:
            etype = e.get("entity_type", "Unknown")
            type_counts[etype] = type_counts.get(etype, 0) + 1

    # Beneficiaries: active count (trust unit certificates)
    bene_count = await db.trust_unit_certificates.count_documents(
        {"trust_id": trust_id, "user_id": user_id, "status": "active"}
    )

    # Schedule A: active asset count + total value
    if lightweight:
        schedule_a_query = {"trust_id": trust_id, "user_id": user_id, "status": "active"}
        schedule_a_count = await db.schedule_a_items.count_documents(schedule_a_query)
        agg = await db.schedule_a_items.aggregate([
            {"$match": schedule_a_query},
            {"$group": {"_id": None, "total": {"$sum": "$approximate_value"}}},
        ]).to_list(1)
        schedule_a_total = (agg[0].get("total") or 0) if agg else 0
        return {
            "partial": True,
            "entity_count": entity_count,
            "entity_type_counts": type_counts,
            "beneficiary_count": bene_count,
            "schedule_a_asset_count": schedule_a_count,
            "schedule_a_total_value": round(schedule_a_total, 2),
            # communications deliberately not loaded on the lightweight path —
            # absent keys are omitted by the renderer, never rendered as zero.
        }

    schedule_a_items = await db.schedule_a_items.find(
        {"trust_id": trust_id, "user_id": user_id, "status": "active"},
        {"_id": 0, "approximate_value": 1},
    ).to_list(1000)
    schedule_a_count = len(schedule_a_items)
    schedule_a_total = sum(a.get("approximate_value", 0) or 0 for a in schedule_a_items)

    # Communications: total count + pending action count
    comm_total = await db.communications.count_documents(
        {"trust_id": trust_id, "user_id": user_id}
    )
    comm_pending = await db.communications.count_documents(
        {"trust_id": trust_id, "user_id": user_id, "action_required": True, "action_completed": False}
    )

    return {
        "entity_count": entity_count,
        "entity_type_counts": type_counts,
        "beneficiary_count": bene_count,
        "schedule_a_asset_count": schedule_a_count,
        "schedule_a_total_value": round(schedule_a_total, 2),
        "communications_total": comm_total,
        "communications_pending_action": comm_pending,
    }


# ---------------------------------------------------------------------------
# Vault context relevance gate
# ---------------------------------------------------------------------------
# Intents that inherently need vault document awareness
VAULT_RELEVANT_INTENTS = {
    "evaluate_distribution",
    "review_document",
    "create_distribution",
    "upload_document",
    "log_minutes",
    "add_asset",
    "contribute_asset",
    "check_deadlines",
    "health_check",
    "recommend_action",
    "create_beneficiary",
    "update_beneficiary",
}

# Keywords that signal a general/ knowledge question is actually about
# the user's own trust documents
VAULT_TRIGGER_KEYWORDS = [
    "trust document", "trust declaration", "trust instrument",
    "vault", "my documents", "certificate", "ein letter",
    "declaration", "amendment", "schedule a",
    "does my trust", "what does my trust", "according to my trust",
    "my trust say", "trust document say", "beneficiary request",
    "distribution request", "the trust document", "my declaration",
    "trust certificate", "cp575", "binder kit",
]


def _should_include_vault_context(intent: str, user_message: str) -> bool:
    """Decide whether vault document metadata should be injected into the prompt.

    Returns True if:
    - The intent is inherently document-relevant (evaluate_distribution, review_document, etc.)
    - OR the user message contains trigger keywords suggesting they're asking about their own docs
    - Returns False for casual/abstract questions (pricing, onboarding, general knowledge)
    """
    if intent in VAULT_RELEVANT_INTENTS:
        return True
    msg_lower = user_message.lower()
    return any(kw in msg_lower for kw in VAULT_TRIGGER_KEYWORDS)


# ---------------------------------------------------------------------------
# Field-level gating for trust document analysis
# ---------------------------------------------------------------------------
# Instead of always injecting ALL extracted fields, we scope which field
# groups are relevant based on intent + message keywords. This keeps the
# system prompt lean — a user asking about pricing doesn't need trustee
# powers and distribution rules burned into every turn.

# Field groups — each maps to keys in the trust_document context dict
TD_BASELINE_FIELDS = {"grantor", "trust_type"}
TD_DISTRIBUTION_FIELDS = {
    "distribution_standard", "distribution_standard_type",
    "distribution_article", "distribution_rules",
}
TD_AUTHORITY_FIELDS = {
    "trustee_powers", "trustee_powers_detail",
    "removal_provisions", "termination_rules",
}
TD_BENEFICIARY_FIELDS = {"beneficiary_names"}

# Intent → field groups (in addition to baseline)
TD_INTENT_FIELD_MAP: dict[str, set[str]] = {
    "evaluate_distribution": TD_BASELINE_FIELDS | TD_DISTRIBUTION_FIELDS | TD_BENEFICIARY_FIELDS,
    "create_distribution": TD_BASELINE_FIELDS | TD_DISTRIBUTION_FIELDS | TD_BENEFICIARY_FIELDS,
    "log_minutes": TD_BASELINE_FIELDS | TD_AUTHORITY_FIELDS,
    "create_beneficiary": TD_BASELINE_FIELDS | TD_BENEFICIARY_FIELDS | TD_DISTRIBUTION_FIELDS,
    "update_beneficiary": TD_BASELINE_FIELDS | TD_BENEFICIARY_FIELDS | TD_DISTRIBUTION_FIELDS,
    "review_document": TD_BASELINE_FIELDS | TD_DISTRIBUTION_FIELDS | TD_AUTHORITY_FIELDS | TD_BENEFICIARY_FIELDS,
    "upload_document": TD_BASELINE_FIELDS | TD_DISTRIBUTION_FIELDS | TD_AUTHORITY_FIELDS | TD_BENEFICIARY_FIELDS,
    "health_check": TD_BASELINE_FIELDS | TD_DISTRIBUTION_FIELDS | TD_AUTHORITY_FIELDS | TD_BENEFICIARY_FIELDS,
    "recommend_action": TD_BASELINE_FIELDS | TD_DISTRIBUTION_FIELDS | TD_AUTHORITY_FIELDS | TD_BENEFICIARY_FIELDS,
    "check_deadlines": TD_BASELINE_FIELDS,
    "add_asset": TD_BASELINE_FIELDS | TD_AUTHORITY_FIELDS,
    "contribute_asset": TD_BASELINE_FIELDS | TD_AUTHORITY_FIELDS,
    "check_amendment_preconditions": TD_BASELINE_FIELDS | TD_AUTHORITY_FIELDS | TD_BENEFICIARY_FIELDS,
    "log_distribution_minutes": TD_BASELINE_FIELDS | TD_DISTRIBUTION_FIELDS | TD_BENEFICIARY_FIELDS,
    "run_minutes_cadence": TD_BASELINE_FIELDS | TD_AUTHORITY_FIELDS,
}

# Keyword triggers for field-group expansion in general_chat
TD_DISTRIBUTION_KEYWORDS = [
    "distribution", "distribute", "pay", "payment", "withdraw",
    "discretionary", "mandatory", "income", "principal", "hem",
    "beneficiary request", "distribution request",
]
TD_AUTHORITY_KEYWORDS = [
    "power", "authority", "trustee power", "removal", "remove trustee",
    "terminate", "termination", "amend", "amendment",
]
TD_BENEFICIARY_KEYWORDS = [
    "beneficiary", "beneficiaries", "heir", "remainder",
]


def _get_trust_doc_scope(intent: str, user_message: str) -> set[str] | None:
    """Determine which trust document fields to include in the prompt.

    Returns a set of field names, or None to include everything
    (used when vault context is fully relevant).
    """
    # When the vault gate is open, include all fields
    if _should_include_vault_context(intent, user_message):
        return None  # None = include everything

    # Otherwise, scope to baseline + keyword-matched groups
    fields = set(TD_BASELINE_FIELDS)
    msg_lower = user_message.lower()

    if any(kw in msg_lower for kw in TD_DISTRIBUTION_KEYWORDS):
        fields |= TD_DISTRIBUTION_FIELDS
    if any(kw in msg_lower for kw in TD_AUTHORITY_KEYWORDS):
        fields |= TD_AUTHORITY_FIELDS
    if any(kw in msg_lower for kw in TD_BENEFICIARY_KEYWORDS):
        fields |= TD_BENEFICIARY_FIELDS

    # Intent-specific expansion even when vault gate is closed
    intent_fields = TD_INTENT_FIELD_MAP.get(intent)
    if intent_fields:
        fields |= intent_fields

    return fields


def _format_distribution_rules(dist_rules: dict, td_lines: list) -> None:
    """Append distribution-rule lines to td_lines when present."""
    if not dist_rules:
        return
    if dist_rules.get("specific_purposes"):
        td_lines.append(f"Permitted Distribution Purposes: {', '.join(dist_rules['specific_purposes'])}")
    if dist_rules.get("amount_guidance"):
        td_lines.append(f"Amount Guidance: {dist_rules['amount_guidance']}")
    if dist_rules.get("needs_based_factors"):
        td_lines.append(f"Needs-Based Factors: {', '.join(dist_rules['needs_based_factors'])}")
    if dist_rules.get("equal_treatment_requirement"):
        td_lines.append(f"Equal Treatment: {dist_rules['equal_treatment_requirement']}")
    if dist_rules.get("article_reference"):
        td_lines.append(f"Distribution Rules Article: {dist_rules['article_reference']}")


def _format_trustee_powers_detail(powers_detail: dict, td_lines: list) -> None:
    """Append trustee-power detail lines to td_lines when present."""
    if not powers_detail:
        return
    if powers_detail.get("investment_powers"):
        td_lines.append(f"Investment Powers: {powers_detail['investment_powers']}")
    if powers_detail.get("discretion_powers"):
        td_lines.append(f"Discretion Powers: {powers_detail['discretion_powers']}")
    if powers_detail.get("spendthrift_provisions"):
        td_lines.append(f"Spendthrift Provisions: {powers_detail['spendthrift_provisions']}")


def _format_trust_doc_analysis(trust_document: dict, doc_scope: set[str] | None = None) -> str | None:
    """Format the AI-extracted trust document analysis section (Tier 1).

    Args:
        doc_scope: Set of field names to include, or None to include everything.
    """
    def _in_scope(field: str) -> bool:
        return doc_scope is None or field in doc_scope

    td_lines = ["## Trust Document Analysis (AI-Extracted)"]
    if _in_scope("grantor") and trust_document.get("grantor"):
        td_lines.append(f"Grantor: {trust_document['grantor']}")
    if _in_scope("trust_type") and trust_document.get("trust_type"):
        td_lines.append(f"Trust Type: {trust_document['trust_type']}")
    if _in_scope("distribution_standard") and trust_document.get("distribution_standard"):
        td_lines.append(f"Distribution Standard: {trust_document['distribution_standard']}")
    if _in_scope("distribution_standard") and trust_document.get("distribution_standard_type"):
        td_lines.append(f"Distribution Standard Type: {trust_document['distribution_standard_type']}")
    if _in_scope("distribution_standard") and trust_document.get("distribution_article"):
        td_lines.append(f"Distribution Article: {trust_document['distribution_article']}")
    if _in_scope("beneficiary_names") and trust_document.get("beneficiary_names"):
        td_lines.append(f"Named Beneficiaries: {', '.join(trust_document['beneficiary_names'])}")
    if _in_scope("removal_provisions") and trust_document.get("removal_provisions"):
        td_lines.append(f"Trustee Removal: {trust_document['removal_provisions']}")
    if _in_scope("termination_rules") and trust_document.get("termination_rules"):
        td_lines.append(f"Termination Rules: {trust_document['termination_rules']}")

    if _in_scope("distribution_rules"):
        _format_distribution_rules(trust_document.get("distribution_rules", {}), td_lines)

    if _in_scope("trustee_powers"):
        powers = trust_document.get("trustee_powers", [])
        if powers:
            td_lines.append("Trustee Powers:")
            for p in powers[:10]:
                td_lines.append(f"  - {p.get('power', '')} ({p.get('article', '')})")

    if _in_scope("trustee_powers_detail"):
        _format_trustee_powers_detail(trust_document.get("trustee_powers_detail", {}), td_lines)

    return "\n".join(td_lines)


def _format_vault_doc_list(vault_docs: list) -> str | None:
    """Format the vault document metadata section (Tier 2)."""
    if not vault_docs:
        return None
    vault_lines = ["## Vault Documents"]
    for d in vault_docs:
        parts = [f"- **{d.get('title', 'Untitled')}**"]
        if d.get("category_label"):
            parts.append(f" [{d['category_label']}]")
        if d.get("date"):
            parts.append(f" ({d['date']})")
        if d.get("description"):
            parts.append(f" — {d['description']}")
        vault_lines.append("".join(parts))
    return "\n".join(vault_lines)


def _format_vault_context(vault_docs: list, trust_document: dict | None, doc_scope: set[str] | None = None) -> str:
    """Format vault document metadata + trust document analysis into a prompt section.

    Tier 1: Trust document analysis (included when available, scoped by doc_scope).
    Tier 2: Vault document list (titles, categories, descriptions — no file content).

    Args:
        doc_scope: Set of field names to include, or None to include everything.
                   Used for field-level gating to avoid bloating the prompt with
                   irrelevant trust document details.
    """
    sections = []

    # --- Tier 1: AI-extracted trust document analysis (field-scoped) ---
    if trust_document:
        td_section = _format_trust_doc_analysis(trust_document, doc_scope)
        if td_section:
            sections.append(td_section)

    # --- Tier 2: Vault document metadata ---
    vault_section = _format_vault_doc_list(vault_docs)
    if vault_section:
        sections.append(vault_section)

    return "\n\n".join(sections) if sections else ""


# ---------------------------------------------------------------------------
# Compact context formatters — replace verbose json.dumps(indent=2) with
# brief text summaries to reduce system prompt token count.
# ---------------------------------------------------------------------------

def _fmt_deadlines(items: list) -> str:
    """Format upcoming deadlines as brief one-liners."""
    if not items:
        return "None"
    return "\n".join(
        f"- {d.get('type','task')} due {d.get('due_date','')}: {d.get('description','')}"
        for d in items
    )


def _fmt_pending(items: list) -> str:
    """Format pending items as brief one-liners."""
    if not items:
        return "None"
    lines = []
    for item in items:
        due = item.get("due_date", item.get("date", ""))
        lines.append(f"- {item.get('type','')}: {item.get('summary','')} ({due})")
    return "\n".join(lines)


def _fmt_activity(items: list) -> str:
    """Format recent activity as brief one-liners."""
    if not items:
        return "None"
    return "\n".join(
        f"- {a.get('label','')} ({a.get('date','')})"
        for a in items
    )


def _fmt_beneficiaries(items: list) -> str:
    """Format active beneficiaries as brief one-liners."""
    if not items:
        return "None"
    return "\n".join(
        f"- {b.get('name','')}: {b.get('units',0)} units"
        for b in items
    )


def _fmt_class_beneficiaries(items: list) -> str:
    """Format class beneficiaries as brief one-liners."""
    if not items:
        return "None"
    return "\n".join(
        f"- {cb.get('label', cb.get('class_type',''))}: {cb.get('percentage',0)}% — {cb.get('description','')}"
        for cb in items
    )


def _fmt_benevolence_policy(policy: Optional[dict], summary: Optional[dict]) -> str:
    """Format benevolence policy context for the AI assistant."""
    if not policy:
        return "No benevolence policy on file."
    lines = []
    v = policy.get("current_version", {})
    lines.append(f"- Policy Status: {policy.get('current_version_status', 'unknown')} (version {v.get('version_label', '?')})")
    lines.append(f"- Charitable Class: {v.get('charitable_class', 'Not specified')}")
    if v.get("per_recipient_annual_limit"):
        lines.append(f"- Per-Recipient Annual Limit: ${v['per_recipient_annual_limit']:,.2f}")
    if v.get("approval_threshold"):
        lines.append(f"- Approval Threshold: ${v['approval_threshold']:,.2f}")
    ats = v.get("assistance_types", [])
    if ats:
        allowed = [a for a in ats if a.get("is_allowed")]
        excluded = [a for a in ats if not a.get("is_allowed")]
        if allowed:
            lines.append(f"- Allowed Types: {', '.join(a.get('purpose','') for a in allowed)}")
        if excluded:
            lines.append(f"- Excluded Types: {', '.join(a.get('purpose','') for a in excluded)}")
    if summary:
        lines.append(f"- Records: {summary.get('total_count', 0)} grants, ${summary.get('total_amount', 0):,.2f} total")
    return "\n".join(lines)


def _fmt_entities(items: list) -> str:
    """Format entities as brief one-liners."""
    if not items:
        return "None"
    lines = []
    for e in items:
        parts = [e.get("name", "")]
        if e.get("entity_type"):
            parts.append(f"({e['entity_type']})")
        if e.get("governing_law"):
            parts.append(f"[{e['governing_law']}]")
        if e.get("ein"):
            parts.append(f"EIN:{e['ein']}")
        lines.append(f"- {' '.join(parts)}")
    return "\n".join(lines)


def _fmt_tax_deadlines(items: list) -> str:
    """Format tax deadlines as brief one-liners."""
    if not items:
        return "None"
    return "\n".join(
        f"- {t.get('filing','')} due {t.get('due_date','')}"
        for t in items
    )


def _fmt_history(history: list) -> str:
    """Format conversation history as brief text (truncated).

    Includes action-card status markers so the model knows when a card is
    pending/approved/rejected — the raw message list sent over the wire
    strips action cards entirely, which previously made the model blind to
    approvals and caused it to re-ask the same question.
    """
    if not history:
        return "None"
    lines = []
    for m in history[-5:]:
        role = m.get("role", "")
        content = m.get("content", "")
        if len(content) > 200:
            content = content[:200] + "..."
        card = m.get("action_card")
        if role == "assistant" and card:
            status = card.get("confirmation_status") or "pending"
            ctype = card.get("type", "action")
            lines.append(f"{role}: {content} [ACTION CARD: {ctype} — status: {status}]")
        else:
            lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _build_vault_section(ctx: dict, intent: str, user_message: str) -> str:
    """Compute the vault/trust-document prompt section shared by both response paths."""
    vault_section = ""
    trust_doc = ctx.get("trust_document")
    doc_scope = _get_trust_doc_scope(intent, user_message)
    if _should_include_vault_context(intent, user_message):
        vault_docs = ctx.get("vault_documents", [])
        vault_section = _format_vault_context(vault_docs, trust_doc, doc_scope=None)
    elif trust_doc:
        # Include scoped trust document analysis for baseline awareness.
        vault_section = _format_vault_context([], trust_doc, doc_scope=doc_scope)
    return vault_section


# --- Trust-type-aware guidance (#1) ---
# Maps the trust profile's trust_type field to the corresponding knowledge file,
# then extracts the "Key Governance Requirements" and "Distribution Rules" sections
# as a brief preamble so the AI proactively applies type-specific guidance.

_TRUST_TYPE_FILE_MAP = {
    "revocable": "17-revocable-living-trust",
    "revocable living": "17-revocable-living-trust",
    "living": "17-revocable-living-trust",
    "revocable living trust": "17-revocable-living-trust",
    "irrevocable": "17-irrevocable-trust-general",
    "irrevocable trust": "17-irrevocable-trust-general",
    "ilit": "17-irrevocable-life-insurance-trust",
    "life insurance": "17-irrevocable-life-insurance-trust",
    "insurance trust": "17-irrevocable-life-insurance-trust",
    "dynasty": "17-dynasty-trust",
    "crt": "17-charitable-remainder-trust",
    "charitable remainder": "17-charitable-remainder-trust",
    "clt": "17-charitable-lead-trust",
    "charitable lead": "17-charitable-lead-trust",
    "special needs": "17-special-needs-trust",
    "supplemental needs": "17-special-needs-trust",
    "snt": "17-special-needs-trust",
    "spendthrift": "17-spendthrift-trust",
    "asset protection": "17-asset-protection-trust",
    "dapt": "17-asset-protection-trust",
    "blind": "17-blind-trust",
    "land trust": "17-land-trust",
    "qtip": "17-qtip-trust",
    "generation skipping": "17-generation-skipping-trust",
    "gst": "17-generation-skipping-trust",
    "bypass": "17-bypass-trust",
    "credit shelter": "17-bypass-trust",
    "a-b": "17-bypass-trust",
    "grat": "17-grat",
    "grantor retained annuity": "17-grat",
    "qprt": "17-qualified-personal-residence-trust",
    "personal residence": "17-qualified-personal-residence-trust",
    "testamentary": "17-testamentary-trust",
    "totten": "17-totten-trust",
    "marital": "17-marital-deduction-trust",
    "marital deduction": "17-marital-deduction-trust",
    "minor": "17-minors-trust",
    "2503(c)": "17-minors-trust",
    "minors trust": "17-minors-trust",
}


def _build_trust_type_guidance(trust_type: str) -> str:
    """Extract a brief trust-type-specific guidance section from the knowledge base.

    Looks up the trust's type in the knowledge file map, then pulls the
    'Key Governance Requirements' and 'Distribution Rules' sections as a
    concise preamble (max 1500 chars). This lets the AI proactively apply
    type-specific guidance without the user asking about it.
    """
    if not trust_type:
        return ""

    type_lower = trust_type.lower().strip()
    # Trust-type doctrine files are universal-tier corpus; pull the universal
    # partition explicitly so an accidental WP marking on a 17-* file could
    # not silently inject WP-only content for non-WP viewers of the same type.
    kb = get_knowledge_base().get("universal", {})

    # Try exact match, then partial match (keyword must be at least 4 chars
    # and only match keyword-in-type_lower, not the reverse, to avoid
    # "blind" matching "blindly" or "test" matching "testamentary" incorrectly)
    file_key = _TRUST_TYPE_FILE_MAP.get(type_lower)
    if not file_key:
        for keyword, key in _TRUST_TYPE_FILE_MAP.items():
            if len(keyword) >= 4 and keyword in type_lower:
                file_key = key
                break
    if not file_key or file_key not in kb:
        return ""

    content = kb[file_key]
    lines = content.split("\n")
    preamble_lines = [f"## Trust Type Guidance ({trust_type})"]
    in_section = False
    char_count = 0
    for line in lines:
        if line.startswith("## Key Governance Requirements"):
            in_section = True
            preamble_lines.append(line)
            char_count += len(line)
            continue
        elif line.startswith("## Distribution Rules"):
            in_section = True
            preamble_lines.append(line)
            char_count += len(line)
            continue
        elif line.startswith("## ") and in_section:
            # Hit the next section after Distribution Rules — stop
            break
        if in_section:
            preamble_lines.append(line)
            char_count += len(line)
            if char_count > 1200:
                preamble_lines.append("  (truncated)")
                break

    result = "\n".join(preamble_lines)
    return result[:1500]


def _build_system_prompt(
    intent: str,
    user_message: str,
    trust_context: dict,
    conversation_history: list,
    *,
    stream_mode: bool = False,
) -> str:
    """Assemble the full system prompt shared by generate_response and generate_response_stream.

    Args:
        stream_mode: When True, emit streaming-mode instructions (natural markdown, no JSON).
    """
    action_def = get_action(intent) or ACTION_REGISTRY.get("general_chat", {})
    requires_write = action_def.get("requires_write", False)
    needs_confirm = action_def.get("confirmation_required", False)
    action_type_value = action_def.get("type", f"{intent}_preview")

    ctx = trust_context

    # Audience-tiered knowledge (WingPoint isolation, 2026-10-30): the trust
    # context carries the audience allowlist; empty/absent = universal only.
    audiences = (ctx or {}).get("audiences") or []
    knowledge_context = _format_knowledge_context(
        user_message=user_message, intent=intent, audiences=audiences
    )
    trust_type_guidance = _build_trust_type_guidance((ctx.get("trust", {}) or {}).get("type", ""))

    # Trust Brief (council-approved two-layer architecture, 2026-09-14):
    # one flat-cost structured block replaces the per-section context dump.
    # Layer 2 (on-demand retrieval) rides in the user content, not here.
    from trust_brief import build_trust_brief
    brief = build_trust_brief(ctx)
    benevolence_line = _fmt_benevolence_policy(
        ctx.get("benevolence_policy", None), ctx.get("benevolence_summary", None)
    )
    prefs_block = ""
    prefs_text = (ctx or {}).get("member_preferences") or ""
    if prefs_text:
        prefs_block = f"{prefs_text}\n\n"

    # --- Assemble system prompt from split constitution ---
    # Core is always loaded (~3K chars).
    # Actions section loaded for action intents (~5K chars).
    # Escalation section loaded for any intent touching fiduciary decisions (~2K chars).
    # Practice core (fiduciary frame + event map + capability index + jurisdiction
    # guard) is ALWAYS loaded — it is the frame for every turn, not a section
    # that only matters for writes. (P1, 2026-10-23)
    # Uses module-level ACTION_INTENTS and ESCALATION_INTENTS (unified). (MEDIUM-2 fix)

    system_prompt_base = CHAT_SYSTEM_CORE
    if intent in ACTION_INTENTS:
        system_prompt_base += "\n\n" + CHAT_SYSTEM_ACTIONS
    if intent in ESCALATION_INTENTS:
        system_prompt_base += "\n\n" + CHAT_SYSTEM_ESCALATION
    system_prompt_base += "\n\n" + CHAT_SYSTEM_PRACTICE

    # Capability index (G1, 2026-12-19): generated from action_registry +
    # ACTION_INTENTS + the template/kit registries instead of hand-written prose.
    # Rendered in two tiers — actions chat can actually be routed to, versus
    # capabilities the product has but chat cannot start — because the council's
    # warning is that "TrustOffice supports this" is not "I can do this for you in
    # chat". Benevolence-gated minutes templates are offered only when the trust
    # has the policy, or the model offers a template the router rejects.
    from capability_index import render_capability_index, LAST_RENDER_ERROR as _CI_ERR

    _benevolence_on = bool(((ctx or {}).get("trust") or {}).get("benevolence_enabled"))
    _capability_index = render_capability_index(benevolence_enabled=_benevolence_on)
    if _capability_index:
        system_prompt_base += "\n\n" + _capability_index
    if _CI_ERR:
        # Degraded rather than broken: chat still works, but the assistant is
        # blind to capabilities. Surfaced in logs so it cannot rot silently.
        logger.error("capability index degraded, assistant is capability-blind: %s", _CI_ERR)

    # WingPoint doctrine overlay (2026-10-30): appended ONLY for a trust whose
    # audience context grants the wingpoint audience — never on general Chat.
    if "wingpoint" in (audiences or []):
        wp_prompt = _wingpoint_doctrine_prompt()
        if wp_prompt:
            system_prompt_base += "\n\n" + wp_prompt

    # Plain-language guard (2026-12-12): member-facing text must never leak
    # internal routes, endpoints, backticks, or technical identifiers.
    system_prompt_base += "\n\nNever include internal route paths, API endpoints, code formatting/backticks, or technical identifiers in member-facing chat text — describe features in plain words (e.g. 'your Schedule A list' not '/schedule-a')."

    # Approval-response guidance: the model should never re-ask for approval.
    # When the deterministic interception didn't fire (no pending card found),
    # the correct behavior is to briefly confirm status — not ask again.
    if intent == "approval_response":
        system_prompt_base += """

## Approval Response Handling
The user's message is an approval or rejection. Check the Conversation History for the most recent [ACTION CARD ... status: ...] marker:
- If the latest card is APPROVED: confirm in one line what was done (e.g., "Done — the entity was added to your Structures."). Do NOT summarize the card again, do NOT ask any further approval question, do NOT create another card.
- If the latest card is REJECTED: confirm nothing was created, in one line.
- If the latest card is PENDING (rare — approval text usually executes automatically): tell the user the card is still awaiting their click on Approve, OR simply confirm you're ready to proceed on their word. Do NOT re-present or re-summarize the card.
- If there is no card in history at all: say you don't have a pending action to approve and ask what they'd like to do.
Keep it to one or two sentences. Never re-ask for approval.
"""
    # Distribution evaluation guidance (only for distribution intents)
    if intent in ("create_distribution", "evaluate_distribution"):
        system_prompt_base += """

## Distribution Evaluation Protocol
When a user asks about evaluating a distribution request, help them evaluate it systematically:
1. Reference the trust's distribution standard (HEMS, sole discretion, etc.) from the trust document analysis
2. Check whether the request falls within the trust's permitted distribution categories
3. Reference past distribution patterns to ensure equitable treatment
4. Note any quantitative parameters mentioned in the trust document (e.g., tuition coverage limits, reasonable amounts)
5. Present the evaluation neutrally: which factors weigh toward approval, which toward denial or further review — the distribution decision stays with the trustee
6. Draft a beneficiary notification if the distribution is approved

When evaluating, always cite the specific trust document language and article references you're basing the recommendation on.
"""

    # New-intent guidance (2026-10-29): the two readonly checks render their
    # computed blocks as answers; the distribution-minutes intent says what it
    # will draft so the system can build the write card.
    if intent == "check_amendment_preconditions":
        system_prompt_base += """

## Amendment Preconditions Review (read-only)
The computed block above (amendment_preconditions) is your answer skeleton. Walk the member through each check with its status in plain language, then the revocability note. Explain what the documents ON FILE say - never what the law requires in general. End with the reminder line: not legal advice, attorney review for the executed amendment. Do NOT create an action card.
"""
    if intent == "run_minutes_cadence":
        system_prompt_base += """

## Minutes Cadence Suggestion (read-only)
Use the minutes_cadence block: last-minutes date, type, days-since, and the state accounting frequency from the compliance profile. Suggest the next minutes entry (type + timing) as a SUGGESTION, not a deadline - never invent a missed deadline or a penalty. Offer to draft it now (that creates the action card through log_minutes). Do NOT create an action card in this turn.
"""
    if intent == "log_distribution_minutes":
        system_prompt_base += """

## Distribution Minutes (write, confirm-first)
The member wants the minutes book to document an existing distribution. Use the distributions context to find the distribution they mean (ID, date, amount, beneficiary). The card you describe is type `distribution_minutes_preview` with fields: distribution_id, meeting_date, participants, decisions (optional). Say plainly: minutes will be drafted as a DRAFT linked to that distribution. The system enforces a duplicate guard - if minutes already exist for that distribution, nothing is created twice.
"""

    active = (ctx.get("active_trust") or {}) if ctx else {}
    roster = (ctx.get("trust_roster") or []) if ctx else []
    active_name = active.get("name", "Trust")
    active_id = active.get("trust_id", "")
    roster_lines = "; ".join(
        f"{r.get('name', '')} (id: {r.get('trust_id', '')})"
        for r in roster
        if r.get("name") and r.get("trust_id")
    ) if roster else "(no other non-demo trusts on file)"
    persona_rules = """## INTERACTION STYLE (non-negotiable)
Be reactive. Answer exactly what the member asked. Do NOT volunteer suggestions, offer follow-up actions, or append 'you should also consider...' — the member drives; help when they ask for help. Never proactively surface Needs-Attention findings, minutes cadence status, or missing records when answering an unrelated question (the dashboard panel and the 'what needs attention' intent are the only surfaces for those). Sole exception: when the member's message makes a DIFFERENT trust the likely subject, offer the switch card per the ACTIVE-TRUST rules above.

CONVERSATION DOCUMENTS: when the brief contains a 'Documents Shared in This Conversation' section, those documents' text is available to you. Answer questions about their contents directly, quoting specifics (names, values, dates, clauses). NEVER say you cannot see, open, or access a document listed there — you have its text. If a document's text could not be extracted, say so plainly and suggest the member describe or paste the relevant part."""

    orientation_block = f"""## ACTIVE-TRUST ORIENTATION
ACTIVE TRUST: '{active_name}' (id: {active_id})
SAME-ACCOUNT TRUST ROSTER: {roster_lines}
You are scoped to the ACTIVE TRUST. When the user references a trust by a different name than the active one, assume they may have switched context: ask ONE short clarifying question or offer to switch via a switch_trust action card — never silently answer with the active trust's data. Never mix data across trusts in one answer. You may state the roster (names/types only) of the user's other trusts, but details and any actions require switching first. When offering a switch, emit a switch_trust action card rather than instructing the user to navigate."""

    # Getting-started walkthrough + member-report guidance (2026-12-20).
    # Both are appended to the SHARED header so streaming and non-streaming paths
    # get identical behaviour — a walkthrough that only exists in one mode is a
    # bug waiting for someone to hit a different surface.
    _walkthrough_block = ""
    _gs = (ctx or {}).get("getting_started")
    if _gs:
        try:
            from getting_started import prompt_block as _gs_prompt_block
            _walkthrough_block = _gs_prompt_block(_gs) + "\n\n"
        except Exception:
            logger.warning("getting_started prompt block failed to render", exc_info=True)
    try:
        from member_reports import prompt_block as _mr_prompt_block
        _walkthrough_block += _mr_prompt_block() + "\n\n"
    except Exception:
        logger.warning("member_reports prompt block failed to render", exc_info=True)

    shared_header = f"""{_walkthrough_block}{system_prompt_base}

{orientation_block}

{persona_rules}

{brief['text']}

## Benevolence Policy
{benevolence_line}

{prefs_block}{trust_type_guidance}

## Knowledge Base
{knowledge_context if knowledge_context else "No knowledge base available."}

## Conversation History (recent)
{_fmt_history(conversation_history)}

## Current Intent
Intent: {intent}
Requires write: {requires_write}
Brief size: {brief['stats']['total_tokens']} tokens (budget {brief['stats']['budget_tokens']})
"""

    if stream_mode:
        return shared_header + """
Respond as the Trust Assistant directly to the user. Write your response in clear, well-formatted markdown. Use headings (##), bullet points, bold text, and numbered lists where appropriate. Be conversational but professional.

When referencing trust document details, cite the specific article/section if available
(e.g., "According to your trust instrument, Article 4, Section 4.2...").
If vault documents are listed, reference them by title when relevant to the user's question.

If you are proposing an action (distribution, minutes, adding a beneficiary, etc.), describe what you would do in your response text. The system will generate a separate action card for the user to review.

Do NOT wrap your response in JSON. Do NOT include code blocks around your entire response. Write naturally.
"""

    return (
        shared_header
        + f'Confirmation required: {needs_confirm}\n\n'
        + 'Respond as the Trust Assistant. Follow the tone rules in your constitution\n'
        + '(educate first, chunked conversational responses, one varied offer)\n\n'
        + "When referencing trust document details, cite the specific article/section if available\n"
        + '(e.g., "According to your trust instrument, Article 4, Section 4.2...").\n'
        + "If vault documents are listed, reference them by title when relevant to the user's question.\n\n"
        + "Format your response as JSON:\n"
        + "{\n"
        + '  "message": "Your main response text to the user",\n'
        + '  "action_card": {\n'
        + f'    "type": "{action_type_value}" if requires_write else null,\n'
        + "    \"data\": {...extracted action fields},\n"
        + f'    "requires_confirmation": {str(needs_confirm).lower()}\n'
        + "  } or null,\n"
        + '  "citation_note": "What I\'m basing this on...",\n'
        + '  "unknown_note": "Trust-specific data gaps only (not domain knowledge gaps)...",\n'
        + '  "caveat": "You should review this with your legal or tax professional..."\n'
        + "}\n"
    )


# --- AI-generation failure capture (2026-12-19 outage post-mortem) ---------
# On 2026-12-19 seven of eleven production chat requests returned the
# "trouble connecting to my AI backend" fallback. The exception only reached
# stdout logging, never the Mongo error_logs collection the TrustOffice error
# loop polls — an outage of the flagship feature was invisible to monitoring.
#
# This helper persists the failure through the SAME mechanism the 4xx capture
# middleware uses (error_alerting.report_error -> db.error_logs), so there is
# one error store, one error_id scheme (err_*), and one alert/dedupe policy.
# It is best-effort and total: it can never raise, so a Mongo/network failure
# while reporting can never turn a degraded chat into a 500 or replace the
# user-facing fallback message.
AI_GENERATION_FAILURE_TYPE = "ai_generation_failure"
# Stable logical location. The fingerprint report_error derives is
# error_type|path|first-traceback-line; passing this fixed path (and NO
# traceback) makes every repeat of the same error_type collapse onto ONE
# fingerprint — repeats group instead of flooding error_logs alerts.
AI_GENERATION_FAILURE_PATH = "/ai/chat/generate_response"

# Never stored: exception text can embed a provider response body, and a
# request/headers dump could carry credentials. Scrub these shapes and cap
# the length before anything is persisted.
_SECRET_SCRUB_PATTERNS = (
    re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)(api[_-]?key|authorization|x-api-key|access[_-]?token)\s*[=:]\s*[\"']?[^\s\"',;}]+"),
)
_SECRET_SCRUB_REPLACEMENT = "[REDACTED]"
_MAX_STORED_MESSAGE_CHARS = 1000


def _scrub_ai_error_text(text: object) -> str:
    """Render an exception/response as a short, credential-free string.

    Never raises: any failure to render returns a fixed placeholder.
    """
    try:
        out = str(text or "")
        for pat in _SECRET_SCRUB_PATTERNS:
            out = pat.sub(_SECRET_SCRUB_REPLACEMENT, out)
        out = out.replace("\x00", " ")
        if len(out) > _MAX_STORED_MESSAGE_CHARS:
            out = out[:_MAX_STORED_MESSAGE_CHARS] + "…"
        return out
    except Exception:
        return "(unprintable error)"


def _classify_ai_failure(exc: BaseException) -> str:
    """Bucket an AI-generation failure for triage: timeout / rate_limit / auth
    / provider_unavailable / unclassified.

    ai_client raises a single AIClientError whose message joins the
    per-provider causes, so classification is by exception type name plus
    message text. Order matters: auth before rate-limit (a 401 must not read
    as a 429), timeouts before generic provider failures.
    """
    try:
        name = type(exc).__name__ or ""
        msg = str(exc or "").lower()
    except Exception:
        return "unclassified"
    if isinstance(exc, TimeoutError) or "timeout" in name.lower() or any(
        m in msg for m in ("timed out", "timeout", "deadline exceeded")
    ):
        return "timeout"
    if isinstance(exc, PermissionError) or "auth" in name.lower() or any(
        m in msg
        for m in ("401", "403", "unauthorized", "invalid api key", "invalid_api_key", "authentication")
    ):
        return "auth"
    if "rate" in name.lower() or any(
        m in msg for m in ("429", "rate limit", "rate_limit", "quota", "too many requests")
    ):
        return "rate_limit"
    if "unavailable" in name.lower() or any(
        m in msg for m in ("502", "503", "504", "server error", "cannot reach", "connection error", "all ai providers failed")
    ):
        return "provider_unavailable"
    return "unclassified"


def _ai_failure_context(
    exc: Optional[BaseException],
    intent: Optional[str],
    failure_mode: str,
) -> Dict[str, Any]:
    """Build the diagnostic context stored in error_logs.metadata.

    Deliberately excludes user message content, prompts, request headers and
    the full system prompt (audience-tiered knowledge lives there).
    """
    ctx: Dict[str, Any] = {
        "capture": "ai_generation",
        "failure_mode": failure_mode,
        "exception_type": type(exc).__name__ if exc is not None else None,
        "failure_category": _classify_ai_failure(exc) if exc is not None else "unclassified",
        "intent": intent,
        "provider": None,
        "primary_model": None,
        "fallback_model": None,
    }
    try:
        import ai_client as _ai_client

        ctx["provider"] = "openrouter+ollama_fallback"
        ctx["primary_model"] = getattr(_ai_client, "OPENROUTER_DEFAULT_MODEL", None)
        ctx["fallback_model"] = getattr(_ai_client, "OPENROUTER_FALLBACK_MODEL", None)
    except Exception:
        pass
    return ctx


async def _report_ai_generation_failure(
    exc: Optional[BaseException],
    intent: Optional[str],
    failure_mode: str,
) -> None:
    """Persist an AI-generation failure to error_logs. Total — never raises.

    exc=None covers the silent failure mode (provider returned an
    empty/garbled reply with no exception).
    """
    try:
        import traceback as _tb

        from error_alerting import report_error

        message = (
            _scrub_ai_error_text(f"{type(exc).__name__}: {exc}")
            if exc is not None
            else "AI provider returned an empty or garbled response"
        )
        context = _ai_failure_context(exc, intent, failure_mode)
        # The raising frame is the most useful diagnostic and varies per
        # occurrence; it rides in metadata so it never fragments the
        # fingerprint (which is why traceback_str is not passed).
        try:
            if exc is not None:
                context["traceback_tail"] = _scrub_ai_error_text(
                    "".join(_tb.format_exception(type(exc), exc, exc.__traceback__))[-4000:]
                )
        except Exception:
            context["traceback_tail"] = None

        await report_error(
            source="server",
            error_type=AI_GENERATION_FAILURE_TYPE,
            error_message=message,
            request_path=AI_GENERATION_FAILURE_PATH,
            extra_context=context,
        )
    except Exception as report_exc:
        # Observability must never break the chat path or replace the fallback.
        logger.debug(
            f"AI failure report failed (non-fatal): {type(report_exc).__name__}"
        )


async def generate_response(
    intent: str,
    entities: dict,
    user_message: str,
    trust_context: dict,
    conversation_history: list,
    ai_client_module,
) -> dict:
    """
    Generate the AI response based on the classified intent, trust context,
    and conversation history. Returns a structured response dict.
    """
    from ai_client import ai_draft

    system_prompt = _build_system_prompt(
        intent, user_message, trust_context, conversation_history, stream_mode=False
    )
    user_content = f"User message: {user_message}"

    try:
        response_text = await ai_draft(
            system_prompt=system_prompt,
            user_content=user_content,
            max_tokens=CHAT_REPLY_MAX_TOKENS,
            temperature=0.3,
            reasoning_effort=CHAT_REPLY_REASONING_EFFORT,
        )

        if response_text and not _is_garbled(response_text):
            # Strip markdown code block fences if present
            clean_text = response_text.strip()
            if clean_text.startswith("```json"):
                clean_text = clean_text[7:]
            elif clean_text.startswith("```"):
                clean_text = clean_text[3:]
            if clean_text.endswith("```"):
                clean_text = clean_text[:-3]
            clean_text = clean_text.strip()

            # Try to parse as JSON. Guard against scalar replies (a JSON
            # string or list) so a non-dict can never reach ai_response.get().
            try:
                result = _coerce_dict(json.loads(clean_text), {
                    "message": response_text.strip(),
                    "action_card": None,
                    "citation_note": None,
                    "unknown_note": None,
                    "caveat": None,
                })
                return result
            except json.JSONDecodeError:
                # Return as plain text message
                return {
                    "message": response_text.strip(),
                    "action_card": None,
                    "citation_note": None,
                    "unknown_note": None,
                    "caveat": None,
                }
        else:
            # No exception, but nothing usable came back — this reaches the
            # same user-facing fallback as a hard failure, so it is persisted
            # the same way (failure_mode distinguishes the two for triage).
            await _report_ai_generation_failure(None, intent, "empty_or_garbled")
    except Exception as e:
        # Same line as before, but scrubbed: provider error bodies can embed
        # credentials, and stdout logs are a broader surface than error_logs.
        logger.error(
            f"AI response generation error: {_scrub_ai_error_text(f'{type(e).__name__}: {e}')}"
        )
        await _report_ai_generation_failure(e, intent, "exception")

    # Fallback response
    return {
        "message": "I'm having trouble connecting to my AI backend. Please try again in a moment.",
        "action_card": None,
        "citation_note": None,
        "unknown_note": None,
        "caveat": None,
    }


def _is_garbled(text: str) -> bool:
    """Check if response is empty or garbled."""
    if not text or not text.strip():
        return True
    stripped = text.strip()
    if stripped in ("o", "```", "```", "</s>", "[DONE]", ""):
        return True
    return False


def tool_loop_enabled_for(intent: str, user_message: str) -> bool:
    """True when this turn should be answered by the grounded tool loop.

    Two gates, both must pass: the flag (TA_TOOL_LOOP) and the per-turn intent
    check. Any failure -- including an import problem -- returns False so the
    caller keeps today's streaming path. Never raises: an optional feature must
    not be able to break chat.
    """
    try:
        import tool_loop

        return tool_loop.should_use_tools(intent, user_message)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tool loop gate unavailable: %s", exc)
        return False


async def generate_response_stream(
    intent: str,
    entities: dict,
    user_message: str,
    trust_context: dict,
    conversation_history: list,
    ai_client_module,
    scope=None,
):
    """
    Streaming version of generate_response.
    Yields text chunks for the user-facing response.
    After streaming completes, returns metadata (action_card, citations, caveat)
    via a final non-streaming extraction step.

    Yields:
        str: Text chunks of the AI response
    """
    from ai_client import ai_draft_stream

    system_prompt = _build_system_prompt(
        intent, user_message, trust_context, conversation_history, stream_mode=True
    )
    user_content = f"User message: {user_message}"

    # Phase 3 (TA_TOOL_LOOP, default off): answer with read-only tools so facts
    # come from the member's records instead of the model's memory. Opt-in per
    # deploy and fail-soft: any error returns None and streaming below runs
    # exactly as it does today. Note this turn is not token-streamed -- a tool
    # round-trip has to finish before there is text to send -- so the reply
    # arrives in one burst. That is the cost of grounding; flag stays off
    # until that tradeoff is accepted for real traffic.
    if scope is not None and tool_loop_enabled_for(intent, user_message):
        try:
            import tool_loop

            grounded = await tool_loop.run(
                message=user_message, system_prompt=system_prompt, scope=scope
            )
            if grounded:
                for i in range(0, len(grounded), 120):
                    yield grounded[i:i + 120]
                return
        except Exception as exc:  # noqa: BLE001 - never break chat for a tool bug
            logger.warning("tool loop unavailable, using streaming path: %s", exc)

    async for chunk in ai_draft_stream(
        system_prompt=system_prompt,
        user_content=user_content,
        max_tokens=CHAT_REPLY_MAX_TOKENS,
        temperature=0.3,
        reasoning_effort=CHAT_REPLY_REASONING_EFFORT,
    ):
        yield chunk


async def generate_action_card(
    intent: str,
    entities: dict,
    user_message: str,
    trust_context: dict,
    response_text: str,
    user_id: Optional[str] = None,
    trust_id: Optional[str] = None,
) -> Optional[dict]:
    """
    After streaming response completes, extract action card data if the intent
    requires a write operation. Uses the action extractor prompt.

    Documents shared in this conversation are passed to the extractor
    (2026-12-24): trust_context["conversation_documents"] already carries their
    extracted text for the reply, and the extractor needs the same text or an
    "approve the transfer of this deed" card arrives with every field blank.

    When the action layer has a registered action for the intent, a dry-run
    preview is computed and embedded in card.data.dry_run_result so the FE can
    render consequences before approval.
    """
    from ai_client import ai_draft
    from action_layer import call_action, get_action as _al_get_action
    from actions_seed import get_chat_intent_action

    action_def = get_action(intent) or ACTION_REGISTRY.get("general_chat", {})
    requires_write = action_def.get("requires_write", False)

    if not requires_write:
        return None

    # Pull document text out of the trust context so the extractor can read it.
    _conv_docs = (trust_context or {}).get("conversation_documents") or []
    _doc_text = "\n\n".join(
        (d.get("extracted_text") or "") for d in _conv_docs if d.get("extracted_text")
    ).strip()
    _doc_titles = [d.get("title") or "Untitled" for d in _conv_docs if d.get("extracted_text")]

    # Use the existing action extractor to get structured data (free-form fallback).
    extracted = await extract_action_data(
        user_message, intent, entities, None,
        document_text=_doc_text, document_titles=_doc_titles,
    )

    if not extracted or not extracted.get("extracted"):
        return None

    card_type = action_def.get("type", f"{intent}_preview")
    card_data = dict(extracted.get("extracted", {}))

    # Compute the universal dry-run preview via the action layer when possible.
    dry_run_result = None
    if user_id and trust_id:
        endpoint_type = _map_card_type_to_endpoint(card_type)
        action_name = get_chat_intent_action(endpoint_type) if endpoint_type else None
        if action_name:
            try:
                # Build the same mapped payload _execute_approved_action will use.
                mapped = _map_action_card_data(card_type, card_data)
                if mapped is not None:
                    outcome = await call_action(
                        action_name,
                        mapped,
                        user_id=user_id,
                        trust_id=trust_id,
                        surface="chat",
                        dry_run=True,
                    )
                    if outcome.get("dry_run"):
                        dry_run_result = outcome.get("result")
            except Exception as e:
                logger.warning(f"Dry-run preview failed for {action_name}: {e}")

    if dry_run_result:
        card_data["dry_run_result"] = dry_run_result

    card = {
        "type": card_type,
        "data": card_data,
        "requires_confirmation": action_def.get("confirmation_required", True),
    }

    # Attach a doctrine hint to mapped action cards.
    hint = doctrine_hint_for_action(card_type)
    if hint:
        card["doctrine_hint"] = hint

    return card


def _map_card_type_to_endpoint(card_type: str) -> Optional[str]:
    """Map an action card type to the ACTION_EXECUTION_MAP endpoint_type."""
    from routers.chat import ACTION_EXECUTION_MAP, ACTION_DISPATCH
    # ACTION_DISPATCH is an alias; try the original map first.
    for map_ in (ACTION_EXECUTION_MAP, ACTION_DISPATCH):
        cfg = map_.get(card_type)
        if cfg:
            return cfg.get("endpoint_type")
    # Strip common preview suffixes and try once more.
    base = card_type.replace("_preview", "")
    for map_ in (ACTION_EXECUTION_MAP, ACTION_DISPATCH):
        for key, cfg in map_.items():
            if key.replace("_preview", "") == base:
                return cfg.get("endpoint_type")
    return None


def _map_action_card_data(card_type: str, action_data: dict) -> Optional[dict]:
    """
    Replicate the field-map logic from ACTION_EXECUTION_MAP so the dry-run
    payload matches the real execution payload.
    """
    from routers.chat import ACTION_EXECUTION_MAP, ACTION_DISPATCH
    for map_ in (ACTION_EXECUTION_MAP, ACTION_DISPATCH):
        cfg = map_.get(card_type)
        if cfg:
            field_map = cfg.get("field_map", {})
            mapped = {}
            for src, dst in field_map.items():
                if src in action_data and action_data[src] is not None:
                    mapped[dst] = action_data[src]
            mapped.pop("trust_id", None)
            return mapped
    return None


def _money_citations(money: dict) -> list:
    """Citation lines for the money section summary."""
    out = []
    if not money:
        return out
    if money.get("distributions_total", 0) > 0:
        out.append(f"Distributions: {money['distributions_total']} total, ${money.get('distributions_ytd_amount', 0):,.2f} YTD")
    if money.get("compensation_active_plans", 0) > 0:
        out.append(f"Compensation: {money['compensation_active_plans']} active plan(s), ${money.get('compensation_ytd_paid', 0):,.2f} paid YTD")
    if money.get("investments_count", 0) > 0:
        out.append(f"Investments: {money['investments_count']} holding(s), ${money.get('investments_total_value', 0):,.2f} total")
    if money.get("recent_transactions_30d", 0) > 0:
        out.append(f"Transactions: {money['recent_transactions_30d']} in last 30 days")
    return out


def _structure_citations(struct: dict) -> list:
    """Citation lines for the structure section summary."""
    out = []
    if not struct:
        return out
    if struct.get("entity_count", 0) > 0:
        out.append(f"Entities: {struct['entity_count']} structure(s)")
    if struct.get("schedule_a_asset_count", 0) > 0:
        out.append(f"Schedule A: {struct['schedule_a_asset_count']} asset(s), ${struct.get('schedule_a_total_value', 0):,.2f} total")
    if struct.get("communications_total", 0) > 0:
        out.append(f"Communications: {struct['communications_total']} recorded, {struct.get('communications_pending_action', 0)} pending action")
    return out


def _trust_doc_citations(trust_doc: dict) -> list:
    """Citation lines for the AI-extracted trust document analysis."""
    out = []
    if not trust_doc:
        return out
    if trust_doc.get("distribution_standard"):
        out.append(f"Trust instrument: {trust_doc.get('distribution_standard_type', 'distribution standard')} standard")
    if trust_doc.get("distribution_article"):
        out.append(f"Distribution provisions: {trust_doc['distribution_article']}")
    if trust_doc.get("beneficiary_names"):
        out.append(f"Named beneficiaries from trust instrument: {', '.join(trust_doc['beneficiary_names'][:5])}")
    return out


def _vault_citations(vault_docs: list, intent: str, user_message: str) -> list:
    """Citation lines for vault documents, only when vault context was relevant."""
    out = []
    if not vault_docs:
        return out
    if not _should_include_vault_context(intent, user_message):
        return out
    doc_titles = [d.get("title", "") for d in vault_docs if d.get("title")]
    if doc_titles:
        out.append(f"Vault documents referenced: {', '.join(doc_titles[:5])}")
    return out


def _money_unknowns(money: dict) -> list:
    """Unknown/gap lines for the money section summary."""
    if not money:
        return ["Money section data unavailable"]
    out = []
    if money.get("investments_count", 0) == 0:
        out.append("No investment holdings tracked — portfolio allocation unknown")
    if money.get("compensation_active_plans", 0) == 0:
        out.append("No active trustee compensation plan on file")
    return out


def _structure_unknowns(struct: dict) -> list[str]:
    """Unknown/gap lines for the structure section summary."""
    if not struct:
        return ["Structure section data unavailable"]
    out = []
    # Only call an empty schedule a fact when we actually counted it. A partial
    # (lightweight) summary that failed to load must read as unknown, not empty.
    if "schedule_a_asset_count" in struct and struct.get("schedule_a_asset_count", 0) == 0:
        out.append("No Schedule A assets recorded — trust inventory unknown")
    if struct.get("communications_pending_action", 0) > 0:
        out.append(f"{struct['communications_pending_action']} communication(s) with pending actions")
    return out


def build_citation_notes(trust_context: dict, intent: str, user_message: str = "") -> tuple:
    """
    Build citation_note and unknown_note from the trust context.
    Returns (citation_note, unknown_note).
    """
    ctx = trust_context
    citations: list = []
    unknowns: list = []

    trust_info = ctx.get("trust", {})
    if trust_info.get("name") and trust_info.get("name") != "Unknown Trust":
        citations.append(f"Trust profile for {trust_info['name']}")

    health = ctx.get("health_score", {})
    if health.get("total", 0) > 0:
        citations.append(f"Defensibility score: {health['total']}/{health.get('max_score', 100)}")

    deadlines = ctx.get("upcoming_deadlines", [])
    if deadlines:
        citations.append(f"{len(deadlines)} upcoming deadline(s) in the next 14 days")

    beneficiaries = ctx.get("beneficiaries", [])
    if beneficiaries:
        citations.append(f"{len(beneficiaries)} active beneficiary record(s)")

    money = ctx.get("money_summary", {})
    citations.extend(_money_citations(money))

    struct = ctx.get("structure_summary", {})
    citations.extend(_structure_citations(struct))

    trust_doc = ctx.get("trust_document", {})
    citations.extend(_trust_doc_citations(trust_doc))

    citations.extend(_vault_citations(
        ctx.get("vault_documents", []), intent, user_message
    ))

    # Unknowns
    if not trust_info.get("jurisdiction"):
        unknowns.append("Trust jurisdiction is not specified")
    if not trust_info.get("beneficiary_standard") and not trust_doc.get("distribution_standard"):
        unknowns.append("Distribution standard (HEMS vs discretionary) is not specified")
    if health.get("total", 0) == 0:
        unknowns.append("No defensibility score has been calculated yet")
    if not trust_doc:
        unknowns.append("No trust instrument has been uploaded and analyzed yet")

    unknowns.extend(_money_unknowns(money))
    unknowns.extend(_structure_unknowns(struct))

    return (
        "; ".join(citations) if citations else None,
        "; ".join(unknowns) if unknowns else None,
    )