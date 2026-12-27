"""
OpenRouter Client - Wrapper for OpenRouter API calls
Uses Google Gemini via OpenRouter as the primary AI backbone for TrustOffice.

Models available via OpenRouter:
- google/gemini-2.5-flash   (recommended primary)
- google/gemini-2.5-pro     (complex tasks)
- moonshotai/kimi-k2.6      (coding-intensive)
- z-ai/glm-5.1             (long-context)

All models use the same OpenAI-compatible /v1/chat/completions endpoint.

Environment:
- OPENROUTER_API_KEY (required): Your OpenRouter API key
- OPENROUTER_DEFAULT_MODEL (default: google/gemini-2.5-flash)
- OPENROUTER_FALLBACK_MODEL (default: google/gemini-2.5-pro)
"""
import os
import json
import logging
import asyncio
import urllib.request
import urllib.error
import contextvars
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ==================== LAST-CALL TOKEN USAGE ====================
# Every call returns a plain string, and there are ~20 call sites that unpack it
# directly (`content = await call_openrouter(...)`). Rather than change that
# return type, each successful call publishes the provider-reported token usage
# here; callers that care about metering read it immediately after the await.
#
# A ContextVar (not a module global) so concurrent requests cannot read each
# other's usage — two users' calls interleave freely on the event loop.
_last_usage: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "openrouter_last_usage", default=None
)


def last_token_usage() -> Optional[dict]:
    """Token usage reported by the most recent call on THIS task.

    Returns {"model", "prompt_tokens", "completion_tokens", "total_tokens"} or
    None if no call has completed on this task. None means "unknown" — metering
    treats it as zero tokens rather than inventing a number.
    """
    u = _last_usage.get()
    return dict(u) if u else None


def _publish_usage(model: Optional[str], response_data: dict, usage_out: Optional[dict] = None) -> None:
    """Record the provider's `usage` block for the caller. Never raises.

    Two sinks on purpose: the ContextVar (for same-task reads) and `usage_out`, a
    mutable dict owned by the async wrapper. `_call_openrouter` runs inside
    `asyncio.to_thread`, and a ContextVar set in that worker thread is discarded
    when the thread ends — it never reaches the awaiting task. Passing a dict in
    and mutating it does cross the boundary, so the wrapper can publish the real
    usage to the ContextVar after the await returns.
    """
    try:
        usage = response_data.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        rec = {
            "model": model,
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(
                usage.get("total_tokens")
                or (int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0))
            ),
        }
        if isinstance(usage_out, dict):
            usage_out.update(rec)
        _last_usage.set(rec)
    except Exception as exc:  # pragma: no cover - defensive
        logger.debug(f"usage capture failed (non-fatal): {exc}")

OPENROUTER_API_KEY = os.environ.get('OPENROUTER_API_KEY')
# Model generation upgrade (2026-12-12, Jeff-approved): newest-gen Flash class for
# both conversation and document reading. Verified on OpenRouter catalog 2026-12-12:
# google/gemini-3.8-flash live, text+image input, $0.825/M in / $4.125/M out.
# Fallback ladder kept: 2.5-pro → Ollama emergency fallback (in ai_client). Env vars still override.
OPENROUTER_DEFAULT_MODEL = os.environ.get(
    'OPENROUTER_DEFAULT_MODEL',
    'google/gemini-3.8-flash'
)
OPENROUTER_FALLBACK_MODEL = os.environ.get(
    'OPENROUTER_FALLBACK_MODEL',
    'google/gemini-2.5-pro'
)
OPENROUTER_BASE_URL = 'https://openrouter.ai/api/v1/chat/completions'

# Health-check budget. Reasoning models emit nothing until they finish thinking,
# so a tiny budget returns content=None / finish_reason='length' even when the
# provider is healthy. 200 tokens is enough for a short reasoning pass plus the
# one-word answer, and costs a fraction of a cent.
PING_MAX_TOKENS = int(os.environ.get('OPENROUTER_PING_MAX_TOKENS', '200'))
OPENROUTER_REFERRER = 'https://trustoffice.app'


