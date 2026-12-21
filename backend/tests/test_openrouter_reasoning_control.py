"""Reasoning-effort control for OpenRouter chat calls.

Root cause these tests pin (2026-12-19 prod incident, ~2/11 chat replies empty):
both configured models are REASONING models. Reasoning tokens count against
`max_tokens`, and the share is set by reasoning effort (low≈20%, high≈80%).
Uncontrolled, the model can spend the whole budget on hidden reasoning and
return no visible content, or hit the cap mid-answer (finish_reason="length").

All HTTP is mocked — no real network calls. `urlopen` is patched exactly the
way tests/test_declaration_analysis_failures.py does it.
"""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_openrouter_reasoning_test")

import ai_client
import openrouter_client


class _MockHTTPResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


def _ok(content="Here is your answer."):
    return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}


def _empty():
    return {"choices": [{"message": {"role": "assistant", "content": ""}, "finish_reason": "length"}]}


def _truncated(content="partial answer that got cut"):
    return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "length"}]}


@pytest.fixture
def http_calls(monkeypatch):
    """Patch urlopen; return a list that captures each outbound request body."""
    captured = []

    def install(responder):
        """responder(index, request_body_dict) -> response dict (or raises)."""

        def fake_urlopen(req, *args, **kwargs):
            body = json.loads(req.data.decode("utf-8"))
            captured.append(body)
            result = responder(len(captured) - 1, body)
            if isinstance(result, Exception):
                raise result
            return _MockHTTPResponse(result)

        monkeypatch.setattr(openrouter_client, "OPENROUTER_API_KEY", "local-test-key")
        monkeypatch.setattr(openrouter_client.urllib.request, "urlopen", fake_urlopen)
        return captured

    install.captured = captured
    return install


# ---------------------------------------------------------------------------
# Payload shape
# ---------------------------------------------------------------------------

def test_reasoning_parameter_included_for_reasoning_capable_model(http_calls):
    captured = http_calls(lambda i, body: _ok())
    out = openrouter_client._call_openrouter(
        "deepseek/deepseek-v4.1-flash", "sys", "user", max_tokens=4000, temperature=0.3,
        reasoning_effort="low",
    )
    assert out == "Here is your answer."
    assert len(captured) == 1
    body = captured[0]
    assert body["reasoning"] == {"effort": "low"}
    assert body["max_tokens"] == 4000
    assert body["model"] == "deepseek/deepseek-v4.1-flash"
    # Nothing else in the payload changed shape.
    assert set(body) == {"model", "messages", "max_tokens", "temperature", "reasoning"}


def test_model_without_reasoning_support_still_valid_and_param_omitted(http_calls):
    """A non-reasoning model: no crash, and the parameter is simply not sent."""
    captured = http_calls(lambda i, body: _ok())
    out = openrouter_client._call_openrouter(
        "meta-llama/llama-3.1-8b-instruct", "sys", "user", max_tokens=4000, temperature=0.3,
    )
    assert out == "Here is your answer."
    assert len(captured) == 1
    assert "reasoning" not in captured[0]
    # Payload is byte-identical in shape to the pre-change request.
    assert set(captured[0]) == {"model", "messages", "max_tokens", "temperature"}


def test_reasoning_param_helper_omits_for_none_and_empty():
    assert openrouter_client._reasoning_param(None) is None
    assert openrouter_client._reasoning_param("") is None
    assert openrouter_client._reasoning_param("low") == {"effort": "low"}


def test_stream_payload_carries_reasoning_effort(monkeypatch):
    sent = []
    monkeypatch.setattr(openrouter_client, "OPENROUTER_API_KEY", "local-test-key")

    def fake_stream(req, *args, **kwargs):
        sent.append(json.loads(req.data.decode("utf-8")))

        class _Resp:
            def readline(self):
                return b""

            def close(self):
                pass

        return _Resp()

    monkeypatch.setattr(openrouter_client.urllib.request, "urlopen", fake_stream)
    chunks = list(openrouter_client._call_openrouter_stream(
        "google/gemini-3.8-flash", "sys", "user", max_tokens=4000, temperature=0.3,
        reasoning_effort="low",
    ))
    assert chunks == []
    assert sent[0]["stream"] is True
    assert sent[0]["reasoning"] == {"effort": "low"}


# ---------------------------------------------------------------------------
# Empty-content retry guard
# ---------------------------------------------------------------------------

def test_empty_content_with_reasoning_retries_exactly_once_disabled(http_calls):
    captured = http_calls(lambda i, body: _ok() if i == 1 else _empty())
    out = openrouter_client._call_openrouter(
        "deepseek/deepseek-v4.1-flash", "sys", "user", max_tokens=4000,
        reasoning_effort="low",
    )
    assert out == "Here is your answer."
    # Exactly two calls: the original and ONE retry.
    assert len(captured) == 2
    assert captured[0]["reasoning"] == {"effort": "low"}
    # Retry disables reasoning outright.
    assert captured[1]["reasoning"] == {"effort": "none"}
    # Everything else about the request is identical.
    same = {k: v for k, v in captured[0].items() if k != "reasoning"}
    assert same == {k: v for k, v in captured[1].items() if k != "reasoning"}


def test_empty_content_twice_raises_after_single_retry(http_calls):
    captured = http_calls(lambda i, body: _empty())
    with pytest.raises(openrouter_client.OpenRouterClientError, match="empty content"):
        openrouter_client._call_openrouter(
            "deepseek/deepseek-v4.1-flash", "sys", "user", max_tokens=4000,
            reasoning_effort="low",
        )
    # Bounded: never more than the original + one retry.
    assert len(captured) == 2


