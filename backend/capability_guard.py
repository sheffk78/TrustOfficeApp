"""No-fabricated-capability guard (Day-0 audit, contract Rules 3/6).

Root cause this fixes: the Trust Assistant must never claim, in plain text,
an action that has no execution path. The canonical failure (Jerel Kratt,
2026-11-05): he asked the assistant to "move the Schedule A to the vault" and
the assistant replied as though it had done it. There is no backend write for
that, so nothing happened and the member chased a phantom record. Same for
"clean up the alerts" -- the client-computed inline alerts had no durable
resolution path until the Day-0 fix.

This module is the lightweight reply-builder check: it scans assistant text
for completed-action claims about the Vault / documents / alerts and, when
the turn produced no execution_result, rewrites the message to the honest
form. Regex-based and dependency-free so it can be unit-tested in isolation.

It is NOT a substitute for the action layer -- it is the last line of defence
that keeps the member from being told a false thing. The system prompt
(backend/prompts/chat_system_core.md) carries the same rule up front.
"""
import re

# ---------------------------------------------------------------------------
# Completed-action claims about the Vault / documents / alerts.
#
# These patterns target PAST-TENSE / COMPLETED phrasing ("moved ... to the
# vault", "is now in the vault", "cleaned up the alerts"). Legitimate
# guidance ("upload it in the Vault page", "the Vault shows uploaded
# documents", "I've prepared an action card") does not match, so the guard
# does not fire on honest replies.
# ---------------------------------------------------------------------------
_CAPABILITY_CLAIMS = [
    # "<verb> ... to/in the vault" (the Jerel failure mode).
    re.compile(
        r"\b(?:moved|placed|uploaded|added|saved|put|stored|dropped|filed|archived)\b"
        r"[^.!?\n]{0,80}\b(?:to|in(?:to)?)\s+(?:the\s+)?(?:document\s+)?vault\b",
        re.IGNORECASE,
    ),
    # "is/are now in the vault".
    re.compile(
        r"\b(?:is|are)\s+(?:now\s+)?in\s+(?:the\s+)?(?:document\s+)?vault\b",
        re.IGNORECASE,
    ),
    # "<verb> ... document/file/pdf" (a claimed file the assistant cannot
    # produce in plain text). "card" is excluded so "created a document
    # upload card" (an honest pre-action statement) does not trip it.
    re.compile(
        r"\b(?:created|uploaded|added|saved|put|stored|filed|generated)\b"
        r"[^.!?\n]{0,40}\b(?:document|file|pdf)\b(?!\s*(?:upload\s+)?card)",
        re.IGNORECASE,
    ),
    # Alert housekeeping claims ("cleaned up the alerts", "resolved the
    # alerts") -- the inline alerts had no durable path before Day-0.
    re.compile(
        r"\b(?:cleaned\s+up|cleared|resolved|taken\s+care\s+of|handled)\b"
        r"[^.!?\n]{0,60}\b(?:the\s+)?alerts?\b",
        re.IGNORECASE,
    ),
    # Completed write claims about beneficiaries / trustees / roles.
    # These require a matching action_executions row; without it the claim is
    # rewritten by apply_capability_guard.
    re.compile(
        r"\b(?:added|created|saved|updated|changed|removed|deleted)\b"
        r"[^.!?\n]{0,60}\b(?:beneficiary|beneficiaries)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:added|created|saved|updated|changed|removed|deleted|appointed)\b"
        r"[^.!?\n]{0,60}\b(?:successor\s+trustee|trustee\s+role|trustee)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:is|are)\s+(?:now\s+)?(?:a\s+)?(?:beneficiary|successor\s+trustee|trustee)\b",
        re.IGNORECASE,
    ),
]

# The honest forms. Each target gets a contextually accurate correction.
_HONEST_FORMS = {
    "default": (
        "I can't move files into the Vault directly - the Vault holds documents "
        "you upload, and Schedule A assets live on the Schedule A page "
        "(/schedule-a). Nothing was changed. To add a document, upload it in the "
        "Vault page; to record a Schedule A asset, approve an action card and "
        "I'll create it."
    ),
    "beneficiary": (
        "I haven't added or changed any beneficiary yet — that only happens "
        "when you approve the action card below. Nothing was saved."
    ),
    "trustee": (
        "I haven't updated any trustee or successor trustee yet — that only happens "
        "when you approve the action card below. Nothing was saved."
    ),
    "alert": (
        "I haven't cleared or resolved any alerts — that requires approving the "
        "action card or dismissing the alert in the app. Nothing was changed."
    ),
}


def _select_honest_form(text: str) -> str:
    low = text.lower()
    if "beneficiary" in low:
        return _HONEST_FORMS["beneficiary"]
    if "trustee" in low or "successor" in low or "role" in low:
        return _HONEST_FORMS["trustee"]
    if "alert" in low:
        return _HONEST_FORMS["alert"]
    return _HONEST_FORMS["default"]


def capability_claim_detected(text: str) -> bool:
    """True when assistant text claims a completed vault/document/alert action."""
    if not text:
        return False
    return any(rx.search(text) for rx in _CAPABILITY_CLAIMS)


def apply_capability_guard(
    text: str,
    execution_result: dict | None = None,
    *,
    conversation_id: str | None = None,
    action_type: str | None = None,
    action_data: dict | None = None,
) -> tuple[str, bool]:
    """Return ``(text, flagged)``.

    When ``execution_result`` is a successful envelope, the turn DID execute
    something, so a claim about it is legitimate and the text is untouched.
    Otherwise a detected claim is rewritten to the honest form.

    For beneficiary/trustee/role completion claims, an async ledger check
    is available via verify_claim_against_ledger() if a DB lookup is needed.
    This sync guard is the fast path; callers that have the ledger row already
    should pass it in ``execution_result``.

    Call-site contract (2026-12-02 adversarial review blocker fix): this
    function is sync and MUST NOT try to run the async receipt lookup itself —
    a nested asyncio.run inside FastAPI's running event loop always raises
    RuntimeError, which silently degraded every post-approval claim to the
    honest form (false "Nothing was saved" after a real write). Async callers
    pre-verify: if capability_claim_detected(text) and there is no successful
    execution_result for the turn, call await verify_claim_against_ledger(...)
    first and pass an {"success": True, ...} envelope when a receipt exists.
    """
    if not text:
        return text, False
    if execution_result and execution_result.get("success"):
        return text, False
    if capability_claim_detected(text):
        # For claim classes backed by a ledger, try the async receipt check
        # synchronously when possible.  This keeps the existing call sites
        # sync-safe; callers running in an async context should call
        # verify_claim_against_ledger themselves before invoking the guard.
        if conversation_id and action_type and action_data is not None:
            try:
                import asyncio
                row = asyncio.run(
                    verify_claim_against_ledger(conversation_id, action_type, action_data)
                )
                if row:
                    return text, False
            except RuntimeError:
                # Already inside an event loop: can't run nested. Fall back to
                # honest form; async callers should pre-verify.
                pass
            except Exception:
                # Any ledger lookup failure must not let a phantom claim through.
                pass
        return _select_honest_form(text), True
    return text, False


async def verify_claim_against_ledger(
    conversation_id: str,
    action_type: str,
    action_data: dict,
) -> bool:
    """
    True if a completed action_executions row exists for this exact claim.
    Used after capability_claim_detected() to avoid rewriting legitimate
    completion text when the ledger already verified the write.
    """
    from action_execution_ledger import find_execution_for_claim
    row = await find_execution_for_claim(conversation_id, action_type, action_data or {})
    return bool(row)
