"""Bounded tool loop for the Trust Assistant (Phase 3).

Design constraints, all deliberate:

* ONE tool round-trip. Not an agent that keeps calling tools until it feels
  done. Round 2 is a plain completion with a hard rule: answer from what you
  were given, or say what is missing. Bounded cost, bounded latency, no
  runaway loops.
* READ-ONLY. The only tools reachable are tool_surface's five readers.
* FLAGGED. Nothing calls this unless TA_TOOL_LOOP is on. Default off, so a
  deploy cannot change behaviour without an explicit env change.
* FAIL-SOFT. Any provider error, malformed response, or unknown tool returns
  None so the caller uses today's path unchanged. A tool loop that can break
  chat is worse than no tool loop.
* Scope is server-derived. The model never sees a user_id or trust_id.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List, Optional

import tool_surface
from tool_surface import Scope

logger = logging.getLogger(__name__)

MAX_STEPS = 2          # exactly one tool round-trip
MAX_TOOL_CALLS = 4     # tools honoured per round
MAX_RESULT_CHARS = 4000  # total tool payload handed back to the model

CONDUCT = """You are the Trust Assistant for TrustOffice.

You have read-only access to this member's trust records through tools. Use them
instead of guessing. Specifically:

- Anything about what the trust OWNS, OWES, or must FILE: call a tool and answer
  from the result. Never invent a figure, date, asset, or clause.
- Anything about what the trust DOCUMENT SAYS: call search_trust_document and
  quote the passage you were given, with its article reference. If the search
  returns nothing, say the document does not appear to address it — do not
  supply a plausible-sounding clause.
- If a tool returns an error or no document, say plainly what you could not
  check. Do not narrate the tool call.

You cannot change anything. If the member asks you to change, add, delete, or
file something, tell them what the change involves and that it needs their
approval in the app. Never claim you performed an action you did not perform.

