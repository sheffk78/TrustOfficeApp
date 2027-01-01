"""
Global error alerting service for TrustOffice backend.

Provides:
- `report_error(...)`: async function that logs an error with full context and
  sends a Discord alert via `discord_service.notify_alert`.
- A simple in-memory dedupe cache so identical errors (same fingerprint) are
  only alerted once within a 5-minute window. This prevents Discord spam when
  a route is failing on every request.

The fingerprint is built from the error type + the request path + the first
line of the traceback, which is usually enough to group identical failures
without merging unrelated ones.

Usage from server.py:

    from error_alerting import report_error, ErrorReporter
    ...
    @app.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        return await ErrorReporter.handle_uncaught(request, exc)

Frontend errors are reported via the /api/report-error endpoint (see
routers/error_reports.py), which calls `report_error` with the client payload.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import traceback
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional, TYPE_CHECKING

import httpx

from discord_service import notify_alert
from database import db

if TYPE_CHECKING:
    # Import only for type-checking to avoid pulling FastAPI/Starlette into
    # module import time for callers that only need `report_error`.
    from starlette.requests import Request
    from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Rate-limiting / dedupe
# ---------------------------------------------------------------------------

# Fingerprints of recently-alerted errors -> last alerted unix timestamp.
# We keep this in-process; restarts reset it, which is fine: a restart is
# itself a signal that the error stream has stopped, and we want fresh alerts
# after a deploy.
_ALERT_CACHE: Dict[str, float] = {}
_DEDUPE_WINDOW_SECONDS = 300  # 5 minutes

# Cap the cache size so a runaway loop with unique messages can't grow it
# unbounded. After this many distinct fingerprints we start evicting the
# oldest entries.
_MAX_CACHE_SIZE = 1024


def _prune_cache() -> None:
    """Drop entries older than the dedupe window; enforce size cap."""
    now = time.time()
    cutoff = now - _DEDUPE_WINDOW_SECONDS
    # Drop expired entries
    expired = [k for k, ts in _ALERT_CACHE.items() if ts < cutoff]
    for k in expired:
        del _ALERT_CACHE[k]
    # If still too big, evict the oldest by timestamp
    if len(_ALERT_CACHE) > _MAX_CACHE_SIZE:
        # Sort by timestamp ascending and drop the oldest surplus
        sorted_items = sorted(_ALERT_CACHE.items(), key=lambda kv: kv[1])
        for k, _ in sorted_items[: len(_ALERT_CACHE) - _MAX_CACHE_SIZE]:
            del _ALERT_CACHE[k]


def _fingerprint(error_type: str, path: str, tb_first_line: str) -> str:
    """Build a stable fingerprint for dedupe. Returns a hex digest."""
    raw = f"{error_type}|{path}|{tb_first_line}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _is_duplicate(fingerprint: str) -> bool:
    """Return True if this fingerprint was alerted within the dedupe window."""
    now = time.time()
    last = _ALERT_CACHE.get(fingerprint)
    if last is not None and (now - last) < _DEDUPE_WINDOW_SECONDS:
        return True
    _ALERT_CACHE[fingerprint] = now
    _prune_cache()
    return False


# ---------------------------------------------------------------------------
# Stale-bundle detection
# ---------------------------------------------------------------------------

# The current deployed frontend bundle hash. Set via env var so Railway can
# inject it at deploy time. When set, frontend errors with a different bundle
# hash in their stack trace are silently suppressed (the user's browser is
# caching an old JS bundle — the fix is already live, they just need a refresh).
_CURRENT_BUNDLE_HASH = os.environ.get("FRONTEND_BUNDLE_HASH", "").strip()

import re as _re
_BUNDLE_HASH_RE = _re.compile(r"main\.([a-f0-9]+)\.js")


def _extract_bundle_hash(stack_trace: str) -> str:
    """Extract the frontend bundle hash from a stack trace, if present."""
    if not stack_trace:
        return ""
    m = _BUNDLE_HASH_RE.search(stack_trace)
    return m.group(1) if m else ""


def _is_stale_bundle(stack_trace: str) -> bool:
    """True if the error came from an old (non-current) frontend bundle."""
    if not _CURRENT_BUNDLE_HASH:
        return False  # Can't determine — don't suppress
    bundle = _extract_bundle_hash(stack_trace)
    if not bundle:
        return False  # No bundle hash in stack — server error or non-JS error
    return bundle != _CURRENT_BUNDLE_HASH


# ---------------------------------------------------------------------------
# Local-dev traceback detection (2026-10-18)
# ---------------------------------------------------------------------------
# A deployed traceback lives inside the Railway container (/app/...). Paths
# pointing at personal machines (/Users/<name>/, /home/<name>/, C:\Users\,
# /opt/homebrew — macOS-only) mean the error fired on a local dev server
# that loaded this module and shares prod Mongo + the webhook. Dev-machine
# noise must never page agents or Discord as a production incident.
# Verified 2026-10-18: a local bridge dev-server error paged six agent
# sessions + ~5 Discord alerts while production was healthy the whole time.
# Everything is still logged and stored (forensics intact) — only paging is
# gated. 405-on-live-route drift detection is untouched: that gate keys on
# status+message, this one on stack path provenance.
_LOCAL_PATH_SIGNS = (
    "/Users/",       # macOS home dirs
    "/home/",        # Linux home dirs
    "C:\\Users\\",   # Windows user dirs
    "/opt/homebrew", # macOS ARM Homebrew (never exists in the Linux container)
)


def _is_local_dev_traceback(stack_trace: str) -> bool:
    """True if the traceback's file paths come from a workstation, not the
    deployed container. Conservative by design: only recognizable personal-
    machine path prefixes count."""
    if not stack_trace:
        return False
    return any(sign in stack_trace for sign in _LOCAL_PATH_SIGNS)


def _is_unverifiable_report(
    traceback_str: Optional[str],
    request_path: Optional[str],
    user_id: Optional[str],
    bundle_hash: str,
) -> bool:
    """True when an error report cannot be tied to any deployable context.

    Suppression rule (fail-closed): ALL four of stack trace, URL/path,
    user_id, and bundle_hash must be missing/empty. Any one of them present
    means the report is debuggable or attributable and must alert normally.

    Examples that MUST still alert:
      - stack && url present (bundle_hash anything)
      - bundle_hash empty but stack+url present (debuggable)
      - user_id present with empty bundle_hash (attributable logged-in session)
    """
    return all(
        not (v or "").strip()
        for v in (traceback_str, request_path, user_id, bundle_hash)
    )


# ---------------------------------------------------------------------------
# Transient Mongo connection-blip suppression (2026-11-26)
# ---------------------------------------------------------------------------
# Background/integration call sites report Mongo connection errors directly
# (empty stack trace, empty URL, no user_id). A transient blip self-heals in
# seconds, but the alert fires AFTER recovery — pure alert noise. The alert
# pipeline itself is correct; this gate suppresses the page ONLY when a live
# ping at report time proves Mongo is actually reachable (blip already healed).
# If the ping FAILS the alert fires unchanged — dedupe already prevents storms.

_CONN_FAIL_TYPES = (
    "ConnectionError",
    "ServerSelectionTimeoutError",
    "AutoReconnect",
    "ConnectionFailure",
)


def _is_mongo_connection_alert(error_type: str, error_message: str) -> bool:
    """True if this is a Mongo connection failure (as opposed to some other
    ConnectionError, e.g. an upstream HTTP connection)."""
    if error_type not in _CONN_FAIL_TYPES:
        return False
    # "ConnectionError" is generic — require a Mongo provenance marker in the
    # message. The other three types are pymongo-specific and unambiguous.
    if error_type == "ConnectionError":
        return "mongo" in (error_message or "").lower()
    return True


async def _mongo_live_ping() -> bool:
    """Probe Mongo reachability with a 3s-bounded ping. False on any failure —
    never raise, never block the report path for long."""
    try:
        import asyncio

        await asyncio.wait_for(db.command("ping"), timeout=3.0)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Knowledge-context redaction (WingPoint isolation, 2026-10-30)
# ---------------------------------------------------------------------------
# Error paths (error_logs documents, Discord embeds, Hermes webhook payloads)
# must never become an exfiltration surface for audience-tiered knowledge.
# The chat system prompt embeds an injected knowledge slice; a chat handler
# crash would otherwise carry the whole slice (potentially WingPoint-only
# doctrine) into a broadly readable surface gated by nobody's audience grant.
# Redact those sections wherever full prompts/contexts are stored or forwarded.

_KNOWLEDGE_SECTION_HEADER = "## Knowledge Base"


def _redact_knowledge_sections(text: Optional[str]) -> Optional[str]:
    """Replace injected knowledge-context sections with a length marker.

    Finds `## Knowledge Base ... (up to the next '## ' heading or end)` and any
    `### <topic>`/`### FTS: <title>` blocks, and replaces them with
    '[KNOWLEDGE-CONTEXT REDACTED nchars]'. Idempotent and safe on None/empty.
    """
    if not text:
        return text
    out = text
    total_redacted = 0

    # 1. The full knowledge-base section in an assembled system prompt.
    matches = list(_re.finditer(
        _re.escape(_KNOWLEDGE_SECTION_HEADER) + r"\n(.*?)(?=\n## |\Z)",
        out, _re.DOTALL,
    ))
    if matches:
        for m in reversed(matches):
            body = m.group(1)
            out = out[:m.start()] + (
                f"{_KNOWLEDGE_SECTION_HEADER}\n"
                f"[KNOWLEDGE-CONTEXT REDACTED {len(body)} chars]"
            ) + out[m.end():]
            total_redacted += len(body)

    # 2. Raw injected slices without the section header (user-content passthrough).
    def _slice_sub(m):
        nonlocal total_redacted
        body = m.group(0)
        total_redacted += len(body)
        return "[KNOWLEDGE-CONTEXT REDACTED %d chars]" % len(body)

    if _re.search(r"### (FTS: |\w[\w./-]*\n)", out):
        out = _re.sub(
            r"### (?:(FTS): )?[\w./-]+[^\n]*\n(?:.+\n?)+",
            _slice_sub,
            out,
        )
    if total_redacted:
        return out
    return text


def _redact_knowledge_in_context(extra_context: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Redact knowledge-context blobs riding inside extra_context values."""
    if not extra_context:
        return extra_context
    patched: Dict[str, Any] = {}
    changed = False
    for k, v in extra_context.items():
        if isinstance(v, str) and (
            _KNOWLEDGE_SECTION_HEADER in v or "RETRIEVED CONTEXT" in v or v.startswith("### ")
        ):
            nv = _redact_knowledge_sections(v)
            if nv != v:
                changed = True
            patched[k] = nv
        else:
            patched[k] = v
    return patched if changed else extra_context


