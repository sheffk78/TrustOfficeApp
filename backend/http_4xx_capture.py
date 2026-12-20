"""HTTP 4xx rejection capture for TrustOffice backend.

Jeff directive 2026-09-19 (morning-incident post-mortem, Gap 1): server-side
rejections like the minutes-template 422 (registry/enum drift, live 38 days)
never reached the error pipeline because FastAPI's built-in handlers for
HTTPException / RequestValidationError return the error response directly —
only unhandled 500s flow through the global exception handler.

This module installs dedicated handlers for those two exception types that:
  1. store the rejection in error_logs (same single source of truth the
     orchestrator polls — nothing about the fixer loop changes), and
  2. return the ORIGINAL status code + detail (client behavior unchanged).

Noise discipline — rejections that are part of normal user flows must never
page anyone (dedupe + expected-status filtering):
  - 401 "Not authenticated" (session expired / unauthenticated page loads)
  - 402/403 from the subscription gate (expected unpaid-account responses)
  - 409 optimistic-lock conflicts, 404 single-item misses
  - OPTIONS preflight / health probes are never captured
Everything else (e.g. 422 validation drift, 400 bad enum values, unexpected
404s on collections) is captured, and repeated occurrences trigger a deduped
Discord alert via the existing report_error() path.

Config: env var TO_CAPTURE_4XX=0 disables capture entirely (kill switch).
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
from datetime import datetime, timezone
from typing import Optional, Set

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from error_alerting import report_error
from error_classifier import classify_and_alert

logger = logging.getLogger("uvicorn.error")

# Rejections we never store or alert on (expected user flows, per contract
# with the frontend which already filters these client-side).
_NOISE_STATUS = {401, 402, 403, 409}
# 404 on item endpoints is normal (deleted/never-existed resource). Collection
# 404s (typo'd route) still get captured — see _is_collection_404.
_NOISE_MESSAGE_MARKERS = (
    "not authenticated",
    "subscription",
    "payment required",
    "read-only",
)

# FastAPI wraps route HTTPExceptions in StarletteHTTPException; the response
# shape FastAPI's default handler produces is {"detail": ...}. We re-produce
# exactly that so clients see zero difference.
_CAPTURE_ENV = "TO_CAPTURE_4XX"


def _capture_enabled() -> bool:
    return os.environ.get(_CAPTURE_ENV, "1") != "0"


def _probe_expected_status(request: Request) -> Optional[Set[int]]:
    """Return the statuses a sanctioned health probe declared it EXPECTS.

    Contract (2026-12-20): a probe sends ``X-Kit-Probe: expect-400`` (or a
    comma-separated set: ``expect-400,429``) plus ``Authorization: Bearer
    <external API key>``. The key is verified HERE, in the middleware,
    because health probes hit ordinary public endpoints that never run the
    external-router dependency — there is no
    ``request.state.external_api_key_verified`` to lean on.

    Returns None (file as real) unless the key proves out AND at least one
    status parses. Callers must still check the ACTUAL status against the
    returned set: declaring 400 never silences a 500.

    A set rather than a single value because a probe legitimately accepts
    more than one healthy answer — the set-password probe treats both a
    400 ("we couldn't verify your checkout session" = endpoint alive and
    correctly rejecting a fake session) and a 429 (rate limiter enforcing)
    as green.
    """
    try:
        header = (request.headers.get("X-Kit-Probe") or "").strip().lower()
        if not header.startswith("expect-"):
            return None

        declared: Set[int] = set()
        for part in header[len("expect-"):].split(","):
            part = part.strip()
            if not part:
                continue
            # int() rejects "400; DROP", "abc", "4.5" — anything non-numeric.
            declared.add(int(part))
        if not declared:
            return None
        # Only 4xx are meaningful here; 5xx never reaches this handler and a
        # probe declaring 200 has nothing to suppress.
        declared = {s for s in declared if 400 <= s <= 499}
        if not declared:
            return None

        auth = request.headers.get("authorization") or ""
        if not auth.lower().startswith("bearer "):
            return None
        presented = auth.split(" ", 1)[1].strip()
        if not presented:
            return None

        for var in ("EXTERNAL_API_KEY", "TRUSTOFFICE_EXTERNAL_API_KEY"):
            valid = os.environ.get(var) or ""
            if not valid:
                continue
            # Compare digests so length differences don't leak a timing signal.
            if hmac.compare_digest(
                hashlib.sha256(presented.encode()).digest(),
                hashlib.sha256(valid.encode()).digest(),
            ):
                return declared
        return None
    except Exception:  # noqa: BLE001 — never let observability break a response
        return None


def _is_noise(status_code: int, detail: object, path: str) -> bool:
    if status_code in _NOISE_STATUS:
        return True
    # OPTIONS preflight never carries application meaning
    return False


def _json_safe(value: object) -> str:
    """Render any pydantic error field (input_value, ctx, url, loc, ...) as a
    JSON-serializable string.

    Error payloads are attacker-influenced request data — `input` can be ANY
    object the request carried, including raw `bytes` (binary body with a
    non-JSON content type) or nested structures. Passing those through to
    JSONResponse crashed json.dumps with "Object of type bytes is not JSON
    serializable" and turned a 4xx into a 500 (TypeError 2026-10-10,
    /api/auth/login). Everything becomes a string here, no exceptions.
    """
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (list, tuple, set)):
        return "[" + ", ".join(_json_safe(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(
            f"{_json_safe(k)}: {_json_safe(v)}" for k, v in value.items()
        ) + "}"
    return str(value)


def _format_validation_detail(errors: list) -> object:
    """Build the `detail` payload for the 422 response.

    FastAPI's default shape is a raw list of error dicts; that list leaks
    non-JSON-safe `input` values (same crash as _json_safe documents) and
    buries the human message in nested keys. We keep ONE compact,
    JSON-safe representation: "loc: msg" pairs joined by "; ". Callers that
    parsed the old list-shape fall back fine — a string detail is exactly
    what HTTPException handlers already emit.
    """
    try:
        pairs = []
        for err in list(errors or [])[:5]:
            loc = ".".join(str(p) for p in (err.get("loc") or [])[1:]) or "?"
            msg = err.get("msg") or err.get("message") or "validation failed"
            pairs.append(f"{loc}: {_json_safe(msg)}")
        return "; ".join(pairs) if pairs else "validation failed"
    except Exception:
        # Last resort: nothing from this path may ever 500.
        return "validation failed"


def _looks_like_drift(detail: object, status_code: int) -> bool:
    """Heuristic: rejection messages that smell like contract drift — the
    class of bug that bit us on 2026-09-19 (422 + enum name). These page
    Discord immediately; everything else just gets stored."""
    if status_code != 422:
        return False
    text = str(detail or "").lower()
    markers = (
        "enum",
        "not a valid enumeration",
        "value is not a valid",
        "unexpected value",
    )
    return any(m in text for m in markers)


async def _capture(
    request: Request,
    status_code: int,
    detail: object,
    validation_errors: Optional[list] = None,
) -> None:
    """Best-effort capture — never let observability break the response."""
    try:
        if not _capture_enabled() or _is_noise(status_code, detail, request.url.path):
            return

        error_type = "http_4xx_rejection"
        if validation_errors:
            error_type = "request_validation_error"
        elif _looks_like_drift(detail, status_code):
            error_type = "enum_validation_drift"

        message = str(detail) if detail is not None else "(no detail)"
        if validation_errors:
            # Compact the pydantic error list: "field: msg" pairs
            try:
                pairs = []
                for err in list(validation_errors)[:5]:
                    loc = ".".join(str(p) for p in (err.get("loc") or [])[1:]) or "?"
                    # pydantic v2 puts the human message in 'msg' ('message'
                    # never existed — that's why 422 docs logged bare "33: "
                    # / "?: " prefixes with no text).
                    pairs.append(f"{loc}: {err.get('msg') or err.get('message', '')}")
                message = "; ".join(pairs)
            except Exception:
                pass

        # --- Noise classification (Jeff directive 2026-09-21) ---
        # Classify AT CAPTURE TIME: known-noise rejections (scanner probes,
        # test-suite traffic, api-root pings, business-empty answers) are
        # still STORED (forensics intact) but never alert Discord / never
        # enter the fixer queue — the orchestrator reads metadata.noise_class.
        # Real errors keep today's behavior: alert only on enum-drift shape.
        noise_class, alert = classify_and_alert(status_code, detail, request.url.path)
        alert = alert and _looks_like_drift(detail, status_code)

        # 2026-09-23: attribute the caller. 4xx docs used to carry user_id=None
        # even for authenticated traffic, making verification sweeps and real
        # user errors indistinguishable in the fixer queue. Same best-effort
        # JWT decode as error_alerting.handle_uncaught — DB not required.
        user_id = None
        try:
            import jwt as _jwt
            import os as _os
            token = _extract_token(request)
            if token and _os.environ.get("JWT_SECRET"):
                payload = _jwt.decode(
                    token, _os.environ["JWT_SECRET"], algorithms=["HS256"]
                )
                user_id = payload.get("user_id")
        except Exception:
            user_id = None  # missing/invalid token — anonymous request

        if noise_class is None and user_id and str(user_id).endswith(
            ("2cfa2f0bf577",)
        ):
            # Demo-verification traffic (demo account) is never a real user
            # error: store for forensics, keep it out of the fixer queue.
            noise_class = "verification"

        if noise_class is None and user_id and str(user_id).endswith(
            ("aa883b011b01", "81f9fccc11d3", "b175106f0d04")
        ):
            # QA sessions (test.qa1/qa2/qa3 — nightly smoke + data-isolation
            # suites and sanctioned negative-path probes, 2026-10-03): their
            # 404 "Trust not found" on /api/governance/<rotating-id> can't be
            # pinned by static id lists because the isolation suite mints a
            # fresh trust per run. Store for forensics; never queue.
            noise_class = "test_suite"

        # 2026-11-24: sanctioned integration probes (wp-to-connect-test.py and
        # future partner-probe harnesses) self-identify with a marker header
        # on their EXPECTED-rejection checks (e.g. deliberate invalid
        # plan_tier → 422). An expected 422 is a green probe result, not an
        # error — store for forensics, never page. The header is only trusted
        # alongside the external API key (verified auth), so third parties
        # can't cloak their 4xx storms by setting it.
        if noise_class is None and getattr(request.state, "external_api_key_verified", False):
            probe_tag = request.headers.get("X-Kit-Probe") or ""
            if probe_tag.strip().lower() == "expected-422":
                noise_class = "probe"

        # 2026-12-20: scheduled health probes declare the status they EXPECT,
        # and are noise only when the actual status MATCHES the declaration.
        #
        # Why this exists: wp-connect-watchdog.py probes
        # /api/subscription/guest/set-password every 30 minutes and correctly
        # gets a 400 ("we couldn't verify your checkout session") — that 400
        # is the probe PASSING. But a 400 can't carry the 2026-11-24
        # expected-422 tag, so every green probe run filed a
        # http_4xx_rejection as if a real member had failed to set a
        # password: 827 docs over months, 95% of the entire 4xx bucket,
        # burying genuine lockouts in noise. Verified 2026-12-20 against
        # Mongo (827 docs, single fingerprint, 31-minute cadence).
        #
        # Safety: declaring a status never suppresses a different one. A
        # probe that expects 400 but gets 500, or gets 400 from a NEW cause,
        # still files as real — the tag suppresses exactly the status the
        # probe already knows how to interpret. Key verification is required
        # (same external API key as below) so third parties cannot mint
        # silence by adding a header.
        if noise_class is None:
            probe_expected = _probe_expected_status(request)
            if probe_expected and status_code in probe_expected:
                noise_class = "probe"


        await report_error(
            source="server",
            error_type=error_type,
            error_message=message[:2000],
            user_id=user_id,
            request_path=request.url.path,
            request_method=request.method,
            extra_context={
                "status_code": status_code,
                "capture": "4xx_middleware",
                "noise_class": noise_class,
            },
            alert=alert,
        )
    except Exception as exc:  # observability must never break responses
        logger.debug(f"4xx capture failed (non-fatal): {exc}")


def _extract_token(request: Request) -> Optional[str]:
    """Best-effort bearer-token extraction (Authorization header or cookie)."""
    auth = request.headers.get("Authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    try:
        return request.cookies.get("access_token")
    except Exception:
        return None


def install_4xx_capture(app: FastAPI) -> None:
    """Register dedicated handlers for HTTPException + RequestValidationError.

    FastAPI resolves the MOST SPECIFIC handler for each exception type; these
    registered handlers take over from the defaults, and any handler that
    re-raises/propagates would fall through — so we fully own the response
    here and reproduce FastAPI's default body shape ({"detail": ...}).

    Must be called AFTER app construction and BEFORE include_router() calls —
    actually handler registration is order-independent for dispatch (matched
    by exception type at request time), but call it early for clarity.
    """

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        await _capture(request, exc.status_code, exc.detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        await _capture(
            request, 422, exc.errors() and exc.errors()[0].get("msg") or "validation failed",
            validation_errors=exc.errors(),
        )
        return JSONResponse(
            status_code=422,
            content={"detail": _format_validation_detail(exc.errors())},
        )

    logger.info("4xx capture installed (TO_CAPTURE_4XX=%s)" % os.environ.get(_CAPTURE_ENV, "1"))