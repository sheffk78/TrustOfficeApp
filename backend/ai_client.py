"""
Unified AI Client - OpenRouter (Gemini) primary, Ollama emergency fallback

This module provides a unified interface for AI calls in TrustOffice.
It uses OpenRouter for access to Google Gemini and other models,
with automatic emergency fallback to Ollama if OpenRouter fails.

Primary model via OpenRouter: google/gemini-2.5-flash
Fallback model via OpenRouter: google/gemini-2.5-pro
Emergency fallback: Ollama (via ollama_client)

The legacy third-party LLM client was removed on 2026-12-19 (founder
decision): OpenRouter is the only primary provider, and any backup LLM runs
through one of our own Ollama accounts, not a separate vendor API.

Environment variables:
- OPENROUTER_API_KEY: Required for primary provider
- OLLAMA_HOST: Base URL of the Ollama emergency fallback (see ollama_client).
  There is no local Ollama on a container host, so this must point at a
  reachable remote Ollama endpoint for the fallback to work.
- OLLAMA_API_KEY (optional): bearer token if the Ollama endpoint requires auth
- OPENROUTER_DEFAULT_MODEL (default: google/gemini-2.5-flash)
- OPENROUTER_FALLBACK_MODEL (default: google/gemini-2.5-pro)
"""
import os
import logging
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# Dedicated logger for the NOW-phase LLM PII redaction gate. Per-call redaction
# events are emitted here (document id if applicable, redaction counts, ts).
redaction_logger = logging.getLogger("trustoffice.security.redaction")

# Redaction helpers live in security.py (single source of truth for SSN/EIN
# pattern definitions, shared with the intake ban).
try:
    from security import redact_pii_for_llm
except ImportError:  # pragma: no cover - defensive
    redact_pii_for_llm = None

# Primary: OpenRouter
OPENROUTER_API_KEY = os.environ.get('OPENROUTER_API_KEY')
# Defaults must name models that EXIST. The previous defaults
# (google/gemini-2.5-flash and google/gemini-2.5-pro) were retired by
# OpenRouter and now return 404 -- production only kept working because
# Railway sets OPENROUTER_DEFAULT_MODEL / OPENROUTER_FALLBACK_MODEL.
# Any environment that forgot to set them would silently degrade to the
# Ollama path. Keep these in sync with ai_usage_meter.py's price table.
# Verify with: python -c "from ai_client import ping_openrouter; ..." or
# curl -s https://openrouter.ai/api/v1/models
OPENROUTER_DEFAULT_MODEL = os.environ.get(
    'OPENROUTER_DEFAULT_MODEL',
    'deepseek/deepseek-v4-flash'
)
# The fallback is the model we land on when the primary errors or is
# rate-limited, so it must be a DIFFERENT vendor -- a same-vendor fallback
# fails exactly when you need it (see SEAT-LADDER: councils need >=2 families).
OPENROUTER_FALLBACK_MODEL = os.environ.get(
    'OPENROUTER_FALLBACK_MODEL',
    'google/gemini-3.8-flash'
)

# Emergency fallback: Ollama. There is NO vendor API key required here —
# a reachable OLLAMA_HOST is what makes the fallback live. The legacy vendor
# key env vars are no longer read anywhere.

AI_PRIMARY_MODEL = OPENROUTER_DEFAULT_MODEL
AI_FALLBACK_MODEL = OPENROUTER_FALLBACK_MODEL

# Import clients
try:
    from openrouter_client import (
        call_openrouter_sonnet, call_openrouter_haiku,
        OpenRouterClientError, OpenRouterUnavailableError, OpenRouterOutputTruncatedError,
        ping_openrouter, list_openrouter_models
    )
    OPENROUTER_AVAILABLE = True
except ImportError as e:
    logger.error(f"OpenRouter client not available: {e}")
    OPENROUTER_AVAILABLE = False

try:
    from ollama_client import (
        call_ollama_sonnet, call_ollama_haiku,
        OllamaClientError, OllamaUnavailableError, ping_ollama
    )
    OLLAMA_AVAILABLE = True
