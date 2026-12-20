"""Member reports from chat land in the SAME error log the Auto-Error-Fixer watches.

Jeff 2026-12-20: "Can we turn trust assistant to have the ability to receive
complaints... or point out bugs or issues so if someone is in trust assistant and
they're explaining that they're unable to do something... trust assistant [could]
send that bug through our bug system so that the error gets sent to us that we can
get the information that we need so that we can work on fixing it."

Design constraint: do not build a second bug system. There is already
`db.error_logs` with a public rate-limited intake (routers/error_log.py) and the
Auto-Error-Fixer cron (`~/.hermes/scripts/trustoffice-error-orchestrator.py`) that
polls it every 30 minutes with a 24h deadline. Member reports go in there, shaped
so the existing loop treats them as real work:

  * error_type is "member_report" prefixed by category.
  * metadata carries the conversation excerpt, the screen, and what they were
    trying to do — the information needed to actually reproduce and fix it.
  * the fingerprint is per (user, category, normalised message), not the default
    sha1(type|path|traceback). Member reports have no traceback, so the default
    would collide every member's bug in a category onto one fingerprint and the
    orchestrator would surface only the first member's text. See
    error_alerting.report_error(fingerprint_override=...).

Two limits worth knowing, both enforced OUTSIDE this module and therefore not
guaranteed by it:

  * The orchestrator's is_noise() substring-matches error text against known noise
    patterns ("not authenticated", "field required", ...). A member quoting the
    error they see on screen can therefore be classified as noise and dropped. The
    orchestrator is instructed to short-circuit on error_type starting with
    "member_report"; if that check is ever removed, reports quoting error text go
    quiet again. Storing metadata.noise_class=None does NOT prevent this — the
    classifier runs on the message text, not on the stored field.
  * Discord rendering of member text is not markdown-escaped by error_alerting.

What this module does NOT do: call the public HTTP endpoint. It writes through the
same normalization path the endpoint uses, so an in-process report and a browser
report produce identical records, without needing an auth token to call ourselves.
"""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

MEMBER_REPORT_TYPE = "member_report"


def _m(item: Any, key: str) -> Any:
    """Read a field from a history entry that may be a dict OR an object.

    Production passes plain dicts (routers/chat.py builds history_for_ai from
    conversation["messages"], which are dicts); the wiring tests pass objects. Both
    must work — see the AttributeError regression documented in
    _file_member_report_if_reported.
    """
    if isinstance(item, dict):
        return item.get(key)
    return getattr(item, key, None)

# Categories keep the bug list triageable instead of one undifferentiated pile.
CATEGORIES = {
    "bug": "member_report:bug",
    "cannot_complete": "member_report:cannot_complete",
    "complaint": "member_report:complaint",
    "confusing": "member_report:confusing_ux",
    "data_wrong": "member_report:data_wrong",
}

# Phrases indicating a FAILURE rather than a question.
#
# This is a GATE, not a hint: routers/chat.py files a report when the intent
# classifier says report_issue OR this returns True. So precision matters more than
# recall here — the classifier is the primary detector and this is the backstop.
#
# An earlier version used bare substrings ("can't", "cannot", "wrong", "error",
# "failed", "stuck", "confusing"). In a trust-administration product those are
# ordinary vocabulary: "is it wrong to name my spouse as sole trustee?" and "what
# happens if a beneficiary cannot be located?" were both filed as bugs and paged
# the team. Every one of those was a real question from a paying member.
#
# The rule now: the phrase must describe the SOFTWARE failing to act, not the
# member's legal situation or their own uncertainty. Bare "can't"/"cannot" are
# excluded deliberately — too often "I can't remember my EIN".
_BUG_SIGNALS = (
    # explicit malfunction
    "not working", "doesn't work", "does not work", "won't work", "wont work",
    "isn't working", "is not working", "stopped working",
    "broken", "is broken", "bug", "glitch", "buggy",
    # the UI refusing an action the member took
    "won't let me", "wont let me", "won't allow me", "wont allow me",
    "keeps failing", "keeps erroring", "errors out", "error message",
    "spins", "spinning", "spins forever", "hangs", "keeps loading",
    "never loads", "never saves", "won't save", "wont save", "not saving",
    "didn't save", "didnt save", "won't load", "wont load",
    "nothing happens", "does nothing", "doesn't do anything",
    "no response", "not responding", "crashed", "crash", "freezes", "frozen",
    "keeps kicking me out", "blank screen", "white screen",
    # the member's data looks wrong (not their legal question)
    "shows the wrong", "wrong total", "wrong number", "wrong amount",
    "incorrect total", "incorrect amount", "numbers are wrong",
    "isn't right", "is not right", "doesn't match", "does not match",
    "lost my changes", "lost my data",
    # explicit complaint
    "this is frustrating", "so frustrating", "really annoying",
    "looks wrong", "look wrong", "amounts are wrong",
    # the UI blocking a member who did what it asked
    "field required", "says required", "required but i", "required but filled",
    "says it's required", "says its required", "validation error",
)