class OpenRouterClientError(Exception):
    """Custom exception for OpenRouter API errors"""
    pass


class OpenRouterUnavailableError(OpenRouterClientError):
    """OpenRouter is unreachable or rate-limited"""
    pass


class OpenRouterOutputTruncatedError(OpenRouterClientError):
    """The provider stopped at the output limit; do not parse partial JSON."""
    pass


# Reasoning control (2026-12-19, prod incident: ~2/11 chat replies empty).
# Both configured models are REASONING models; per OpenRouter docs reasoning
# tokens are billed as output tokens AND count against `max_tokens`. With the
# model's default effort ("high" for deepseek/deepseek-v4.1-flash ≈ 80% of the
# output budget) a 2000-token request can spend everything on hidden reasoning
# and return zero visible content, or hit the cap mid-answer
# (finish_reason="length" -> OpenRouterOutputTruncatedError).
#
# Payload shape sent to /v1/chat/completions (verified against OpenRouter docs
# 2026-12-19, "Reasoning Tokens" guide): "reasoning": {"effort": "<level>"}
# Effort is a share of max_tokens: low≈20%, medium≈50%, high≈80%.
# Chat callers ask for FLOOR ("low"): the lowest value every reasoning model here
# accepts. DISABLED ("none") turns reasoning off entirely — accepted by
# deepseek/deepseek-v4.1-flash, REJECTED by mandatory-reasoning models such as
# gemini-3.8-flash — so it is only ever sent as the one-shot empty-content retry
# probe, never as the first request. A non-reasoning model ignores the field;
# we never send "reasoning" unless a caller asks for it, so other callers are
# byte-for-byte unchanged.
REASONING_EFFORT_FLOOR = "low"
REASONING_EFFORT_DISABLED = "none"


def _reasoning_param(reasoning_effort: Optional[str]) -> Optional[dict]:
    """Return the `reasoning` request object for an effort, or None to omit it."""
    if not reasoning_effort:
        return None
    return {"effort": reasoning_effort}


