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
    #
    # 2026-12-19 fix: the object is excluded when it names an ARTEFACT the
    # assistant legitimately CAN produce without an execution — a record, card,
    # preview, draft, form, request, entry, list or profile. "I've created the
    # beneficiary record, ready for your approval" is honest: it created a
    # pending action card, not a beneficiary. Without this exclusion the guard
    # rewrote correct pending-approval replies into the canned "I haven't added
    # or changed any beneficiary yet" non-answer, destroying real answers.
    re.compile(
        r"\b(?:added|created|saved|updated|changed|removed|deleted)\b"
        r"[^.!?\n]{0,60}\b(?:beneficiary|beneficiaries)\b"
        r"(?!\s*(?:record|records|card|cards|preview|draft|form|request|entry|list|profile|change))",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:added|created|saved|updated|changed|removed|deleted|appointed)\b"
        r"[^.!?\n]{0,60}\b(?:successor\s+trustee|trustee\s+role|trustee)\b"
        r"(?!\s*(?:record|records|card|cards|preview|draft|form|request|entry|list|profile|change))",
        re.IGNORECASE,
    ),
    # State-change claim: "your sister is now a beneficiary". The "now" is what
    # makes it a claim of a change; without it the sentence is a plain statement
    # of existing fact ("your mother is a beneficiary of this trust, which
    # affects how it's recorded") and must not be rewritten. 2026-12-20.
    re.compile(
        r"\b(?:is|are)\s+now\s+(?:a\s+|an\s+)?(?:beneficiary|beneficiaries|successor\s+trustee|trustee)\b",
        re.IGNORECASE,
    ),
]