def test_empty_content_without_reasoning_is_not_retried(http_calls):
    """Callers that never asked for reasoning keep the old behaviour (no retry)."""
    captured = http_calls(lambda i, body: _empty())
    with pytest.raises(openrouter_client.OpenRouterClientError, match="empty content"):
        openrouter_client._call_openrouter("fixture-model", "sys", "user")
    assert len(captured) == 1
    assert "reasoning" not in captured[0]


def test_retry_rejected_by_mandatory_reasoning_model_keeps_original_error(monkeypatch):
    """gemini-3.8-flash rejects effort "none" with a 4xx. That must surface as the
    original empty-content error, not as a new 'error 400' failure mode."""
    import urllib.error
    from email.message import Message

    captured = []
    monkeypatch.setattr(openrouter_client, "OPENROUTER_API_KEY", "local-test-key")

    def _http_error():
        hdrs = Message()
        hdrs.add_header("Content-Type", "application/json")
        return urllib.error.HTTPError(
            "https://openrouter.ai/api/v1/chat/completions", 400, "Bad Request", hdrs, None
        )

    def fake_urlopen(req, *args, **kwargs):
        captured.append(json.loads(req.data.decode("utf-8")))
        if len(captured) == 1:
            return _MockHTTPResponse(_empty())
        raise _http_error()

    monkeypatch.setattr(openrouter_client.urllib.request, "urlopen", fake_urlopen)

    with pytest.raises(openrouter_client.OpenRouterClientError, match="empty content"):
        openrouter_client._call_openrouter(
            "google/gemini-3.8-flash", "sys", "user", max_tokens=4000,
            reasoning_effort="low",
        )
    assert len(captured) == 2
    assert captured[1]["reasoning"] == {"effort": "none"}


# ---------------------------------------------------------------------------
# Truncation still a typed failure after the retry
# ---------------------------------------------------------------------------

def test_truncated_response_still_raises_truncated_after_retry(http_calls):
    captured = http_calls(lambda i, body: _empty() if i == 0 else _truncated())
    with pytest.raises(openrouter_client.OpenRouterOutputTruncatedError, match="truncated"):
        openrouter_client._call_openrouter(
            "deepseek/deepseek-v4.1-flash", "sys", "user", max_tokens=4000,
            reasoning_effort="low",
        )
    assert len(captured) == 2


def test_truncated_first_attempt_is_not_retried(http_calls):
    captured = http_calls(lambda i, body: _truncated())
    with pytest.raises(openrouter_client.OpenRouterOutputTruncatedError):
        openrouter_client._call_openrouter(
            "deepseek/deepseek-v4.1-flash", "sys", "user", max_tokens=4000,
            reasoning_effort="low",
        )
    assert len(captured) == 1


# ---------------------------------------------------------------------------
# Wiring: ai_client fallback model + chat_service chat paths
# ---------------------------------------------------------------------------

async def test_ai_client_passes_reasoning_effort_to_fallback_model(monkeypatch):
    """ai_client's own fallback-model call must forward reasoning_effort, or the
    fallback reasoning model would run at its default 'high' and repeat the
    failure the fallback exists to fix."""
    attempts = []

    def complete(model, system_prompt, user_content, max_tokens, temperature, reasoning_effort=None):
        attempts.append((model, reasoning_effort))
        if model == "primary-fixture":
            raise openrouter_client.OpenRouterClientError("OpenRouter returned empty content")
        return "fallback answer"

    monkeypatch.setattr(openrouter_client, "OPENROUTER_DEFAULT_MODEL", "primary-fixture")
    monkeypatch.setattr(openrouter_client, "OPENROUTER_FALLBACK_MODEL", "fallback-fixture")
    # ai_client._try_openrouter reads ITS OWN module constant for the fallback id.
    monkeypatch.setattr(ai_client, "OPENROUTER_FALLBACK_MODEL", "fallback-fixture")
    monkeypatch.setattr(openrouter_client, "OPENROUTER_API_KEY", "local-test-key")
    monkeypatch.setattr(ai_client, "OPENROUTER_API_KEY", "local-test-key")
    # call_openrouter_sonnet and the lazy `from openrouter_client import
    # _call_openrouter` in _try_openrouter both resolve through the module
    # global, so one patch covers the primary and the fallback call.
    monkeypatch.setattr(openrouter_client, "_call_openrouter", complete)

    out = await ai_client._try_openrouter(
        openrouter_client.call_openrouter_sonnet, "sys", "user", 4000, 0.3, [],
        call_kwargs={"reasoning_effort": "low"}, reasoning_effort="low",
    )
    assert out == "fallback answer"
    assert len(attempts) == 2
    assert attempts[0] == ("primary-fixture", "low")
    assert attempts[1] == ("fallback-fixture", "low")


def test_chat_reply_paths_request_low_reasoning_and_larger_budget():
    """The Trust Assistant reply sites must opt in: low effort + a budget that
    fits reasoning + answer. Guard the two sites by reading the source so the
    contract cannot silently regress."""
    import inspect
    import chat_service

    assert chat_service.CHAT_REPLY_REASONING_EFFORT == "low"
    # Budget must leave room for a real answer after the ~20% reasoning share.
    budget = chat_service.CHAT_REPLY_MAX_TOKENS
    assert budget >= 4000
    assert budget * 0.8 >= 2000, "visible share must be at least the old total budget"

    src = inspect.getsource(chat_service.generate_response)
    assert "max_tokens=CHAT_REPLY_MAX_TOKENS" in src
    assert "reasoning_effort=CHAT_REPLY_REASONING_EFFORT" in src
    src_stream = inspect.getsource(chat_service.generate_response_stream)
    assert "max_tokens=CHAT_REPLY_MAX_TOKENS" in src_stream
    assert "reasoning_effort=CHAT_REPLY_REASONING_EFFORT" in src_stream
