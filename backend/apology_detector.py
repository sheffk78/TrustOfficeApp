"""
apology_detector.py — Apology-loop detector for the Trust Assistant.

Counts consecutive apology/deflection phrases in assistant turns within a
single conversation.  When N consecutive turns open with an apology (or
contain only apology+deflection content without forward progress), the
detector flags the session.  Wired into chat telemetry as
`consecutive_apology_count`.
"""
import re
from typing import List, Dict, Any

# ---------------------------------------------------------------------------
# Apology / deflection patterns
# ---------------------------------------------------------------------------
_APOLOGY_PATTERNS = [
    re.compile(
        r"\b(my\s+apologies|i\s+apologize|apologize|i['’]m\s+sorry|sorry\s+(about|for)|"
        r"apologies\s+(for|that)|i\s+regret|please\s+accept\s+my\s+apologies|sorry)\b",
        re.IGNORECASE,
    ),
]

# Content that is purely meta / deflection (no forward progress)
_DEFLECTION_MARKERS = [
    re.compile(
        r"\b(let\s+me\s+know\s+if\s+(there['’]s|you\s+need)|"
        r"feel\s+free\s+to\s+reach\s+out|"
        r"i\s+understand\s+your\s+frustration|"
        r"thank\s+you\s+for\s+your\s+patience)\b",
        re.IGNORECASE,
    ),
]

_PROGRESS_MARKERS = [
    re.compile(
        r"\b(here\s+is|here\s+are|i\s+have\s+(created|added|updated|drafted)|"
        r"action\s+card|approve|i\s+can\s+help\s+you\s+(with|by)|"
        r"to\s+do\s+this|step\s+1|first\s+step)\b",
        re.IGNORECASE,
    ),
]

# Threshold: N consecutive apology turns triggers telemetry escalation
DEFAULT_APOLOGY_THRESHOLD = 3


def _contains_apology(text: str) -> bool:
    if not text:
        return False
    return any(rx.search(text) for rx in _APOLOGY_PATTERNS)


def _is_deflection_only(text: str) -> bool:
    """True when the reply is mostly apology/deflection with no forward progress."""
    if not text:
        return False
    has_deflection = any(rx.search(text) for rx in _DEFLECTION_MARKERS)
    has_progress = any(rx.search(text) for rx in _PROGRESS_MARKERS)
    # If it contains apology patterns and no clear progress markers,
    # treat as deflection-heavy.
    if _contains_apology(text) and not has_progress:
        return True
    return has_deflection and not has_progress


def detect_apology_loop(messages: List[Dict[str, Any]], threshold: int = DEFAULT_APOLOGY_THRESHOLD) -> Dict[str, Any]:
    """
    Scan a conversation's messages and return apology-loop state.

    Returns:
        {
            "max_consecutive_apologies": int,
            "current_streak": int,
            "loop_detected": bool,
            "turns": List[int],        # message indices where apologies occurred
            "threshold": int,
        }
    """
    max_streak = 0
    current_streak = 0
    apology_turns: List[int] = []

    for idx, msg in enumerate(messages):
        if msg.get("role") != "assistant":
            # Do NOT reset the streak on user turns. In a real conversation
            # every assistant reply is followed by a user message, so resetting
            # here caps max_streak at 1 forever and the detector can never fire
            # (regression introduced 2026-12-08 in fc69a7a; it silently
            # disabled F15 for exactly the dispersed apology loops it exists to
            # catch — user complains, apology, user complains, apology).
            continue
        content = msg.get("content", "")
        if _contains_apology(content) or _is_deflection_only(content):
            current_streak += 1
            apology_turns.append(idx)
            if current_streak > max_streak:
                max_streak = current_streak
        else:
            current_streak = 0

    return {
        "max_consecutive_apologies": max_streak,
        "current_streak": current_streak,
        "loop_detected": max_streak >= threshold,
        "turns": apology_turns,
        "threshold": threshold,
    }


def update_apology_telemetry_payload(telemetry: Dict[str, Any], messages: List[Dict[str, Any]], threshold: int = DEFAULT_APOLOGY_THRESHOLD) -> Dict[str, Any]:
    """Merge apology-loop counters into a chat_telemetry document."""
    loop_state = detect_apology_loop(messages, threshold=threshold)
    telemetry["consecutive_apology_count"] = loop_state["max_consecutive_apologies"]
    telemetry["apology_loop_detected"] = loop_state["loop_detected"]
    telemetry["apology_turn_indices"] = loop_state["turns"]
    return telemetry