# "can't <verb>" is a report ONLY when the verb is an action the software performs.
# "I can't create minutes" is a malfunction; "I can't remember my EIN" is a person
# asking where something is. Bare "can't" was in the original list and filed both.
# Note "find the <object>" is excluded on purpose: the software does not fetch
# objects, so "I can't find the vault" is navigation confusion, not a failure.
_CANT_ACTION_RE = re.compile(
    r"\b(?:can'?t|cannot|unable to|won'?t (?:let me|allow me))\s+"
    r"(?:create|save|upload|add|delete|remove|edit|update|open|close|sign|"
    r"download|print|export|import|submit|send|generate|log ?in|log ?out|"
    r"access|view)\b"
)

# Question openers that mean "I'm asking", even when a weak signal appears later.
# Checked first, and they win: "is it wrong to..." is a question about the law.
_QUESTION_OPENERS = (
    "is it ", "is a ", "what is", "what are", "what happens", "what if",
    "how do", "how can", "how does", "how should", "should i", "can i",
    "do i ", "does a", "does my", "are there", "am i ", "when should",
    "why does", "why is", "where is", "where do", "where can", "who is",
)


def looks_like_report(user_message: Optional[str]) -> bool:
    """True when the message describes the software failing, not a question.

    Deliberately precise: a false positive pages the team AND files a member's
    legal question as a bug, which is both noise and a small betrayal of trust.
    The intent classifier is the primary detector; this is the backstop for
    complaint-shaped text it misses.
    """
    text = (user_message or "").strip().lower()
    if not text:
        return False
    if any(text.startswith(q) for q in _QUESTION_OPENERS):
        return False
    if any(sig in text for sig in _BUG_SIGNALS):
        return True
    return bool(_CANT_ACTION_RE.search(text))


def categorize(user_message: str, model_category: Optional[str] = None) -> str:
    """Resolve the report category, preferring the model's judgement."""
    if model_category in CATEGORIES:
        return model_category
    text = (user_message or "").lower()
    if "wrong" in text or "incorrect" in text or "doesn't match" in text:
        return "data_wrong"
    if "confus" in text:
        return "confusing"
    # "I can't find X" is navigation confusion, not an action the software blocked.
    # Checked before the bare "can't" rule below, which would otherwise claim it as
    # cannot_complete.
    if "can't find" in text or "cant find" in text or "cannot find" in text:
        return "confusing"
    if any(s in text for s in ("can't", "cannot", "unable", "won't let me", "wont let me")):
        return "cannot_complete"
    if any(s in text for s in ("frustrating", "annoying", "upset", "ridiculous")):
        return "complaint"
    return "bug"


# --- PII redaction -----------------------------------------------------------
# Member text is read by an automated agent and posted to Discord, so identifiers
# must not survive. An earlier version only caught hyphenated SSNs and unseparated
# 9+ digit runs, which missed the way people actually type these: spaced SSNs,
# parenthesised phones, grouped card numbers, EINs with a dash, and dates of birth.
_PII_PATTERNS = (
    # SSN: 123-45-6789, 123 45 6789, 123456789
    (re.compile(r"\b\d{3}[- ]\d{2}[- ]\d{4}\b"), "[redacted-ssn]"),
    # EIN: 12-3456789
    (re.compile(r"\b\d{2}-\d{7}\b"), "[redacted-ein]"),
    # Card: 16 digits, optionally grouped in 4s
    (re.compile(r"\b(?:\d{4}[- ]?){3}\d{4}\b"), "[redacted-card]"),
    # Phone: (123) 456-7890, 123-456-7890, 123 456 7890, +1 1234567890
    (re.compile(r"(?:\+?1[-. ]?)?\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b"), "[redacted-phone]"),
    # Date of birth: 04/12/1978, 4-12-78, 1978-04-12
    (re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b"), "[redacted-date]"),
    (re.compile(r"\b\d{4}[/-]\d{1,2}[/-]\d{1,2}\b"), "[redacted-date]"),
    # Email
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[redacted-email]"),
    # Long digit runs (account numbers) — after the specific patterns above
    (re.compile(r"\b\d{9,}\b"), "[redacted-number]"),
)

# Markdown headings make error_alerting._redact_knowledge_sections blank the body
# (it treats "## Knowledge Base" and friends as injected context and replaces the
# whole section). A member pasting a page or writing a heading would erase their
# own report, so neutralise heading markers while keeping the words.
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)