except ImportError as e:
    logger.error(f"Ollama client not available: {e}")
    OLLAMA_AVAILABLE = False

# AI is usable when the primary provider is configured, or when the Ollama
# fallback module is importable. Note this is *configured*, not *reachable*:
# whether the fallback can actually serve depends on OLLAMA_HOST (see
# ai_health_check for the live answer).
AI_ENABLED = bool(OPENROUTER_API_KEY) or OLLAMA_AVAILABLE


class AIClientError(Exception):
    """Unified error for AI client failures"""
    pass


def _is_garbled_response(text: str) -> bool:
    """Check if response is empty/garbled"""
    if not text or not text.strip():
        return True
    if text.strip() in ('o', '```', '<|endoftext|>', '</s>', '[DONE]', ''):
        return True
    if len(set(text.split())) < 10 and len(text) > 200:
        return True
    return False


async def _try_openrouter(
    call_fn,
    system_prompt: str,
    user_content: str,
    max_tokens: int,
    temperature: float,
    errors: list,
    call_kwargs: Optional[dict] = None,
    reasoning_effort: Optional[str] = None,
) -> Optional[str]:
    """Try OpenRouter with fallback model if primary fails"""
    if not OPENROUTER_AVAILABLE or not OPENROUTER_API_KEY:
        errors.append("OpenRouter not configured or not available")
        return None

    try:
        # Try primary model first
        response = await call_fn(
            system_prompt, user_content, max_tokens, temperature, **(call_kwargs or {})
        )
        if not _is_garbled_response(response):
            logger.info("OpenRouter succeeded")
            return response
        else:
            logger.warning("OpenRouter returned garbled output, trying fallback")
            errors.append("OpenRouter garbled output")

    except (OpenRouterUnavailableError, OpenRouterOutputTruncatedError) as e:
        logger.warning(f"OpenRouter unavailable or truncated: {e}")
        errors.append(f"OpenRouter unavailable or truncated: {e}")
    except OpenRouterClientError as e:
        logger.warning(f"OpenRouter call failed: {e}")
        errors.append(f"OpenRouter error: {e}")
    except Exception as e:
        logger.warning(f"Unexpected OpenRouter error: {e}")
        errors.append(f"Unexpected OpenRouter error: {e}")

    # 2026-12-19: the fallback model used to be reachable ONLY through the
    # `_is_garbled_response` branch above. But `_call_openrouter` RAISES
    # `OpenRouterClientError("... empty content")` instead of returning "", so an
    # empty/truncated primary response jumped straight to the except blocks and
    # the fallback model was never attempted — exactly the case it exists for.
    # Both configured models are reasoning models (reasoning tokens count against
    # max_tokens), so an empty primary reply is a LIVE condition, not a theoretical
    # one. Try the fallback model once for any primary failure. The fallback model
    # is a reasoning model too, so it gets the same reasoning_effort the caller
    # asked for — otherwise it would default back to "high" and repeat the failure.
    try:
        from openrouter_client import _call_openrouter
        logger.info(f"Trying fallback model: {OPENROUTER_FALLBACK_MODEL}")
        # Only forward reasoning_effort when set (same reason as in
        # openrouter_client.call_openrouter_sonnet: None must stay a no-op call).
        _extra = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
        fallback_response = _call_openrouter(
            OPENROUTER_FALLBACK_MODEL,
            system_prompt, user_content, max_tokens, temperature,
            **_extra
        )
        if not _is_garbled_response(fallback_response):
            logger.info("OpenRouter fallback model succeeded")
            return fallback_response
        errors.append("OpenRouter fallback model also garbled")
    except Exception as e:
        logger.warning(f"OpenRouter fallback model failed: {e}")
        errors.append(f"OpenRouter fallback model failed: {e}")

    return None