def _call_openrouter(
    model: str,
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1000,
    temperature: float = 0.3,
    reasoning_effort: Optional[str] = None,
    usage_out: Optional[dict] = None,
) -> str:
    """
    Call OpenRouter chat completions API (non-streaming).

    Args:
        model: Model ID (e.g., 'google/gemini-2.5-flash')
        system_prompt: System message
        user_content: User message
        max_tokens: Maximum tokens in response
        temperature: Temperature (0-1)
        reasoning_effort: Optional reasoning effort ('low'|'medium'|'high').
            Appends {"reasoning": {"effort": ...}} to the payload. Omitted when
            None so callers on non-reasoning models send today's exact payload.

    Returns:
        str: The assistant's response text

    Raises:
        OpenRouterUnavailableError: If OpenRouter is unreachable or returns 5xx
        OpenRouterOutputTruncatedError: If the provider stopped at max_tokens
        OpenRouterClientError: For 4xx errors or malformed responses
    """
    if not OPENROUTER_API_KEY:
        logger.error("OPENROUTER_API_KEY not set - cannot make AI API calls")
        raise OpenRouterClientError("OPENROUTER_API_KEY not configured")

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_content})

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    reasoning_param = _reasoning_param(reasoning_effort)
    if reasoning_param is not None:
        payload["reasoning"] = reasoning_param

    data = json.dumps(payload).encode('utf-8')

    headers = {
        'Authorization': f'Bearer {OPENROUTER_API_KEY}',
        'Content-Type': 'application/json',
        'HTTP-Referer': OPENROUTER_REFERRER,
        'X-Title': 'TrustOffice',
        'Accept': 'application/json',
    }

    req = urllib.request.Request(
        OPENROUTER_BASE_URL,
        data=data,
        headers=headers,
        method='POST'
    )

    def _attempt() -> str:
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                response_data = json.loads(resp.read().decode('utf-8'))

            if 'error' in response_data:
                err = response_data['error']
                # OpenRouter sometimes returns the error as a plain string (or an
                # array) instead of an object — guard so .get can never crash
                # (2026-09-22 prod incident: AttributeError → 500 on every chat).
                if isinstance(err, dict):
                    msg = err.get('message', str(err))
                    code = err.get('code', '')
                else:
                    msg = str(err)
                    code = ''
                logger.error(f"OpenRouter API error: {code} — {msg}")
                raise OpenRouterClientError(f"OpenRouter error: {msg}")

            choices = response_data.get('choices', [])
            if not choices:
                raise OpenRouterClientError("OpenRouter returned no choices")

            _first = choices[0] if isinstance(choices[0], dict) else {}
            _msg = _first.get('message', {}) if isinstance(_first, dict) else {}
            if not isinstance(_msg, dict):
                _msg = {}
            content = _msg.get('content', '')
            if not content:
                raise OpenRouterClientError("OpenRouter returned empty content")

            # A successful HTTP response can still contain a partial completion.
            # Never hand truncated JSON to a parser and mislabel it as malformed.
            if _first.get("finish_reason") == "length":
                raise OpenRouterOutputTruncatedError("OpenRouter response was truncated before completion")

            _publish_usage(model, response_data, usage_out)
            return content.strip()

        except urllib.error.HTTPError as e:
            body = e.read().decode('utf-8', errors='ignore')
            logger.error(f"OpenRouter HTTP error {e.code}: {body}")
            if e.code >= 500:
                raise OpenRouterUnavailableError(f"OpenRouter server error: {e.code}")
            raise OpenRouterClientError(f"OpenRouter error {e.code}: {body}")

        except urllib.error.URLError as e:
            logger.error(f"OpenRouter connection error: {e.reason}")
            raise OpenRouterUnavailableError(f"Cannot reach OpenRouter: {e.reason}")

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse OpenRouter response: {e}")
            raise OpenRouterClientError("Invalid JSON from OpenRouter")

        except OpenRouterClientError:
            raise

        except Exception as e:
            logger.error(f"Unexpected OpenRouter error: {e}")
            raise OpenRouterClientError(f"Unexpected error: {str(e)}")

    try:
        return _attempt()
    except OpenRouterClientError as first_error:
        # 2026-12-19 FAIL-SAFE: the `reasoning` parameter is documented by
        # OpenRouter but was never exercised against an authenticated live
        # request for these models. If the provider rejects the parameter, the
        # user must NOT get a harder failure than before it was added. Detect a
        # 4xx (400/422) that implicates the parameter and retry ONCE with it
        # removed, reproducing the pre-change request byte for byte. Auth (401)
        # and not-found (404) are NOT parameter rejections and are left alone.
        _err_text = str(first_error).lower()
        _rejected_reasoning = (
            reasoning_effort
            and "reasoning" in _err_text
            and ("error 400" in _err_text or "error 422" in _err_text)
        )
        if _rejected_reasoning:
            logger.warning(
                "OpenRouter rejected the reasoning parameter (%s); retrying once "
                "without it to preserve pre-change behaviour", first_error
            )
            payload.pop("reasoning", None)
            req = urllib.request.Request(
                OPENROUTER_BASE_URL,
                data=json.dumps(payload).encode('utf-8'),
                headers=headers,
                method='POST'
            )
            try:
                return _attempt()
            except OpenRouterClientError as plain_error:
                logger.error("Retry without reasoning parameter also failed: %s", plain_error)
                raise plain_error

        # Empty-content guard (2026-12-19): hidden reasoning starving the visible
        # answer is the dominant live failure. Retry ONCE with reasoning DISABLED
        # before reporting a provider failure. Bounded: only when the caller
        # actually asked for reasoning control (never for callers that did not,
        # whose request is unchanged), only on the empty-content path, never on
        # truncation/HTTP/unavailable errors (those fall through to the model
        # fallback as before). Cost: at most one extra call on a request that
        # already failed. Models that forbid disabling reasoning reject the retry
        # with a 4xx; that case keeps the original empty-content diagnosis.
        is_empty_content = "empty content" in str(first_error)
        if not (is_empty_content and reasoning_effort):
            raise
        logger.warning(
            "OpenRouter returned empty content with reasoning effort=%s; "
            "retrying once with reasoning disabled (%s)", reasoning_effort, REASONING_EFFORT_DISABLED
        )
        payload["reasoning"] = _reasoning_param(REASONING_EFFORT_DISABLED)
        req = urllib.request.Request(
            OPENROUTER_BASE_URL,
            data=json.dumps(payload).encode('utf-8'),
            headers=headers,
            method='POST'
        )
        try:
            return _attempt()
        except OpenRouterClientError as retry_error:
            if isinstance(retry_error, OpenRouterOutputTruncatedError):
                raise
            if "empty content" in str(retry_error):
                raise OpenRouterClientError(
                    "OpenRouter returned empty content (also after one retry with reasoning disabled)"
                ) from retry_error
            if "OpenRouter error 4" in str(retry_error):
                # Mandatory-reasoning models (e.g. gemini-3.8-flash) reject
                # effort "none" with a 4xx. The first empty-content error is the
                # real diagnosis; do not mask it behind the probe's rejection.
                logger.info("Reasoning-disabled retry rejected by provider; keeping original empty-content error")
                raise first_error
            raise