def _scrub(text: str, limit: int) -> str:
    """Trim and redact PII before the text reaches the error log and Discord."""
    text = (text or "")[:limit]
    text = _HEADING_RE.sub("", text)
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def report_fingerprint(user_id: Optional[str], category: str, user_message: str) -> str:
    """Per-member, per-problem fingerprint.

    Same member reporting the same problem again within the dedupe window folds
    into one report; a different member with the same words gets their own record
    with their own text. That is the property the orchestrator needs: it freezes
    error_message at first sight for a fingerprint, so a shared fingerprint means
    every member after the first is invisible.
    """
    normalised = " ".join((user_message or "").lower().split())[:200]
    raw = f"{MEMBER_REPORT_TYPE}|{user_id or 'anonymous'}|{category}|{normalised}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


async def file_report(
    *,
    user_id: Optional[str],
    user_message: str,
    category: Optional[str] = None,
    screen: Optional[str] = None,
    conversation_excerpt: Optional[str] = None,
    assistant_reply: Optional[str] = None,
    attempted_action: Optional[str] = None,
) -> Dict[str, Any]:
    """File a member report through error_alerting.report_error.

    Returns the report fingerprint, category, and whether the dedupe layer folded
    it into an existing report.

    Note there is no `db` argument: storage is owned entirely by
    error_alerting.report_error, which is the single writer to db.error_logs.
    """
    cat = categorize(user_message, category)
    now = datetime.now(timezone.utc)

    description = _scrub(user_message, 1500)
    excerpt = _scrub(conversation_excerpt or "", 3000)

    extra_context: Dict[str, Any] = {
        "source": "trust_assistant",
        "category": cat,
        "reported_by": user_id or "anonymous",
        "screen": screen,
        "attempted_action": attempted_action,
        "conversation_excerpt": excerpt,
        "assistant_reply": _scrub(assistant_reply or "", 1500),
    }

    from error_alerting import report_error

    result = await report_error(
        source="trust_assistant",
        error_type=CATEGORIES[cat],
        error_message=description,
        request_path=screen,
        request_method="CHAT",
        user_id=user_id,
        extra_context=extra_context,
        alert=True,
        severity="warning",
        fingerprint_override=report_fingerprint(user_id, cat, user_message),
    )

    logger.info(
        "member report filed: fp=%s category=%s duplicate=%s",
        result.get("fingerprint"), cat, result.get("duplicate"),
    )
    return {
        "id": result.get("fingerprint") or "",
        "category": cat,
        "created_at": now.isoformat(),
        "duplicate": bool(result.get("duplicate")),
    }


def prompt_block() -> str:
    """Instructions for the Assistant on how to handle a member's problem.

    NOTE ON OWNERSHIP: filing is done by code before the model runs
    (routers/chat.py _file_member_report_if_reported). The model is not responsible
    for filing and must not claim to have done it — it has no way to know whether
    the report was filed, deduped, or suppressed. Its job is to respond helpfully
    and tell the member a person will review it.
    """
    return "\n".join([
        "## When a member reports a problem",
        "",
        "If the member says something is broken, won't let them do something, looks",
        "wrong, or they're clearly frustrated, the report is already being logged for",
        "the team automatically. You do not need to file anything, and you cannot",
        "verify that it was filed.",
        "",
        "So:",
        "1. Acknowledge the specific problem in plain language. Never claim you have",
        "   fixed it, and never say it is resolved — you cannot see their screen or",
        "   run their account actions.",
        "2. Ask ONE clarifying question only if you genuinely cannot tell what they",
        "   tried. Otherwise move on to helping.",
        "3. Tell them a person will review it. Do not promise a fix time.",
        "4. If a workaround exists that you are CONFIDENT about, offer it as a",
        "   workaround. Never invent one, and never guess that a setting exists.",
        "",
        "Distinguish these carefully:",
        "- 'Where is the minutes button?' — a question. Answer it.",
        "- 'I click Create Minutes and it spins forever' — a bug. Help, and say a",
        "  person will look at it.",
        "- 'Is it wrong to name my spouse as sole trustee?' — a legal question about",
        "  their trust. Answer it. This is NOT a bug report.",
        "",
        "Never ask for SSNs, account numbers, or full dates of birth in chat.",
    ])
