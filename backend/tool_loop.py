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


def _flag_on() -> bool:
    return str(os.environ.get("TA_TOOL_LOOP", "")).strip().lower() in {
        "1", "true", "yes", "on",
    }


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
        payload: Dict[str, Any] = {
            "temperature": temperature,
            "tools": tool_surface.TOOL_SCHEMAS,
        }
        # Only the first round may call tools; the second must answer.
        if step == MAX_STEPS - 1:
            payload["tool_choice"] = "none"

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
        if not calls:
            text = (msg.get("content") or "").strip()
            return text or None

        if step == MAX_STEPS - 1:
            # Told not to call tools, still called them: take whatever prose we
            # got rather than looping again.
            text = (msg.get("content") or "").strip()
            return text or None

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