Be brief. Answer the question, then stop. No preamble, no offers of further
help, no restating what you did."""


FINAL_ROUND_RULE = (
    "Answer the member now, in plain prose, using the tool results above. "
    "Do not call a tool again. Do not output any XML, tags, or tool-call "
    "syntax of any kind — no <invoke>, no <parameter>, no function call "
    "blocks. If the results do not answer the question, say what you could "
    "not check and stop."
)

# Anything matching these in a final-round answer is a leaked tool-call
# template, not prose. Shipping one to the member is a defect.
_TOOL_MARKUP = (
    "<invoke",
    "</invoke",
    "<parameter",
    "</parameter",
    "<function_calls",
    "<antml:",
    "<tool_call",
)


def _looks_like_tool_markup(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _TOOL_MARKUP)


def _flag_on() -> bool:
    return str(os.environ.get("TA_TOOL_LOOP", "")).strip().lower() in {
        "1", "true", "yes", "on",
    }


# ---------------------------------------------------------------------------
# Which turns may use the loop.
# ---------------------------------------------------------------------------
# The loop answers in ONE burst instead of streaming token by token, and it can
# only see the five read-only readers. So it must never run on a turn where
# either of those is wrong for the member:
#
#   * Action intents. "Add an asset", "log minutes", "schedule a task" end in an
#     approval card built by the deterministic path. The loop has no write tool
#     and returns prose, so letting it take those turns would swallow the
#     approval card and tell the member their change happened when it did not.
#     Same for anything that opens a card: compliance, deadlines, financial
#     overview, funding prep.
#   * Untopical turns. A greeting, a thank-you, or general conversation does not
#     need a tool, and paying a burst-only reply for "hi" is a visible
#     regression from the token-by-token stream the member sees today.
#
# What is left is exactly what grounding is FOR: questions about this member's
# own records and documents. Those get an answer built from real rows or an
# honest "I could not check".
GROUNDED_INTENTS = {
    "ask_knowledge",      # includes what-does-my-trust-say questions
}

# Intents that ALWAYS keep the deterministic path, even when the member's wording
# happens to contain a record phrase. This set is checked first and is not
# overridable, because "what are my deadlines this month?" classifies as
# check_deadlines and renders a deadline card -- letting the marker list win that
# turn would replace the card with prose.
#
# review_document lives here, not in GROUNDED_INTENTS, even though it reads like
# document Q&A: action_registry maps it to a vault LOCATOR CARD ("find the trust
# document"). Grounding it would swap that card for prose. The asymmetry decides
# it -- an un-streamed answer costs a little polish, a swallowed card tells the
# member something happened that did not.
#
# Mirrors chat_service.ACTION_INTENTS; tests/test_tool_loop_gating.py asserts it
# stays a superset so the two cannot drift apart silently.
DETERMINISTIC_INTENTS = frozenset({
    "add_asset", "contribute_asset", "update_asset", "log_minutes",
    "create_distribution", "evaluate_distribution", "create_beneficiary",
    "create_class_beneficiary", "remove_class_beneficiary", "update_beneficiary",
    "remove_beneficiary", "send_certificate", "cancel_distribution",
    "upload_document", "setup_compensation", "record_compensation_payment",
    "add_investment", "schedule_task", "add_transaction", "change_settings",
    "create_entity", "review_document", "dismiss_alert", "recommend_action",
    "check_deadlines", "health_check",
    "check_amendment_preconditions", "run_minutes_cadence",
    "log_distribution_minutes", "guided_minutes",
    "report_issue", "prepare_funding",
    "ask_document", "check_compliance", "financial_overview",
    "change_brief", "deadline_inbox", "weekly_digest",
    # Live metals valuation (2026-12-28): a price lookup must be deterministic.
    # Letting the tool loop "decide" whether to price a holding risks it
    # answering with a remembered figure instead of a retrieved one.
    "value_metals",
    # Crisis turns go to the fiduciary escalation path, never to a records lookup.
    # "my trustee just died, what do I do?" contains a record marker, so without
    # this the loop would answer it as a document question.
    "emergency",
})

# Wording that overrides everything else and keeps the escalation path, whatever
# the classifier returned. A records lookup is the wrong answer to a death, a
# fraud, or a lawsuit, and it is the one mistake here with real stakes.
CRISIS_MARKERS = (
    "died", "death", "passed away", "incapacity", "incapacitated",
    "fraud", "fraudulent", "theft", "stolen", "stole", "steal", "stealing",
    "unauthorized",
    "lawsuit", "litigation", "subpoena", "court order",
    "audit", "creditor claim", "exploitation", "foreclosure",
    "emergency", "urgent", "police", "law enforcement",
    "adult protective", "threatened", "dispute",
)

# Phrases that mean the member is asking about THEIR OWN paperwork, whatever
# the classifier decided. Mirrors chat_service.VAULT_TRIGGER_KEYWORDS, kept
# local so tool_loop has no import cycle into the 3.5k-line chat_service.
RECORD_QUESTION_MARKERS = (
    "my trust", "my document", "my declaration", "my certificate",
    "schedule a", "my assets", "my trustees", "my beneficiary", "my beneficiaries",
    "trust document", "trust instrument", "my vault", "my deadline",
    "my minutes", "my distribution", "my account", "in my trust",
    "does my trust", "what does my trust",
)


def should_use_tools(intent: Optional[str], message: Optional[str]) -> bool:
    """True only when a grounded answer is the right answer for this turn.

    Deliberately conservative: a False here costs one ordinary streamed reply,
    while a wrongly-True swallows an approval card or un-streams a greeting.
    """
    # Deterministic intents win outright. Order matters: this check comes first
    # so a record-ish phrase inside a write request cannot divert an action card.
    if intent in DETERMINISTIC_INTENTS:
        return False
    # Crisis wording wins over the record markers below, whatever the classifier
    # said. Checked before the marker list for the same reason: the stakes of a
    # missed escalation are not comparable to a slower answer.
    lowered = (message or "").lower()
    if any(marker in lowered for marker in CRISIS_MARKERS):
        return False
    if intent in GROUNDED_INTENTS:
        return True
    return any(marker in lowered for marker in RECORD_QUESTION_MARKERS)


def enabled() -> bool:
    """Single source of truth for the flag."""
    return _flag_on()


def _post(model: str, messages: List[Dict[str, Any]], **kwargs: Any) -> Dict[str, Any]:
    """One non-streaming chat completion. Imported lazily to keep tests offline."""
    from openrouter_client import _call_openrouter_raw

    return _call_openrouter_raw(model, messages, **kwargs)


async def run(
    message: str,
    system_prompt: str,
    scope: Scope,
    model: Optional[str] = None,
    temperature: float = 0.3,
) -> Optional[str]:
    """Answer `message` using tools, or return None to fall back to today's path."""
    if not enabled():
        return None

    if model is None:
        from ai_client import AI_PRIMARY_MODEL as model

    messages: List[Dict[str, Any]] = [
        {"role": "system", "content": f"{CONDUCT}\n\n{system_prompt}".strip()},
        {"role": "user", "content": message},
    ]

    for step in range(MAX_STEPS):
        last = step == MAX_STEPS - 1
        payload: Dict[str, Any] = {"temperature": temperature}

        if last:
            # Final round answers in prose. `tools` is OMITTED, not disabled
            # with tool_choice="none" — with the schemas still present and
            # tool_choice="none", deepseek-v4.1-flash emits its raw tool-call
            # template as plain text (<invoke>/<parameter> blocks), which the
            # loop then returned verbatim and the UI rendered to the member.
            # Reproduced 3/3 against prod on 2026-12-28. Removing the schemas
            # and stating the rule in prose was clean 6/6 in the same probe.
            messages.append({"role": "user", "content": FINAL_ROUND_RULE})
        else:
            payload["tools"] = tool_surface.TOOL_SCHEMAS

        try:
            resp = _post(model, messages, **payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("tool loop: provider call failed: %s", exc)
            return None

        # Accept either the raw message dict or a full completion envelope, so
        # this stays correct whether _post is the real client or a test double.
        msg = resp
        try:
            if "choices" in resp:
                msg = resp["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            msg = resp
        if not isinstance(msg, dict):
            logger.warning("tool loop: malformed response")
            return None

        calls = msg.get("tool_calls") or []
        if not calls or last:
            text = (msg.get("content") or "").strip()
            if not text:
                return None
            if _looks_like_tool_markup(text):
                # Never ship a tool-call template as an answer; fall back to
                # the plain streaming path instead.
                logger.warning("tool loop: final answer contained tool markup, discarded")
                return None
            return text

        messages.append({
            "role": "assistant",
            "content": msg.get("content") or "",
            "tool_calls": calls,
        })

        budget = MAX_RESULT_CHARS
        for call in calls[:MAX_TOOL_CALLS]:
            fn = (call.get("function") or {})
            name = fn.get("name") or ""
            try:
                args = json.loads(fn.get("arguments") or "{}")
                if not isinstance(args, dict):
                    args = {}
            except (json.JSONDecodeError, TypeError):
                args = {}

            result = await tool_surface.dispatch(name, args, scope)
            blob = json.dumps(result, default=str)
            if len(blob) > budget:
                blob = json.dumps(
                    {"truncated": True, "note": "tool result trimmed", "data": blob[:budget]}
                )
            budget = max(0, budget - len(blob))

            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id") or name,
                "name": name,
                "content": blob,
            })

    return None