# ---------------------------------------------------------------------------
# Hermes webhook trigger (autonomous agent)
# ---------------------------------------------------------------------------

_HERMES_WEBHOOK_URL = os.environ.get(
    "HERMES_WEBHOOK_URL",
    "https://to-hook.agentictrust.app/webhooks/trustoffice-error",
).strip()
_HERMES_WEBHOOK_SECRET = os.environ.get(
    "HERMES_WEBHOOK_SECRET",
    "to-err-webhook-2026",
).strip()

# Local-run gate (2026-10-18): local pytest runs fired real test-debt errors at
# the Hermes webhook → Discord pings for things already tracked in the repo.
# The webhook stays default-ON for prod (Railway never sets ENVIRONMENT=test);
# tests/local dev opt out by setting ENVIRONMENT=test or HERMES_WEBHOOK_URL="".
# Alerting correctness matters more than alert volume — when the gate is on,
# report_error() still logs + stores in error_logs; only the webhook/Discord
# fanout is skipped, so nothing is silently lost.
_env_flag = os.environ.get("ENVIRONMENT", "").strip().lower()
_webhook_unset = "HERMES_WEBHOOK_URL" not in os.environ
_webhook_empty = (os.environ.get("HERMES_WEBHOOK_URL") or "").strip() == ""