# The honest forms. Each target gets a contextually accurate correction.
_HONEST_FORMS = {
    "nothing_changed": (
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


def _select_honest_form(text: str = "", action_type: str | None = None) -> str:
    """Whole-reply fallback, used only when stripping leaves nothing useful.

    The choice is driven by `action_type` — what the turn actually proposed —
    never by scanning `text`. Scanning the bad text was the original defect: a
    reply that rambled about Vault files got the Vault template even when the
    user had asked about beneficiaries, and vice versa. `text` is kept only as a
    last-resort hint for callers that have no action type.
    """
    key = (action_type or "").lower()
    if key in ("beneficiary", "beneficiaries", "add_beneficiary", "remove_beneficiary"):
        return _HONEST_FORMS["beneficiary"]
    if key in ("trustee", "successor_trustee", "update_trustee"):
        return _HONEST_FORMS["trustee"]
    if key in ("alert", "clear_alert", "resolve_alert"):
        return _HONEST_FORMS["alert"]
    if key:
        # A known action type that isn't one of the above: the generic form is
        # accurate without inventing a subject we don't know.
        return _HONEST_FORMS["nothing_changed"]

    # No action type. Fall back to a hint from the text, but only for the
    # unambiguous nouns — the old "role" check was broad enough to catch
    # "the trustee's role in distributions" and misfile a distribution answer.
    low = (text or "").lower()
    if "beneficiary" in low or "beneficiaries" in low:
        return _HONEST_FORMS["beneficiary"]
    if "successor trustee" in low:
        return _HONEST_FORMS["trustee"]
    if "alert" in low:
        return _HONEST_FORMS["alert"]
    return _HONEST_FORMS["nothing_changed"]


def _claim_spans(text: str) -> list[tuple[int, int]]:
    """Character spans of every phantom-claim match that survived the filters.

    Guidance and negation are filtered out exactly as before, so the two
    directions this guard is tested in are unchanged — this only exposes WHERE
    the surviving claims are, so the rewrite can be surgical.
    """
    spans: list[tuple[int, int]] = []
    for rx in _CAPABILITY_CLAIMS:
        for match in rx.finditer(text):
            if _is_guidance_not_claim(text, match.start()):
                continue
            if _is_negated_not_claim(text, match.start()):
                continue
            spans.append((match.start(), match.end()))
    return spans


def capability_claim_detected(text: str) -> bool:
    """True when assistant text claims a completed vault/document/alert action."""
    if not text:
        return False
    return bool(_claim_spans(text))


def _strip_claim_sentences(text: str) -> str:
    """Remove only the sentences that carry a phantom claim; keep the rest.

    The previous behaviour replaced the ENTIRE reply with a canned paragraph.
    That is why a perfectly good distribution answer came back as "I haven't
    added or changed any beneficiary yet": one wrong sentence erased seven right
    ones, and the model then echoed that non-answer forward into later turns.

    False claims still cannot survive — they are deleted, not softened — but the
    member keeps whatever the assistant got right. Returns "" when nothing
    substantive remains, and the caller falls back to the whole-reply form.

    Markdown list items and paragraphs are treated as sentence boundaries too, so
    a bulleted answer loses the bad bullet instead of the whole list.
    """
    if not text:
        return ""
    spans = _claim_spans(text)
    if not spans:
        return text

    # Split on sentence enders AND on line breaks, keeping the separators by
    # rebuilding from spans rather than from a regex split.
    boundaries = [0]
    for m in re.finditer(r"(?<=[.!?])(\s+)|(\n+)", text):
        boundaries.append(m.end())
    boundaries.append(len(text))

    kept: list[str] = []
    for i in range(len(boundaries) - 1):
        start, end = boundaries[i], boundaries[i + 1]
        chunk = text[start:end]
        if not chunk.strip():
            kept.append(chunk)
            continue
        # Drop the chunk if any surviving claim overlaps it.
        if any(not (s >= end or e <= start) for s, e in spans):
            continue
        kept.append(chunk)

    residual = "".join(kept)
    # Collapse the whitespace left behind by the removed sentences.
    residual = re.sub(r"[ \t]{2,}", " ", residual)
    residual = re.sub(r"\n{3,}", "\n\n", residual)
    residual = re.sub(r"^\s*[-*•]\s*$", "", residual, flags=re.MULTILINE)
    residual = residual.strip()

    # Under ~40 characters of real content there is nothing worth keeping; the
    # caller should show the whole-reply form instead of a dangling fragment.
    if len(re.sub(r"\s+", "", residual)) < 40:
        return ""
    return residual


def _honest_note(action_type: str | None = None) -> str:
    """One short, true sentence to accompany a surgically-stripped reply."""
    key = (action_type or "").lower()
    if key in ("beneficiary", "beneficiaries", "add_beneficiary", "remove_beneficiary"):
        return "To be clear: no beneficiary change has been saved yet — that only happens when you approve the action card."
    if key in ("trustee", "successor_trustee", "update_trustee"):
        return "To be clear: no trustee change has been saved yet — that only happens when you approve the action card."
    if key in ("alert", "clear_alert", "resolve_alert"):
        return "To be clear: no alert has been cleared yet — that needs your approval or a dismissal in the app."
    return "To be clear: nothing was saved — that only happens when you approve the action card."


# 2026-12-19: a verb like "remove"/"change" followed by "beneficiary" is only a
# phantom-claim when it reads as COMPLETED ("I removed your nephew", "your nephew
# has been removed"). The same words are ordinary guidance in modal/infinitive
# form ("to remove your nephew...", "if you want to remove him...", "can I change
# the trust to remove my nephew?", "how do I remove a beneficiary?"). Answering a
# question about removing a beneficiary is the assistant's job; rewriting that
# answer into "I haven't added or changed any beneficiary yet" destroys a correct
# reply and tells the member nothing. Python's re has no variable-width
# lookbehind, so the context is inspected per match instead.
_GUIDANCE_PREFIXES = (
    "to ", "how to ", "how do i ", "how can i ", "how would i ", "how does ",
    "whether ", "if you ", "if i ", "if the ", "if a ", "if he ", "if she ",
    "can i ", "can you ", "can we ", "could i ", "could you ", "would i ",
    "would you ", "should i ", "should you ", "may i ", "might ", "do i ",
    "does the ", "does a ", "will i ", "will the ", "want to ", "wanted to ",
    "need to ", "needs to ", "plan to ", "planning to ", "able to ", "trying to ",
    "help you ", "lets you ", "let you ", "allows you ", "allow you ",
    "you can ", "you could ", "you would ", "you may ", "you might ",
)

# 2026-12-19 (second false positive, found in a later live run): the guard was
# flagging NEGATED statements — "Nothing has changed for your beneficiaries",
# "I have not added or updated any beneficiary" — as completed-write claims, then
# rewriting them into ... a statement that nothing changed. The reply was already
# making the honest assertion; the guard mangled it. A negated verb cannot be a
# claim of completion, so a negation in the same clause clears it.
_NEGATION_MARKERS = (
    "not ", "n't ", "nothing ", "never ", "no ", "none ", "neither ", "nor ",
    "without ", "unable ",
)


def _is_guidance_not_claim(text: str, verb_start: int) -> bool:
    """True when the verb at `verb_start` sits in modal/infinitive guidance."""
    # Look back to the start of the sentence (bounded window — the guard must
    # stay cheap and must never scan the whole reply for context).
    window_start = max(0, verb_start - 48)
    prefix = text[window_start:verb_start].lower()
    # Cut at sentence/clause boundaries so a previous clause cannot lend its
    # modal mood to this verb.
    for boundary in (". ", "? ", "! ", "; ", "\n"):
        cut = prefix.rfind(boundary)
        if cut != -1:
            prefix = prefix[cut + len(boundary):]
    tail = prefix.rstrip()
    return any(tail.endswith(p.rstrip()) for p in _GUIDANCE_PREFIXES)


def _is_negated_not_claim(text: str, verb_start: int) -> bool:
    """True when a negation in the SAME clause governs this verb.

    "Nothing has changed for your beneficiaries" and "I have not added or updated
    any beneficiary" assert that NO write happened. Treating them as completed
    claims made the guard rewrite an already-honest sentence. The negation must
    be in the same clause, so "Nothing else changed. I added a beneficiary." is
    still caught.
    """
    window_start = max(0, verb_start - 64)
    prefix = text[window_start:verb_start].lower()
    for boundary in (". ", "? ", "! ", "; ", ", but ", "\n"):
        cut = prefix.rfind(boundary)
        if cut != -1:
            prefix = prefix[cut + len(boundary):]
    return any(m in f"{prefix} " for m in _NEGATION_MARKERS)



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
        # Sync-only contract (2026-12-02 review blocker b): this function never
        # runs the async ledger lookup itself — a nested asyncio.run inside
        # FastAPI's running loop always raised RuntimeError and silently
        # degraded every post-approval claim to the honest form after a real
        # write. Async callers pre-verify via verify_claim_against_ledger()
        # and pass an {"success": True, ...} envelope when a receipt exists;
        # anything that reaches here without one is rewritten.
        # Ledger lookup failure must never let a phantom claim through.
        #
        # 2026-12-20: the rewrite is surgical. Replacing the ENTIRE reply with a
        # canned paragraph erased correct answers wholesale — a distribution
        # question came back as "I haven't added or changed any beneficiary yet"
        # — and the model then copied that non-answer forward into later turns.
        # Now only the sentences carrying the phantom claim are removed; a short
        # true note is appended, chosen from `action_type` (what the turn
        # proposed) rather than from the bad text.
        stripped = _strip_claim_sentences(text)
        note = _honest_note(action_type)
        if stripped:
            return f"{stripped}\n\n{note}", True
        return _select_honest_form(text, action_type), True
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


# ---------------------------------------------------------------------------
# Phantom action-card claims (2026-12-28).
#
# Root cause this fixes (client report, 2026-12-28): a member asked where to
# add a property and the assistant answered with "I've prepared the card
# below" / "I've prepared the asset record below" -- while the turn emitted
# NO action_card at all (done payload action_card=null, nothing persisted).
# Reproduced 2 of 3 runs. The member then hunted for a card that did not
# exist, on a question they had already found confusing. Same failure class as
# the Jerel vault claim: telling a member a thing exists when it does not.
#
# Why the existing guard misses it: `_CAPABILITY_CLAIMS` deliberately EXCLUDES
# artefact words (record/card/preview/draft) so that honest pending-approval
# replies ("I created the beneficiary record, ready for your approval") are not
# rewritten. That exclusion is correct when a card really was emitted -- and
# wrong when none was. So this check is deliberately separate and only fires
# on evidence, not on wording alone.
# ---------------------------------------------------------------------------
_CARD_PROMISED = [
    # "I've prepared the card below", "I have prepared an asset record below"
    re.compile(
        r"\b(?:i(?:'ve|\s+have)?\s+)?prepared\s+(?:the|an?|your)\s+"
        r"[^.!?\n]{0,40}?\b(?:card|record|preview)\b",
        re.IGNORECASE,
    ),
    # "the card below", "the action card underneath", "see the card"
    re.compile(
        r"\b(?:the|this|that|my)\s+(?:action\s+)?card\s+"
        r"(?:below|underneath|beneath|here)\b",
        re.IGNORECASE,
    ),
    # "approve as-is" / "approve it as it stands" -- only meaningful if a card
    # is on screen. Excluded when framed as a question ("want me to...?") by
    # the caller, which passes card_present=True for genuine offers.
    re.compile(
        r"\bapprove\s+(?:it\s+)?as[- ]is\b",
        re.IGNORECASE,
    ),
]

# A sentence that ASKS rather than asserts does not promise a card.
_ASK_FRAMING = re.compile(
    r"(?:\?\s*$)|\b(?:want me to|shall i|should i|would you like me to|"
    r"can i|may i|do you want me to)\b",
    re.IGNORECASE,
)


def _card_claim_sentences(text: str) -> list[str]:
    """Sentences that assert a card/record already exists on screen."""
    if not text:
        return []
    hits = []
    for chunk in re.split(r"(?<=[.!?])\s+|\n+", text):
        if not chunk.strip():
            continue
        if _ASK_FRAMING.search(chunk):
            continue  # an offer, not a claim
        for pat in _CARD_PROMISED:
            if pat.search(chunk):
                hits.append(chunk)
                break
    return hits


def phantom_card_detected(text: str, *, card_present: bool) -> bool:
    """True when the reply asserts a card is on screen but none was emitted."""
    if card_present:
        return False
    return bool(_card_claim_sentences(text))


def strip_phantom_card_claims(text: str, action_type: str | None = None) -> str:
    """Remove sentences claiming a card exists when none was emitted.

    Keeps the rest of the answer intact -- the same surgical principle as
    _strip_claim_sentences: a wrong sentence must not erase seven right ones.
    Returns "" when nothing substantive remains.
    """
    if not text:
        return ""
    bad = set(_card_claim_sentences(text))
    if not bad:
        return text
    kept = [c for c in re.split(r"(?<=[.!?])\s+|\n+", text) if c not in bad]
    out = " ".join(c.strip() for c in kept if c.strip())
    return out.strip()