async def _try_ollama(
    call_fn,
    system_prompt: str,
    user_content: str,
    max_tokens: int,
    temperature: float,
    errors: list
) -> Optional[str]:
    """Try Ollama as the last-resort (emergency) fallback.

    Same errors-list contract as the OpenRouter path: every failure appends a
    reason to `errors` and returns None; the caller raises if all providers
    fail. There is no API key gate here — what makes the fallback live is a
    reachable OLLAMA_HOST, so an unreachable host is reported as exactly that.
    """
    if not OLLAMA_AVAILABLE:
        errors.append("Ollama fallback not available (ollama_client not importable)")
        return None

    try:
        logger.info("Falling back to Ollama (emergency fallback)")
        response = await call_fn(system_prompt, user_content, max_tokens, temperature)
        if _is_garbled_response(response):
            # An empty/garbled reply is a failure, not a usable fallback result.
            logger.warning("Ollama fallback returned garbled output")
            errors.append("Ollama garbled output")
            return None
        logger.info("Ollama fallback succeeded")
        return response
    except OllamaUnavailableError as e:
        # Typically: OLLAMA_HOST unset (defaults to localhost) or unreachable.
        logger.error(f"Ollama fallback unavailable: {e}")
        errors.append(f"Ollama unavailable: {e}")
    except OllamaClientError as e:
        logger.error(f"Ollama fallback failed: {e}")
        errors.append(f"Ollama error: {e}")
    except Exception as e:
        # Last resort — keep the failure in the errors list rather than
        # letting an unexpected exception escape the fallback chain.
        logger.error(f"Unexpected Ollama error: {e}")
        errors.append(f"Unexpected Ollama error: {e}")

    return None


def _apply_llm_redaction(user_content: str, document_id: Optional[str] = None) -> str:
    """
    NOW-phase gate: strip SSN/EIN patterns from outbound LLM text and log the
    redaction event. Returns the redacted text. No-op if the helper is missing.
    """
    if redact_pii_for_llm is None:
        return user_content
    redacted, counts = redact_pii_for_llm(user_content)
    if counts["ssn"] or counts["ein"]:
        redaction_logger.info(
            "LLM outbound PII redacted",
            extra={
                "event": "llm_pii_redaction",
                "document_id": document_id,
                "redacted_ssn": counts["ssn"],
                "redacted_ein": counts["ein"],
                "timestamp": datetime.now(timezone.utc).isoformat(),
            },
        )
    return redacted


async def ai_sonnet(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1200,
    temperature: float = 0.2,
    document_id: Optional[str] = None,
    fallback_on_truncation: bool = False,
    reasoning_effort: Optional[str] = None,
) -> str:
    """Unified complex call; truncation fallback is document-analyzer opt-in.

    reasoning_effort: forwarded to OpenRouter as {"reasoning": {"effort": ...}}.
    Chat callers pass "low" so hidden reasoning cannot starve the visible
    answer (reasoning tokens count against max_tokens). None = unchanged payload.
    """

    user_content = _apply_llm_redaction(user_content, document_id)
    errors = []

    # Try OpenRouter primary
    result = await _try_openrouter(
        call_openrouter_sonnet,
        system_prompt, user_content, max_tokens, temperature,
        errors,
        call_kwargs={
            "fallback_on_truncation": fallback_on_truncation,
            "reasoning_effort": reasoning_effort,
        },
        reasoning_effort=reasoning_effort,
    )
    if result is not None:
        return result

    # Last resort: Ollama emergency fallback
    result = await _try_ollama(
        call_ollama_sonnet,
        system_prompt, user_content, max_tokens, temperature,
        errors
    )
    if result is not None:
        return result

    raise AIClientError(f"All AI providers failed. Errors: {'; '.join(errors)}")


async def ai_haiku(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 400,
    temperature: float = 0.3,
    document_id: Optional[str] = None
) -> str:
    """
    Unified AI call for quick suggestion tasks.
    Tries OpenRouter (Gemini) first, falls back to Ollama.
    """
    user_content = _apply_llm_redaction(user_content, document_id)
    errors = []

    result = await _try_openrouter(
        call_openrouter_haiku,
        system_prompt, user_content, max_tokens, temperature,
        errors
    )
    if result is not None:
        return result

    result = await _try_ollama(
        call_ollama_haiku,
        system_prompt, user_content, max_tokens, temperature,
        errors
    )
    if result is not None:
        return result

    raise AIClientError(f"All AI providers failed. Errors: {'; '.join(errors)}")