def _call_openrouter_raw(
    model: str,
    messages: list,
    max_tokens: int = 1200,
    temperature: float = 0.3,
    tools: Optional[list] = None,
    tool_choice: Optional[Any] = None,
    usage_out: Optional[dict] = None,
) -> dict:
    """Chat completion returning the raw assistant message.

    Exists because `_call_openrouter` flattens the response to a string, which
    throws away `tool_calls` — the whole point of native tool calling. Kept
    deliberately narrow and separate so the string path every existing caller
    depends on is untouched: no retries, no reasoning-parameter juggling, no
    garbled-output heuristics. Raises the same error classes.

    Returns:
        {"content": str, "tool_calls": list, "finish_reason": str|None}
    """
    if not OPENROUTER_API_KEY:
        raise OpenRouterClientError("OPENROUTER_API_KEY not configured")

    payload: dict = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if tools:
        payload["tools"] = tools
    if tool_choice is not None:
        payload["tool_choice"] = tool_choice

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": OPENROUTER_REFERRER,
        "X-Title": "TrustOffice",
        "Accept": "application/json",
    }

    try:
        with urllib.request.urlopen(
            urllib.request.Request(
                OPENROUTER_BASE_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers=headers,
                method="POST",
            ),
            timeout=60,
        ) as resp:
            body = json.loads(resp.read().decode("utf-8"))

        if isinstance(body.get("error"), dict):
            raise OpenRouterClientError(
                f"OpenRouter error: {body['error'].get('message', body['error'])}"
            )

        choices = body.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            raise OpenRouterClientError("OpenRouter returned no choices")

        message = choices[0].get("message") or {}
        if not isinstance(message, dict):
            raise OpenRouterClientError("OpenRouter returned malformed message")

        _publish_usage(model, body, usage_out)
        return {
            "content": message.get("content") or "",
            "tool_calls": message.get("tool_calls") or [],
            "finish_reason": choices[0].get("finish_reason"),
        }

    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="ignore")
        logger.error(f"OpenRouter raw HTTP error {e.code}: {detail}")
        if e.code >= 500:
            raise OpenRouterUnavailableError(f"OpenRouter server error: {e.code}")
        raise OpenRouterClientError(f"OpenRouter error {e.code}: {detail}")
    except urllib.error.URLError as e:
        raise OpenRouterUnavailableError(f"Cannot reach OpenRouter: {e.reason}")
    except json.JSONDecodeError as e:
        raise OpenRouterClientError(f"Invalid JSON from OpenRouter: {e}")


