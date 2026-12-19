"""
Unified AI Client - OpenRouter (Gemini) primary, Claude fallback

This module provides a unified interface for AI calls in TrustOffice.
It uses OpenRouter for access to Google Gemini and other models,
with automatic fallback to Claude if OpenRouter fails.

Primary model via OpenRouter: google/gemini-2.5-flash
Fallback model via OpenRouter: google/gemini-2.5-pro
Emergency fallback: Claude (via claude_client)

Environment variables:
- OPENROUTER_API_KEY: Required for primary provider
- CLAUDE_API_KEY or EMERGENT_LLM_KEY: Required for fallback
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
OPENROUTER_DEFAULT_MODEL = os.environ.get(
    'OPENROUTER_DEFAULT_MODEL',
    'google/gemini-2.5-flash'
)
OPENROUTER_FALLBACK_MODEL = os.environ.get(
    'OPENROUTER_FALLBACK_MODEL',
    'google/gemini-2.5-pro'
)

# Fallback: Claude
CLAUDE_API_KEY = os.environ.get('CLAUDE_API_KEY') or os.environ.get('EMERGENT_LLM_KEY')

AI_PRIMARY_MODEL = OPENROUTER_DEFAULT_MODEL
AI_FALLBACK_MODEL = OPENROUTER_FALLBACK_MODEL
AI_ENABLED = bool(OPENROUTER_API_KEY) or bool(CLAUDE_API_KEY)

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
    from claude_client import (
        call_claude_sonnet, call_claude_haiku,
        ClaudeClientError
    )
    CLAUDE_AVAILABLE = True
except ImportError as e:
    logger.error(f"Claude client not available: {e}")
    CLAUDE_AVAILABLE = False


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
    # one. Try the fallback model once for any primary failure.
    try:
        from openrouter_client import _call_openrouter
        logger.info(f"Trying fallback model: {OPENROUTER_FALLBACK_MODEL}")
        fallback_response = _call_openrouter(
            OPENROUTER_FALLBACK_MODEL,
            system_prompt, user_content, max_tokens, temperature
        )
        if not _is_garbled_response(fallback_response):
            logger.info("OpenRouter fallback model succeeded")
            return fallback_response
        errors.append("OpenRouter fallback model also garbled")
    except Exception as e:
        logger.warning(f"OpenRouter fallback model failed: {e}")
        errors.append(f"OpenRouter fallback model failed: {e}")

    return None


async def _try_claude(
    call_fn,
    system_prompt: str,
    user_content: str,
    max_tokens: int,
    temperature: float,
    errors: list
) -> Optional[str]:
    """Try Claude as final fallback"""
    if not CLAUDE_AVAILABLE or not CLAUDE_API_KEY:
        errors.append("Claude not configured or not available")
        return None

    try:
        logger.info("Falling back to Claude")
        response = await call_fn(system_prompt, user_content, max_tokens, temperature)
        logger.info("Claude succeeded")
        return response
    except ClaudeClientError as e:
        logger.error(f"Claude fallback failed: {e}")
        errors.append(f"Claude error: {e}")
    except Exception as e:
        logger.error(f"Unexpected Claude error: {e}")
        errors.append(f"Unexpected Claude error: {e}")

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
) -> str:
    """Unified complex call; truncation fallback is document-analyzer opt-in."""

    user_content = _apply_llm_redaction(user_content, document_id)
    errors = []

    # Try OpenRouter primary
    result = await _try_openrouter(
        call_openrouter_sonnet,
        system_prompt, user_content, max_tokens, temperature,
        errors,
        call_kwargs={"fallback_on_truncation": fallback_on_truncation},
    )
    if result is not None:
        return result

    # Fallback to Claude
    result = await _try_claude(
        call_claude_sonnet,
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
    Tries OpenRouter (Gemini) first, falls back to Claude.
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

    result = await _try_claude(
        call_claude_haiku,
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
                system_prompt, user_content, max_tokens, temperature
            ):
                yield chunk
            return
        except Exception as e:
            logger.warning(f"OpenRouter streaming failed: {e}, falling back to batch")

    # Fallback: non-streaming, yield the whole response at once
    try:
        result = await ai_sonnet(system_prompt, user_content, max_tokens, temperature)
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
    temperature: float = 0.2
) -> str:
    """Alias for ai_sonnet - drafting tasks"""
    return await ai_sonnet(system_prompt, user_content, max_tokens, temperature)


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
        "claude": {
            "available": False,
            "configured": bool(CLAUDE_API_KEY),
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

    # Check Claude
    if CLAUDE_AVAILABLE and CLAUDE_API_KEY:
        try:
            from claude_client import ping_claude
            if await ping_claude():
                result["claude"]["available"] = True
            else:
                result["claude"]["error"] = "Ping failed"
        except Exception as e:
            result["claude"]["error"] = str(e)
    elif not CLAUDE_API_KEY:
        result["claude"]["error"] = "CLAUDE_API_KEY not set"
    else:
        result["claude"]["error"] = "claude_client module not importable"

    return result