async def ai_draft_stream(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 2000,
    temperature: float = 0.3,
    document_id: Optional[str] = None,
    reasoning_effort: Optional[str] = None,
):
    """
    Streaming version of ai_draft.
    Yields content text chunks as they arrive from the AI model.
    Tries OpenRouter (Gemini) first, falls back to non-streaming if needed.

    Raises AIClientError if ALL providers fail — does NOT yield a soft
    error string as a token chunk (that would be indistinguishable from
    a real AI response and cause the stream to end without a proper
    'error' event, resulting in "The connection was interrupted" on the
    frontend).
    """
    user_content = _apply_llm_redaction(user_content, document_id)
    if OPENROUTER_AVAILABLE and OPENROUTER_API_KEY:
        try:
            from openrouter_client import call_openrouter_sonnet_stream
            async for chunk in call_openrouter_sonnet_stream(
                system_prompt, user_content, max_tokens, temperature,
                reasoning_effort=reasoning_effort
            ):
                yield chunk
            return
        except Exception as e:
            logger.warning(f"OpenRouter streaming failed: {e}, falling back to batch")

    # Fallback: non-streaming, yield the whole response at once
    try:
        result = await ai_sonnet(
            system_prompt, user_content, max_tokens, temperature,
            reasoning_effort=reasoning_effort
        )
        if result:
            yield result
    except AIClientError as e:
        logger.error(f"All AI providers failed for streaming: {e}")
        raise


# Aliases for ai_service.py
async def ai_draft(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1200,
    temperature: float = 0.2,
    reasoning_effort: Optional[str] = None
) -> str:
    """Alias for ai_sonnet - drafting tasks"""
    return await ai_sonnet(
        system_prompt, user_content, max_tokens, temperature,
        reasoning_effort=reasoning_effort
    )


async def ai_suggest(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 400,
    temperature: float = 0.3
) -> str:
    """Alias for ai_haiku - quick suggestions"""
    return await ai_haiku(system_prompt, user_content, max_tokens, temperature)


async def ai_health_check() -> dict:
    """
    Health check for all AI providers.
    Returns status dict for monitoring.
    """
    result = {
        "openrouter": {
            "available": False,
            "configured": bool(OPENROUTER_API_KEY),
            "default_model": OPENROUTER_DEFAULT_MODEL,
            "fallback_model": OPENROUTER_FALLBACK_MODEL,
            "error": None
        },
        "ollama": {
            "available": False,
            "configured": False,
            "host": None,
            "host_is_default": None,
            "error": None
        },
        "primary": "openrouter"
    }

    # Check OpenRouter
    if OPENROUTER_AVAILABLE and OPENROUTER_API_KEY:
        try:
            if await ping_openrouter():
                result["openrouter"]["available"] = True
            else:
                result["openrouter"]["error"] = "Ping failed"
        except Exception as e:
            result["openrouter"]["error"] = str(e)
    elif not OPENROUTER_API_KEY:
        result["openrouter"]["error"] = "OPENROUTER_API_KEY not set"
    else:
        result["openrouter"]["error"] = "openrouter_client module not importable"

    # Check Ollama (emergency fallback). Report facts, separately:
    #   configured: a non-default OLLAMA_HOST was supplied
    #   available:   the host actually answered (live ping)
    #   host_is_default: OLLAMA_HOST unset, so it points at localhost — fine on a
    #     dev box, but nothing is listening there on a container host like
    #     Railway. `available` stays truthful in both cases; the flag explains why.
    if OLLAMA_AVAILABLE:
        try:
            import ollama_client as _ollama_client
            host = _ollama_client.OLLAMA_HOST
            host_is_default = host.rstrip('/') == "http://localhost:11434"
            result["ollama"]["host"] = host
            result["ollama"]["configured"] = not host_is_default
            result["ollama"]["host_is_default"] = host_is_default
            if await ping_ollama():
                result["ollama"]["available"] = True
            else:
                result["ollama"]["error"] = f"Ollama unreachable at {host}"
        except Exception as e:
            result["ollama"]["error"] = str(e)
    else:
        result["ollama"]["error"] = "ollama_client module not importable"

    return result