def _call_openrouter_vision(
    model: str,
    system_prompt: str,
    user_content: str,
    image_b64: str,
    image_mime: str = "image/jpeg",
    max_tokens: int = 400,
    temperature: float = 0.3,
) -> str:
    """
    Call OpenRouter chat completions API with a multimodal image payload.
    Returns the assistant's response text.
    """
    if not OPENROUTER_API_KEY:
        logger.error("OPENROUTER_API_KEY not set - cannot make AI API calls")
        raise OpenRouterClientError("OPENROUTER_API_KEY not configured")

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    content_parts = [
        {"type": "text", "text": user_content},
        {
            "type": "image_url",
            "image_url": {"url": f"data:{image_mime};base64,{image_b64}"},
        },
    ]
    messages.append({"role": "user", "content": content_parts})

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }

    data = json.dumps(payload).encode("utf-8")

    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": OPENROUTER_REFERRER,
        "X-Title": "TrustOffice",
        "Accept": "application/json",
    }

    req = urllib.request.Request(
        OPENROUTER_BASE_URL,
        data=data,
        headers=headers,
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            response_data = json.loads(resp.read().decode("utf-8"))

        if "error" in response_data:
            err = response_data["error"]
            if isinstance(err, dict):
                msg = err.get("message", str(err))
                code = err.get("code", "")
            else:
                msg = str(err)
                code = ""
            logger.error(f"OpenRouter API error: {code} — {msg}")
            raise OpenRouterClientError(f"OpenRouter error: {msg}")

        choices = response_data.get("choices", [])
        if not choices:
            raise OpenRouterClientError("OpenRouter returned no choices")

        _first = choices[0] if isinstance(choices[0], dict) else {}
        _msg = _first.get("message", {}) if isinstance(_first, dict) else {}
        if not isinstance(_msg, dict):
            _msg = {}
        content = _msg.get("content", "")
        if not content:
            raise OpenRouterClientError("OpenRouter returned empty content")

        _publish_usage(model, response_data)
        return content.strip()

    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        logger.error(f"OpenRouter HTTP error {e.code}: {body}")
        if e.code >= 500:
            raise OpenRouterUnavailableError(f"OpenRouter server error: {e.code}")
        raise OpenRouterClientError(f"OpenRouter error {e.code}: {body}")

    except urllib.error.URLError as e:
        logger.error(f"OpenRouter connection error: {e.reason}")
        raise OpenRouterUnavailableError(f"Cannot reach OpenRouter: {e.reason}")

    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse OpenRouter response: {e}")
        raise OpenRouterClientError("Invalid JSON from OpenRouter")

    except Exception as e:
        logger.error(f"Unexpected OpenRouter error: {e}")
        raise OpenRouterClientError(f"Unexpected error: {str(e)}")


def _call_openrouter_stream(
    model: str,
    system_prompt: str,
    user_content: str,
    max_tokens: int = 2000,
    temperature: float = 0.3,
    reasoning_effort: Optional[str] = None,
):
    """
    Call OpenRouter chat completions API with streaming enabled.
    Yields content deltas (text chunks) as they arrive.

    Args:
        model: Model ID (e.g., 'google/gemini-2.5-flash')
        system_prompt: System message
        user_content: User message
        max_tokens: Maximum tokens in response
        temperature: Temperature (0-1)
        reasoning_effort: Optional reasoning effort; appends {"reasoning": {"effort": ...}}
            to the payload. Omitted when None.

    Yields:
        str: Content text chunks as they arrive from the API
    Raises:
        OpenRouterUnavailableError: If OpenRouter is unreachable or returns 5xx
        OpenRouterClientError: For 4xx errors or malformed responses
    """
    if not OPENROUTER_API_KEY:
        raise OpenRouterClientError("OPENROUTER_API_KEY not configured")

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_content})

    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
    }
    reasoning_param = _reasoning_param(reasoning_effort)
    if reasoning_param is not None:
        payload["reasoning"] = reasoning_param

    data = json.dumps(payload).encode('utf-8')

    headers = {
        'Authorization': f'Bearer {OPENROUTER_API_KEY}',
        'Content-Type': 'application/json',
        'HTTP-Referer': OPENROUTER_REFERRER,
        'X-Title': 'TrustOffice',
        'Accept': 'text/event-stream',
    }

    req = urllib.request.Request(
        OPENROUTER_BASE_URL,
        data=data,
        headers=headers,
        method='POST'
    )

    try:
        resp = urllib.request.urlopen(req, timeout=120)

        for line in iter(resp.readline, b''):
            if not line:
                continue
            line_str = line.decode('utf-8', errors='ignore').strip()

            if line_str.startswith('data: '):
                data_str = line_str[6:]
                if data_str == '[DONE]':
                    break
                try:
                    chunk = json.loads(data_str)
                    if not isinstance(chunk, dict):
                        continue
                    choices = chunk.get('choices', [])
                    if choices and isinstance(choices[0], dict):
                        delta = choices[0].get('delta', {})
                        if not isinstance(delta, dict):
                            continue
                        content = delta.get('content', '')
                        if content:
                            yield content
                except (json.JSONDecodeError, AttributeError):
                    # Skip malformed chunks (OpenRouter occasionally sends a
                    # bare string/odd shape mid-stream — never crash the stream)
                    continue
        resp.close()

    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', errors='ignore')
        logger.error(f"OpenRouter streaming HTTP error {e.code}: {body}")
        if e.code >= 500:
            raise OpenRouterUnavailableError(f"OpenRouter server error: {e.code}")
        raise OpenRouterClientError(f"OpenRouter error {e.code}: {body}")

    except urllib.error.URLError as e:
        logger.error(f"OpenRouter streaming connection error: {e.reason}")
        raise OpenRouterUnavailableError(f"Cannot reach OpenRouter: {e.reason}")

    except Exception as e:
        logger.error(f"Unexpected OpenRouter streaming error: {e}")
        raise OpenRouterClientError(f"Unexpected error: {str(e)}")


