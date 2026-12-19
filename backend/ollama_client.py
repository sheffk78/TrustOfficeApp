"""
Ollama Client - Wrapper for Ollama API calls
Emergency AI fallback for TrustOffice (primary is OpenRouter).
Uses Ollama's HTTP API for completions and chat.

Position in the fallback chain (2026-12-19, founder decision): OpenRouter is
the only primary provider and the legacy third-party vendor client has been removed.
This client is the last-resort fallback when OpenRouter fails.

Models:
- Drafting (ai_sonnet equivalent): OLLAMA_MODEL_DRAFT
- Quick suggestions (ai_haiku equivalent): OLLAMA_MODEL_QUICK

Environment:
- OLLAMA_HOST (default: http://localhost:11434) - base URL of the Ollama server.
  On Railway/containers there is NO local Ollama, so this MUST point at a
  reachable remote host (a self-hosted or vendor-hosted Ollama endpoint) or the
  fallback fails closed with "Ollama unavailable".
- OLLAMA_API_KEY (optional) - bearer token for Ollama endpoints that require
  auth (e.g. Ollama Cloud). Sent as "Authorization: Bearer <key>". Only read
  from the environment; never hardcoded.
- OLLAMA_MODEL_DRAFT (default: qwen3.5:9b) - model for minutes drafting
- OLLAMA_MODEL_QUICK (default: qwen3.5:9b) - model for governance suggestions
"""
import os
import json
import logging
import asyncio
import urllib.request
import urllib.error
from typing import Optional

logger = logging.getLogger(__name__)

OLLAMA_HOST = os.environ.get('OLLAMA_HOST', 'http://localhost:11434').rstrip('/')
OLLAMA_MODEL_DRAFT = os.environ.get('OLLAMA_MODEL_DRAFT', 'qwen3.5:9b')
OLLAMA_MODEL_QUICK = os.environ.get('OLLAMA_MODEL_QUICK', 'qwen3.5:9b')
# Optional bearer token for hosted/authenticated Ollama endpoints. Read lazily
# per request so tests and runtime config changes are picked up.
OLLAMA_API_KEY = os.environ.get('OLLAMA_API_KEY')
# Per-request timeout (seconds). Deliberately short for an emergency fallback:
# a host that never answers must fail fast so the request doesn't tie up a
# worker for two minutes. Override with OLLAMA_TIMEOUT_SECONDS if a slow
# self-hosted model legitimately needs longer.
OLLAMA_TIMEOUT_SECONDS = float(os.environ.get('OLLAMA_TIMEOUT_SECONDS', '30'))


def _ollama_headers() -> dict:
    """Request headers for Ollama, adding auth only when a key is configured."""
    headers = {"Content-Type": "application/json"}
    key = os.environ.get('OLLAMA_API_KEY') or OLLAMA_API_KEY
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers

class OllamaClientError(Exception):
    """Custom exception for Ollama API errors"""
    pass


class OllamaUnavailableError(OllamaClientError):
    """Ollama server is unreachable"""
    pass


def _call_ollama_generate(
    model: str,
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1000,
    temperature: float = 0.3
) -> str:
    """
    Call Ollama generate API (non-streaming).
    
    Args:
        model: Ollama model name
        system_prompt: System message
        user_content: User message
        max_tokens: Maximum tokens
        temperature: Temperature (0-1)
    
    Returns:
        str: The assistant's response text
    
    Raises:
        OllamaUnavailableError: If Ollama server is unreachable
        OllamaClientError: If the API call fails
    """
    url = f"{OLLAMA_HOST}/api/generate"
    
    payload = {
        "model": model,
        "prompt": f"{system_prompt}\n\n{user_content}",
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
        }
    }
    
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode('utf-8'),
            headers=_ollama_headers(),
            method='POST'
        )
        
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return data.get('response', '')
    
    except urllib.error.URLError as e:
        # ConnectionRefusedError is the local-Ollama-not-running shape. A remote
        # host that DNS-fails, times out, or drops the connection (typical for a
        # wrong/unreachable OLLAMA_HOST on a container platform) arrives here
        # too and is equally "unreachable" — classify it as such.
        if isinstance(e.reason, ConnectionRefusedError) or isinstance(
            e.reason, (TimeoutError, OSError)
        ):
            logger.error(f"Ollama server unreachable at {OLLAMA_HOST}: {e}")
            raise OllamaUnavailableError(f"Ollama server unreachable at {OLLAMA_HOST}")
        logger.error(f"Ollama API error: {e}")
        raise OllamaClientError(f"Ollama API error: {str(e)}")
    except urllib.error.HTTPError as e:
        # Read error body
        try:
            err_body = e.read().decode('utf-8')[:500]
        except:
            err_body = str(e)
        # 401/403 on a remote host means the endpoint requires auth that was
        # not supplied (OLLAMA_API_KEY) or the key is wrong — surface the
        # status instead of an opaque body so the failure is actionable.
        if e.code in (401, 403):
            logger.error(f"Ollama rejected request auth ({e.code}) at {OLLAMA_HOST}")
            raise OllamaClientError(
                f"Ollama auth rejected ({e.code}) at {OLLAMA_HOST} — set OLLAMA_API_KEY"
            )
        logger.error(f"Ollama HTTP error ({e.code}): {err_body}")
        raise OllamaClientError(f"Ollama HTTP error: {err_body}")
    except json.JSONDecodeError as e:
        logger.error(f"Ollama returned invalid JSON: {e}")
        raise OllamaClientError(f"Invalid JSON from Ollama: {str(e)}")
    except Exception as e:
        logger.error(f"Unexpected error calling Ollama: {e}")
        raise OllamaClientError(f"Unexpected error: {str(e)}")


