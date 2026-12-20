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

  * error_type is "member_report" prefixed by category. The loop's classifier only
    auto-dismisses known 4xx *rejection* shapes and anything carrying
    metadata.noise_class, so a member report matches neither and cannot be
    silently discarded. That is deliberate: a member telling us they cannot do
    something IS a real signal, not noise.
  * metadata carries the conversation excerpt, the screen, and what they were
    trying to do — the information needed to actually reproduce and fix it.

What this module does NOT do: call the public HTTP endpoint. It writes through the
same normalization path the endpoint uses, so an in-process report and a browser
report produce identical records, without needing an auth token to call ourselves.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

MEMBER_REPORT_TYPE = "member_report"

# Categories keep the bug list triageable instead of one undifferentiated pile.
CATEGORIES = {
    "bug": "member_report:bug",
    "cannot_complete": "member_report:cannot_complete",
    "complaint": "member_report:complaint",
    "confusing": "member_report:confusing_ux",
    "data_wrong": "member_report:data_wrong",
}

# Phrases that indicate a member is reporting a problem rather than asking a
# question. Used as a DETECTION HINT for the model, not a gate: the model makes
# the final call, because "I can't find the minutes button" is a question and
# "I can't create minutes, it errors every time" is a bug, and only reading the
# whole sentence distinguishes them.
_BUG_SIGNALS = (
    "not working", "doesn't work", "does not work", "won't work", "wont work",
    "can't", "cannot", "unable to", "broken", "error", "errors out",
    "won't let me", "wont let me", "keeps failing", "failed", "freezes",
    "does nothing", "doesn't do anything", "does not do anything",
    "nothing happens", "no response", "not responding",
    "spins", "spinning", "spins forever", "hangs", "keeps loading",
    "never loads", "never saves", "won't save", "wont save",
    "crash", "bug", "glitch", "stuck", "won't load", "wont load",
    "wrong", "incorrect", "not saving", "didn't save", "lost my",
    "this is frustrating", "annoying", "confusing", "can't find",
)


def looks_like_report(user_message: str) -> bool:
    """Cheap pre-filter so the prompt can ask for a report when it's warranted.

    Biased toward false positives on purpose: asking "want me to send this to the
    team?" when they were only mildly confused is a harmless extra question.
    Missing a real bug report means a paying member hit a wall alone.
    """
    text = (user_message or "").lower()
    return any(sig in text for sig in _BUG_SIGNALS)


def categorize(user_message: str, model_category: Optional[str] = None) -> str:
    """Resolve the report category, preferring the model's judgement."""
    if model_category in CATEGORIES:
        return model_category
    text = (user_message or "").lower()
    if "wrong" in text or "incorrect" in text:
        return "data_wrong"
    if "confus" in text or "can't find" in text or "cannot find" in text:
        return "confusing"
    if "can't" in text or "cannot" in text or "unable" in text:
        return "cannot_complete"
    return "bug"


def _scrub(text: str, limit: int) -> str:
    """Trim and redact obvious PII before it reaches the error log.

    The error log is read by an automated agent and surfaced in Discord, so it is
    not the place for SSNs or full account numbers. Reports need the shape of the
    problem, not the member's identifiers.
    """
    text = (text or "")[:limit]
    text = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[redacted-ssn]", text)
    text = re.sub(r"\b\d{9,}\b", "[redacted-number]", text)
    return text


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

    Returns the fingerprint, category, and whether the dedupe layer folded it into
    an existing report.

    Note there is no `db` argument: storage is owned entirely by
    error_alerting.report_error, which is the single writer to db.error_logs. Taking
    a db handle and then ignoring it would imply this module controls persistence
    when it deliberately does not.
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
        # Explicitly not noise: a member hitting a wall is signal, not chatter.
        "noise_class": None,
    }

    # Route through error_alerting.report_error rather than inserting directly.
    # That single path already owns the err_* id scheme, the redaction pass, the
    # dedupe fingerprint and the Discord alerting policy — the codebase's own
    # comment calls it "one error store, one error_id scheme, one alert/dedupe
    # policy". Hand-rolling an insert here would have made a second, subtly
    # different error store, which is exactly the maintenance tax Jeff wants
    # avoided.
    from error_alerting import report_error

    result = await report_error(
        source="trust_assistant",
        error_type=CATEGORIES[cat],
        error_message=description,
        request_path=screen,
        request_method="CHAT",
        user_id=user_id,
        extra_context=extra_context,
        # Page the team: a member who cannot complete a task is worth a ping.
        alert=True,
        severity="warning",
    )

    logger.info(
        "member report filed: fp=%s category=%s user=%s duplicate=%s",
        result.get("fingerprint"), cat, user_id, result.get("duplicate"),
    )
    return {
        "id": result.get("fingerprint") or f"mem_{uuid.uuid4().hex[:12]}",
        "category": cat,
        "created_at": now.isoformat(),
        "duplicate": bool(result.get("duplicate")),
    }


def confirmation_message(category: str, report_id: str) -> str:
    """What the member sees. Honest about what happens next, no false promises."""
    short = report_id[:8]
    by_cat = {
        "bug": "I've logged this as a bug for our team.",
        "cannot_complete": "I've logged this — not being able to finish this step is exactly what we need to know about.",
        "complaint": "I've recorded your feedback for our team.",
        "confusing": "I've flagged this as confusing — that's useful for us to fix.",
        "data_wrong": "I've logged that something looks incorrect so our team can check it.",
    }
    return (
        f"{by_cat.get(category, 'I have logged this for our team.')} "
        f"Reference {short}. "
        "If it's blocking something important, you can also reach the team directly."
    )


def prompt_block() -> str:
    """Instructions for the Assistant on when and how to file a report."""
    return "\n".join([
        "## Reporting bugs and complaints (member reports)",
        "",
        "Members will hit bugs. When they say something is broken, isn't working,",
        "won't let them do something, looks wrong, or they're clearly frustrated —",
        "that is a bug report, and it needs to reach the team. Do not just apologise",
        "and move on; an apology that never reaches an engineer is a lost signal.",
        "",
        "How to handle it:",
        "1. Acknowledge the specific problem in plain language. Never claim you have",
        "   fixed it or that it is now resolved — you cannot see their screen or run",
        "   their account actions.",
        "2. Ask ONE clarifying question only if you genuinely cannot determine what",
        "   they tried. Otherwise file it.",
        "3. Tell them you are logging it for the team. Be honest that a person will",
        "   review it; do not promise a fix time.",
        "4. If a workaround exists that you are CONFIDENT about, offer it as a",
        "   workaround. Never invent one, and never guess that a setting exists.",
        "",
        "Distinguish these carefully:",
        "- 'Where is the minutes button?' — a question. Answer it. Not a bug.",
        "- 'I click Create Minutes and it spins forever' — a bug. File it.",
        "- 'This app is confusing' — vague; ask which part is confusing first,",
        "  then file it as confusing_ux.",
        "",
        "Never file a report containing SSNs or account numbers; ask them to leave",
        "those out. Never invent details about their account in the report.",
    ])