def _fallback_call(
    system_prompt: str,
    user_content: str,
    max_tokens: int,
    temperature: float,
    reasoning_effort: Optional[str] = None,
    usage_out: Optional[dict] = None,
) -> str:
    """Try fallback model if primary fails"""
    if OPENROUTER_FALLBACK_MODEL == OPENROUTER_DEFAULT_MODEL:
        raise OpenRouterClientError("Primary and fallback models are the same")

    logger.info(f"Falling back to OpenRouter model: {OPENROUTER_FALLBACK_MODEL}")
    # Only forward reasoning_effort when set, so a None is a byte-identical call
    # to the pre-change one (and fixed-signature stubs keep working).
    extra = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    return _call_openrouter(
        model=OPENROUTER_FALLBACK_MODEL,
        system_prompt=system_prompt,
        user_content=user_content,
        max_tokens=max_tokens,
        temperature=temperature,
        usage_out=usage_out,
        **extra
    )


async def call_openrouter_sonnet_stream(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 2000,
    temperature: float = 0.3,
    reasoning_effort: Optional[str] = None,
):
    """
    Streaming version of call_openrouter_sonnet.
    Yields content text chunks as they arrive.
    Falls back to fallback model if primary is unavailable.

    Uses iterate_in_threadpool to run the sync urllib generator in a thread,
    preventing event loop blocking during the streaming duration.
    """
    from starlette.concurrency import iterate_in_threadpool

    try:
        sync_gen = _call_openrouter_stream(
            model=OPENROUTER_DEFAULT_MODEL,
            system_prompt=system_prompt,
            user_content=user_content,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        async for chunk in iterate_in_threadpool(sync_gen):
            yield chunk
    except OpenRouterUnavailableError:
        logger.info("Primary model unavailable for streaming, trying fallback")
        sync_gen = _call_openrouter_stream(
            model=OPENROUTER_FALLBACK_MODEL,
            system_prompt=system_prompt,
            user_content=user_content,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
        )
        async for chunk in iterate_in_threadpool(sync_gen):
            yield chunk


async def call_openrouter_sonnet(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1200,
    temperature: float = 0.2,
    fallback_on_truncation: bool = False,
    reasoning_effort: Optional[str] = None
) -> str:
    """Use the existing fallback for outages; truncation retry is explicit opt-in."""
    # Only forward reasoning_effort when set: callers/tests that stub
    # `_call_openrouter` with the original positional signature keep working,
    # and a None (no reasoning control) is byte-identical to the old call.
    extra = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
    try:
        return await asyncio.to_thread(
            _call_openrouter,
            model=OPENROUTER_DEFAULT_MODEL,
            system_prompt=system_prompt,
            user_content=user_content,
            max_tokens=max_tokens,
            temperature=temperature,
            **extra
        )
    except (OpenRouterUnavailableError, OpenRouterOutputTruncatedError) as e:
        if isinstance(e, OpenRouterOutputTruncatedError) and not fallback_on_truncation:
            raise
        return await asyncio.to_thread(
            _fallback_call,
            system_prompt=system_prompt,
            user_content=user_content,
            max_tokens=max_tokens,
            temperature=temperature,
            **extra
        )


async def call_openrouter_haiku(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 400,
    temperature: float = 0.3
) -> str:
    """Convenience wrapper for quick suggestion tasks (Haiku-equivalent)."""
    # usage_out crosses the asyncio.to_thread boundary (a ContextVar set inside
    # the worker thread would be discarded); publish it here, on this task.
    _u: dict = {}
    try:
        try:
            return await asyncio.to_thread(
                _call_openrouter,
                model=OPENROUTER_DEFAULT_MODEL,
                system_prompt=system_prompt,
                user_content=user_content,
                max_tokens=max_tokens,
                temperature=temperature,
                usage_out=_u,
            )
        except OpenRouterUnavailableError:
            return await asyncio.to_thread(
                _fallback_call,
                system_prompt=system_prompt,
                user_content=user_content,
                max_tokens=max_tokens,
                temperature=temperature,
                usage_out=_u,
            )
    finally:
        if _u:
            _last_usage.set(dict(_u))


async def ping_openrouter() -> bool:
    """Quick health check for OpenRouter.

    2026-12-20: this used to ask for content — "Say 'pong' only." with
    max_tokens=5 — and treat an empty answer as a failed ping. Reasoning models
    spend the entire output budget thinking before they emit a single token, so
    at max_tokens=5 (and even 20) the reply comes back with content=None and
    finish_reason='length'. That made a perfectly healthy provider report
    "Ping failed" in /api/ai/health — and because _call_openrouter raises on
    empty content, the ping failed at the client layer too.

    The ping now asks a question whose answer costs one token ("Reply with the
    single word: pong") with enough budget for reasoning plus the answer, so the
    check measures reachability and auth instead of the model's chat budget. If
    the endpoint answers at all, the provider is up.
    """
    if not OPENROUTER_API_KEY:
        return False
    try:
        await asyncio.to_thread(
            _call_openrouter,
            model=OPENROUTER_DEFAULT_MODEL,
            system_prompt="You are a helpful assistant. Answer with one word.",
            user_content="Reply with the single word: pong",
            max_tokens=PING_MAX_TOKENS,
            temperature=0
        )
        return True
    except Exception as e:
        logger.warning(f"OpenRouter ping failed: {e}")
        return False


async def list_openrouter_models() -> list:
    """List available models from OpenRouter"""
    if not OPENROUTER_API_KEY:
        return []
    try:
        req = urllib.request.Request(
            'https://openrouter.ai/api/v1/models',
            headers={
                'Authorization': f'Bearer {OPENROUTER_API_KEY}',
                'Accept': 'application/json',
            }
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode('utf-8'))
        return [m.get('id') for m in data.get('data', [])]
    except Exception as e:
        logger.warning(f"Failed to list OpenRouter models: {e}")
        return []