def _call_ollama_chat(
    model: str,
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1000,
    temperature: float = 0.3
) -> str:
    """
    Call Ollama chat API (non-streaming).
    Preferred over generate for chat-tuned models.
    """
    url = f"{OLLAMA_HOST}/api/chat"
    
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content}
        ],
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
        }
    }
    
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode('utf-8'),
            headers=_ollama_headers(),
            method='POST'
        )
        
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return data.get('message', {}).get('content', '')
    
    except urllib.error.URLError as e:
        # ConnectionRefusedError is the local-Ollama-not-running shape. A remote
        # host that DNS-fails, times out, or drops the connection (typical for a
        # wrong/unreachable OLLAMA_HOST on a container platform) arrives here
        # too and is equally "unreachable" — classify it as such.
        if isinstance(e.reason, ConnectionRefusedError) or isinstance(
            e.reason, (TimeoutError, OSError)
        ):
            logger.error(f"Ollama server unreachable at {OLLAMA_HOST}: {e}")
            raise OllamaUnavailableError(f"Ollama server unreachable at {OLLAMA_HOST}")
        logger.error(f"Ollama API error: {e}")
        raise OllamaClientError(f"Ollama API error: {str(e)}")
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read().decode('utf-8')[:500]
        except:
            err_body = str(e)
        # 401/403 on a remote host means the endpoint requires auth that was
        # not supplied (OLLAMA_API_KEY) or the key is wrong — surface the
        # status instead of an opaque body so the failure is actionable.
        if e.code in (401, 403):
            logger.error(f"Ollama rejected request auth ({e.code}) at {OLLAMA_HOST}")
            raise OllamaClientError(
                f"Ollama auth rejected ({e.code}) at {OLLAMA_HOST} — set OLLAMA_API_KEY"
            )
        logger.error(f"Ollama HTTP error ({e.code}): {err_body}")
        raise OllamaClientError(f"Ollama HTTP error: {err_body}")
    except json.JSONDecodeError as e:
        logger.error(f"Ollama returned invalid JSON: {e}")
        raise OllamaClientError(f"Invalid JSON from Ollama: {str(e)}")
    except Exception as e:
        logger.error(f"Unexpected error calling Ollama: {e}")
        raise OllamaClientError(f"Unexpected error: {str(e)}")


def _is_chat_tuned(model: str) -> bool:
    """Determine if model is chat-tuned (prefers /api/chat)"""
    # Most modern instruction models work better with chat API
    chat_tuned_prefixes = (
        'qwen', 'kimi', 'gemma', 'glm', 'llama', 'mistral', 'deepseek',
        'openclaw', 'openhermes', 'dolphin', 'chat'
    )
    return any(p in model.lower() for p in chat_tuned_prefixes)


async def call_ollama(
    model: str,
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1000,
    temperature: float = 0.3
) -> str:
    """
    Unified Ollama caller - auto-selects generate vs chat API.
    
    Args:
        model: Ollama model name
        system_prompt: System message
        user_content: User message
        max_tokens: Maximum tokens
        temperature: Temperature
    
    Returns:
        str: AI response text
    
    Raises:
        OllamaUnavailableError: Server unreachable
        OllamaClientError: API call failed
    """
    # urllib is blocking; run it in a worker thread so the async caller does
    # not stall the event loop (and every other in-flight request) for the
    # duration of the model call.
    if _is_chat_tuned(model):
        return await asyncio.to_thread(
            _call_ollama_chat, model, system_prompt, user_content, max_tokens, temperature
        )
    else:
        return await asyncio.to_thread(
            _call_ollama_generate, model, system_prompt, user_content, max_tokens, temperature
        )


async def call_ollama_sonnet(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 1200,
    temperature: float = 0.2
) -> str:
    """Drafting-tier call (ai_sonnet equivalent) using OLLAMA_MODEL_DRAFT."""
    return await call_ollama(OLLAMA_MODEL_DRAFT, system_prompt, user_content, max_tokens, temperature)


async def call_ollama_haiku(
    system_prompt: str,
    user_content: str,
    max_tokens: int = 400,
    temperature: float = 0.3
) -> str:
    """Quick-tier call (ai_haiku equivalent) using OLLAMA_MODEL_QUICK."""
    return await call_ollama(OLLAMA_MODEL_QUICK, system_prompt, user_content, max_tokens, temperature)


async def ping_ollama() -> bool:
    """Check if Ollama server is accessible"""
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags", headers=_ollama_headers(), method='GET')
        # to_thread: the ping is blocking urllib and this is an async function.
        def _fetch() -> dict:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return json.loads(resp.read().decode('utf-8'))
        data = await asyncio.to_thread(_fetch)
        models = [m.get('name', '') for m in data.get('models', [])]
        logger.info(f"Ollama reachable. Available models: {models}")
        return True
    except Exception as e:
        logger.error(f"Ollama ping failed: {e}")
        return False


def list_available_models() -> list:
    """Return list of available Ollama model names"""
    try:
        req = urllib.request.Request(f"{OLLAMA_HOST}/api/tags", headers=_ollama_headers(), method='GET')
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            return [m.get('name', '') for m in data.get('models', [])]
    except Exception as e:
        logger.error(f"Cannot list Ollama models: {e}")
        return []