# Under-pytest transport guard (2026-12-31). The env-flag gate below only works
# when the test runner REMEMBERS to set ENVIRONMENT=test. `backend/run_unit_isolated.sh`
# did not, and neither does CI: both inherited this module's prod defaults
# (HERMES_WEBHOOK_URL unset -> real webhook, alerting ON), so a full unit run
# fired 43 real Discord pages into #trustoffice-main — "Frontend Error:
# member_report:*" and "exec read-back MISS (confirmed)" — from tests exercising
# the reporting path, not from members.
#
# PYTEST_CURRENT_TEST is set by pytest itself for the duration of every test, so
# it cannot be forgotten. It guards the TRANSPORT only: decision logic (does this
# page? which channel? what payload?) is untouched, so tests that assert on
# escalation behaviour still pass, and production is unaffected.
_UNDER_PYTEST = "PYTEST_CURRENT_TEST" in os.environ
# unset → default prod URL applies (alerting ON); set-but-empty → explicit opt-out
_IS_TEST_ENV = _env_flag in ("test", "testing", "ci") or (_webhook_empty and not _webhook_unset)


def _build_hermes_payload(
    *,
    source: str,
    error_type: str,
    error_message: str,
    traceback_str: Optional[str],
    request_path: Optional[str],
    user_id: Optional[str],
    fingerprint: str,
    bundle_hash: str,
    extra_context: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build the JSON payload for the Hermes webhook."""
    _ctx = extra_context or {}
    return {
        "error_type": error_type,
        "error_message": error_message[:1000] if error_message else "",
        "location": request_path or _ctx.get("location") or "",
        "failing_operation": _ctx.get("operation") or error_type,
        "stack": (traceback_str or "")[:3000],
        "fingerprint": fingerprint,
        "bundle_hash": bundle_hash,
        "user_id": user_id or "None",
        "source": source,
    }


def _compute_hmac_signature(payload_bytes: bytes, secret: str) -> str:
    """Compute HMAC-SHA256 signature for the webhook payload."""
    import hmac as _hmac
    return _hmac.new(
        secret.encode("utf-8"), payload_bytes, hashlib.sha256
    ).hexdigest()


async def _trigger_hermes_agent(payload: Dict[str, Any]) -> bool:
    """POST to the Hermes webhook to trigger an autonomous agent run.

    Returns True if the webhook was called successfully, False on any failure.
    Never raises — webhook failure must not crash the request path.
    """
    if not _HERMES_WEBHOOK_URL:
        return False
    # Transport guard only (see _UNDER_PYTEST above): the decision to escalate is
    # made by the caller and still reported truthfully; the HTTP POST does not
    # leave the box during a pytest run.
    if _UNDER_PYTEST:
        logger.info("Hermes webhook suppressed under pytest: %s", payload.get("error_type"))
        return True
    try:
        payload_bytes = json.dumps(payload).encode("utf-8")
        signature = _compute_hmac_signature(payload_bytes, _HERMES_WEBHOOK_SECRET)
        headers = {
            "Content-Type": "application/json",
            "X-Hermes-Signature": f"sha256={signature}",
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                _HERMES_WEBHOOK_URL, content=payload_bytes, headers=headers
            )
        return resp.status_code in (200, 202)
    except Exception as exc:
        logger.warning(f"Failed to trigger Hermes webhook: {exc}")
        return False


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

# TrustOffice brand color for error alerts (rust red, matches discord_service)
ERROR_COLOR = 0xB44040


async def report_error(
    *,
    source: str,
    error_type: str,
    error_message: str,
    traceback_str: Optional[str] = None,
    request_path: Optional[str] = None,
    request_method: Optional[str] = None,
    user_id: Optional[str] = None,
    email: Optional[str] = None,
    trust_id: Optional[str] = None,
    extra_context: Optional[Dict[str, Any]] = None,
    alert: bool = True,
    severity: Optional[str] = None,
    fingerprint_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Report an error: log it with full context and (optionally) alert Discord.

    Parameters
    ----------
    source : str
        Where the error originated: "server", "frontend", "background", etc.
    error_type : str
        Exception class name or a short category label for frontend errors.
    error_message : str
        Human-readable error message.
    traceback_str : str, optional
        Full traceback text. Truncated to 1500 chars for the Discord embed.
    request_path : str, optional
        API path that failed, for server errors. For frontend errors, the
        page/route where the error occurred.
    request_method : str, optional
        HTTP method (server errors only).
    user_id, email, trust_id : str, optional
        User context when available. Included in the alert so we can look up
        the affected user.
    extra_context : dict, optional
        Additional key/value context (e.g. browser, component name, stack).
    alert : bool
        If False, only log — don't send to Discord. Used by callers that want
        to suppress alerts for known-acceptable failures.

    Returns
    -------
    dict
        ``{"alerted": bool, "duplicate": bool, "fingerprint": str}``.
        ``alerted`` is False when the error was deduped or Discord isn't
        configured; ``duplicate`` is True when deduped.
    """
    # --- REDACT audience-tiered knowledge first (WingPoint isolation) ---
    # Every outbound path below — the Mongo error_logs store, the Discord
    # embeds, and the Hermes payload — gets the redacted values, so injected
    # knowledge context (potentially WingPoint-only doctrine) can never ride
    # an error out of this surface. The raw values are gone from here on.
    error_message = _redact_knowledge_sections(error_message) or ""
    if traceback_str:
        traceback_str = _redact_knowledge_sections(traceback_str)
    extra_context = _redact_knowledge_in_context(extra_context)

    # --- Build the fingerprint for dedupe ---
    # Suppress Discord paging for known browser-extension / crawler noise that
    # ships up from the frontend (unhandled promise rejections from content
    # scripts, ad-blockers, Googlebot/scanners). Defensive net behind the
    # frontend filter in errors.js — still logged (server log below), but never
    # a real-time page. Only applies to frontend reports; server errors always
    # alert.
    _NOISE_PATTERNS = (
        "loading script",
        "runtime.sendMessage",
        "Extension context invalidated",
        "not a registered extension",
        "Script error.",
        "content script",
        "adblock",
        "webRequest",
        # 2026-12-01 (Jeff: "if the error is not an issue, stop notifying"):
        # Google OAuth popup cancellations fired 4+ identical benign alerts in
        # one day. Stale cached bundles report them as the wrapper label in the
        # message ("Google OAuth consent failed") with the GIS code in the
        # stack ("Error: popup_closed"). Expected user states — log + store,
        # never page Discord.
        "popup_closed",
        "popup_blocked",
        "google oauth consent failed",
    )
    if source == "frontend":
        msg_lower = (error_message or "").lower()
        tb_lower = (traceback_str or "").lower()
        # Scan the stack too: stale bundles put the popup code in the traceback
        # while the human-facing label rides in the message.
        if any(p.lower() in msg_lower for p in _NOISE_PATTERNS) or any(
            p in tb_lower for p in ("popup_closed", "popup_blocked")
        ):
            alert = False
    tb_first_line = ""
    if traceback_str:
        # First non-empty line of the traceback is the most identifying piece
        for line in traceback_str.splitlines():
            if line.strip():
                tb_first_line = line.strip()
                break
    # Member reports (2026-12-20): the default fingerprint is
    # sha1(error_type|path|traceback_first_line). A member report has no
    # traceback, so every member's bug in the same category would collide onto one
    # fingerprint. The orchestrator keys its state on fp:{fingerprint} and freezes
    # error_message at first sight, so unrelated members' bugs would be merged and
    # only the first member's text would ever be surfaced. Callers that know their
    # identity (member reports: user + category + normalised message) pass it in.
    fp = fingerprint_override or _fingerprint(error_type, request_path or "", tb_first_line)

    _ctx = extra_context or {}

    # --- Severity gate: info-severity reports are expected user flows ---
    # (e.g. an expired session hitting /auth/me on a protected page). They are
    # still logged and stored in error_logs for the auto-fixer loop, but they
    # must never trigger the Hermes agent / Discord alert. The frontend marks
    # these explicitly; defense-in-depth: also match the known benign pattern
    # in case a caller forgets to pass severity.
    _BENIGN = error_message == "Not authenticated" and error_type == "auth_check"
    _BASE_MW_DISCONNECT = (
        source == "server"
        and error_type == "RuntimeError"
        and "No response returned." in error_message
    )
    # Expected user flow: routers/auth.py deliberately returns a 401 hint
    # telling a checkout-first passwordless account to use Forgot password
    # (link in welcome email); it is stored in error_logs but must never page
    # Discord.
    _LOGIN_PW_HINT = (
        source == "frontend"
        and error_type == "login"
        and "no password is set yet" in error_message.lower()
    )
    is_info = (
        (severity or "").lower() == "info"
        or (_BENIGN and source == "frontend")
        or _BASE_MW_DISCONNECT
        or _LOGIN_PW_HINT
    )

    # --- Frontend login-type mute (2026-12-01, Jeff: "turn that error type
    # off — don't let it keep webhooking in") ---
    # Every frontend/login report is a client-side auth flow (bad creds,
    # expired session, OAuth popup states). Each one used to page Discord AND
    # auto-trigger a Hermes agent investigation; on 2026-12-01 alone they
    # interrupted active work 7+ times with verdicts of "benign / no fix".
    # Policy: the login TYPE on frontend source is muted — still logged and
    # stored in error_logs for forensics/autofix, severity marked info, never
    # paged to Discord, never dispatched to the Hermes agent. Server-side
    # login/auth failures keep their own alerting (source != frontend).
    _FRONTEND_LOGIN_TYPE_MUTE = source == "frontend" and error_type == "login"
    if _FRONTEND_LOGIN_TYPE_MUTE:
        is_info = True
        _ctx.setdefault("severity", "info")
        _ctx.setdefault("suppression_reason", "frontend-login-type-mute")

    # --- Unverifiable report gate (2026-11-30)
    # Frontend reports with no stack, no URL/path, no user_id, and no bundle_hash
    # cannot be tied to a deployed bundle or localized. Owner rule: unverifiable
    # client reports -> suppress Discord paging, store as info-severity with
    # suppression marker. Fail-closed: ALL four must be empty; any present field
    # keeps normal alerting. Server-source reports keep their own dedicated gates
    # (e.g. transient Mongo blip) and are NOT classified here.
    bundle_hash_for_gate = _extract_bundle_hash(traceback_str or "")
    is_unverifiable = (
        source == "frontend"
        and _is_unverifiable_report(
            traceback_str=traceback_str,
            request_path=request_path,
            user_id=user_id,
            bundle_hash=bundle_hash_for_gate,
        )
    )
    if is_unverifiable:
        is_info = True
        _ctx.setdefault("severity", "info")
        _ctx.setdefault("suppression_reason", "unverifiable-empty-context")

    # --- Log with full context (always, even if deduped) ---
    log_lines = [
        f"[{source}] {error_type}: {error_message}",
    ]
    if request_method and request_path:
        log_lines.append(f"  request: {request_method} {request_path}")
    if user_id:
        log_lines.append(f"  user_id: {user_id}")
    if email:
        log_lines.append(f"  email: {email}")
    if trust_id:
        log_lines.append(f"  trust_id: {trust_id}")
    if extra_context:
        for k, v in extra_context.items():
            log_lines.append(f"  {k}: {v}")
    if traceback_str:
        log_lines.append("  traceback:\n" + traceback_str)

    full_log = "\n".join(log_lines)
    logger.error(full_log)

    # --- Store in MongoDB error_logs (single source of truth) ---
    # Every report_error() call writes to error_logs so the orchestrator can
    # poll it.  Deduped errors still get stored (with resolved=False) so the
    # loop sees them; the dedupe below only gates the Discord alert.
    error_doc = {
        "error_id": f"err_{uuid.uuid4().hex[:12]}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "user_id": user_id,
        "error_type": (error_type or "unknown")[:200],
        "error_message": (error_message or "")[:4000],
        # 8k cut the endpoint frame out of the middleware exception-group trace
        # (2026-09-22 chat 500 hunt — deep frame never visible). 20k keeps
        # the full chain including the raising line.
        "stack_trace": (traceback_str or "")[:20000] if traceback_str else None,
        "url": (_ctx.get("location") or request_path or "")[:1000] or None,
        "user_agent": (_ctx.get("user_agent") or "")[:500] or None,
        "component_stack": (_ctx.get("component_stack") or "")[:4000] or None,
        "boundary": False,
        "metadata": {
            "source": source,
            "fingerprint": fp,
            "operation": _ctx.get("operation"),
            "severity": ("info" if is_info else severity),
            **{k: v for k, v in _ctx.items() if k not in ("location", "user_agent", "operation", "severity")},
        },
        # Auto-resolve the benign BaseHTTPMiddleware client-disconnect class
        # (bot probes aborting mid-response) at insert — these are info
        # severity and must never pile up in the unresolved-error feed.
        # All other classes stay unresolved=False for the auto-fixer loop.
        **(
            {
                "resolved": True,
                "resolved_note": (
                    "Auto-resolved at insert: benign BaseHTTPMiddleware "
                    "client-disconnect (info severity). "
                ),
                "resolved_at": datetime.now(timezone.utc).isoformat(),
            }
            if _BASE_MW_DISCONNECT
            else {"resolved": False}
        ),
        "ip_address": None,
    }
    try:
        await db.error_logs.insert_one(error_doc)
    except Exception as store_exc:
        logger.warning(f"Failed to store error in MongoDB: {store_exc}")

    # --- Dedupe check ---
    if _is_duplicate(fp):
        logger.debug(f"Suppressed duplicate Discord alert (fingerprint={fp[:8]})")
        return {"alerted": False, "duplicate": True, "fingerprint": fp}

    # --- Send Discord alert ---
    if is_unverifiable:
        logger.info(
            f"Suppressed unverifiable error report (fingerprint={fp[:8]}) "
            "— empty stack/url/user_id/bundle_hash; stored in error_logs"
        )
        return {
            "alerted": False,
            "duplicate": False,
            "fingerprint": fp,
            "unverifiable": True,
            "severity": "info",
        }

    if not alert:
        return {"alerted": False, "duplicate": False, "fingerprint": fp}

    # Build a readable message for the Discord embed
    parts: list[str] = []
    if request_method and request_path:
        parts.append(f"**Request:** `{request_method} {request_path}`")
    elif request_path:
        parts.append(f"**Path:** `{request_path}`")
    parts.append(f"**Error:** `{error_type}: {error_message[:500]}`")

    user_parts: list[str] = []
    if user_id:
        user_parts.append(f"user_id: `{user_id}`")
    if email:
        user_parts.append(f"email: `{email}`")
    if trust_id:
        user_parts.append(f"trust_id: `{trust_id}`")
    if user_parts:
        parts.append("**User:** " + " | ".join(user_parts))

    if extra_context:
        ctx_lines = []
        for k, v in extra_context.items():
            # Truncate long values so the embed doesn't exceed Discord limits
            v_str = str(v)
            if len(v_str) > 400:
                v_str = v_str[:400] + "…"
            ctx_lines.append(f"- {k}: {v_str}")
        if ctx_lines:
            parts.append("**Context:**\n" + "\n".join(ctx_lines))

    if traceback_str:
        # Discord embed description has a 4096-char limit; be conservative
        tb_excerpt = traceback_str[:1500]
        if len(traceback_str) > 1500:
            tb_excerpt += "\n… (truncated)"
        parts.append(f"**Traceback:**\n```\n{tb_excerpt}\n```")

    title_prefix = "🚨 Server Error" if source == "server" else "⚠️ Frontend Error"
    title = f"{title_prefix}: {error_type}"

    # --- Trigger autonomous agent or send Discord alert ---
    # Info-severity reports never alert (expected user flows — see gate above).
    if is_info:
        logger.info(f"Suppressed info-severity alert ({source}/{error_type}) — expected flow, stored in error_logs")
        return {"alerted": False, "duplicate": False, "fingerprint": fp, "severity": "info"}

    # Extract bundle hash for stale-bundle detection
    bundle_hash = _extract_bundle_hash(traceback_str or "")

    # Suppress alerts for stale-bundle errors (user's browser is caching old JS)
    if source == "frontend" and _is_stale_bundle(traceback_str or ""):
        logger.info(f"Suppressed stale-bundle error (bundle={bundle_hash}, current={_CURRENT_BUNDLE_HASH})")
        return {"alerted": False, "duplicate": False, "fingerprint": fp, "stale_bundle": True}

    # Suppress agent/Discord paging for local dev-server errors (2026-10-18):
    # tracebacks with workstation path prefixes fired on a local dev server,
    # not the deployed container. Still logged + stored above/below — but a
    # dev-machine bug is not a production incident, so it never pages.
    if source == "server" and _is_local_dev_traceback(traceback_str or ""):
        logger.info(
            f"Suppressed local-dev traceback alert (fingerprint={fp[:8]}) — "
            "paths point at a workstation, not the deployed container; "
            "error stored in error_logs for forensics"
        )
        return {
            "alerted": False,
            "duplicate": False,
            "fingerprint": fp,
            "local_dev_traceback": True,
        }

    # Suppress server-source Mongo connection alerts when a live ping proves
    # Mongo is actually reachable at report time (transient blip already
    # self-healed). Stored in error_logs for forensics; never pages Discord.
    # If the ping FAILS (real outage) the alert fires unchanged below.
    if (
        source == "server"
        and _is_mongo_connection_alert(error_type, error_message)
        and await _mongo_live_ping()
    ):
        logger.info(
            f"Suppressed transient Mongo connection alert (fingerprint={fp[:8]}) "
            "— live ping OK at report time; stored in error_logs"
        )
        return {
            "alerted": False,
            "duplicate": False,
            "fingerprint": fp,
            "transient_mongo_blip": True,
        }

    # Trigger Hermes autonomous agent for real errors (no Discord ping needed)
    if alert and source in ("server", "frontend") and not _IS_TEST_ENV:
        hermes_payload = _build_hermes_payload(
            source=source,
            error_type=error_type,
            error_message=error_message,
            traceback_str=traceback_str,
            request_path=request_path,
            user_id=user_id,
            fingerprint=fp,
            bundle_hash=bundle_hash,
            extra_context=extra_context,
        )
        # Fire-and-forget — don't block the response on the webhook call
        triggered = await _trigger_hermes_agent(hermes_payload)
        if triggered:
            # Still send a silent Discord log (no @Kit ping) for visibility
            try:
                await notify_alert(
                    title=title,
                    message="\n".join(parts),
                    color=ERROR_COLOR,
                    ping_kit=False,
                )
            except Exception:
                pass  # Discord is secondary — the webhook is primary
            return {"alerted": True, "duplicate": False, "fingerprint": fp, "hermes_triggered": True}
        # If webhook failed, fall through to Discord alert with ping as fallback
        logger.warning("Hermes webhook failed — falling back to Discord ping")

    # Fallback: Discord alert (with Kit ping if it's a real error)
    # Test-env gate: log + store only — no webhook, no Discord fanout at all.
    if _IS_TEST_ENV:
        logger.info(f"Alert suppressed (test env): {source}/{error_type} — stored in error_logs")
        return {"alerted": False, "duplicate": False, "fingerprint": fp, "test_env_suppressed": True}
    should_ping_kit = alert and source in ("server", "frontend")

    try:
        await notify_alert(
            title=title,
            message="\n".join(parts),
            color=ERROR_COLOR,
            ping_kit=should_ping_kit,
        )
        return {"alerted": True, "duplicate": False, "fingerprint": fp}
    except Exception as exc:
        # Never let alerting failure crash the request path
        logger.error(f"Failed to send Discord alert: {exc}", exc_info=True)
        return {"alerted": False, "duplicate": False, "fingerprint": fp, "alert_error": str(exc)}


# ---------------------------------------------------------------------------
# Helper for the FastAPI exception handler
# ---------------------------------------------------------------------------


class ErrorReporter:
    """Convenience wrappers for common error-reporting call sites."""

    @staticmethod
    async def handle_uncaught(request: Request, exc: Exception) -> "JSONResponse":
        """
        Global exception handler for uncaught server errors.

        Extracts user context from the JWT (if present and decodable without
        hitting the DB), logs the full error, fires a deduped Discord alert,
        and returns a generic 500 so we never leak internal details to the
        client.

        Intended to be registered as::

            @app.exception_handler(Exception)
            async def global_exception_handler(request, exc):
                return await ErrorReporter.handle_uncaught(request, exc)
        """
        import jwt as _jwt
        import os as _os

        # Defaults
        user_id: Optional[str] = None
        email: Optional[str] = None
        trust_id: Optional[str] = None

        # Try to extract user context from the token WITHOUT requiring the
        # database. This is best-effort: if the token is missing/invalid we
        # just log the error with no user context.
        token = _extract_token(request)
        if token:
            jwt_secret = _os.environ.get("JWT_SECRET")
            jwt_algorithm = "HS256"
            if jwt_secret:
                try:
                    payload = _jwt.decode(
                        token, jwt_secret, algorithms=[jwt_algorithm]
                    )
                    user_id = payload.get("user_id")
                    email = payload.get("email")
                except Exception:
                    pass  # Token invalid/expired — no user context

        # Trust ID may be in path params or query
        trust_id = (
            request.path_params.get("trust_id")
            if hasattr(request, "path_params")
            else None
        ) or request.query_params.get("trust_id")

        error_type = type(exc).__name__
        error_message = str(exc)
        tb_str = traceback.format_exc()

        await report_error(
            source="server",
            error_type=error_type,
            error_message=error_message,
            traceback_str=tb_str,
            request_path=request.url.path,
            request_method=request.method,
            user_id=user_id,
            email=email,
            trust_id=trust_id,
        )

        # Return a generic 500 — never leak internals
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=500,
            content={
                "detail": "Internal server error. Our team has been notified.",
            },
        )


def _extract_token(request: Request) -> Optional[str]:
    """Pull a JWT token out of the request (Authorization header or cookie)."""
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1]
    session_token = request.cookies.get("session_token")
    if session_token:
        return session_token
    return None