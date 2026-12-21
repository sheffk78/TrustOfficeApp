"""Fail-safe for the OpenRouter `reasoning` parameter.

The parameter is documented by OpenRouter and listed in the models' public
metadata, but it was never exercised against an authenticated live request for
these two models. If the provider rejects it, chat must degrade to exactly the
pre-change behaviour rather than failing harder than before the parameter
existed. These tests pin that contract with the HTTP layer mocked.
"""
import json
import os
import sys
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import openrouter_client as oc


@pytest.fixture(autouse=True)
def _fake_key(monkeypatch):
    """The client refuses to build a request without a key; tests mock HTTP only."""
    monkeypatch.setattr(oc, "OPENROUTER_API_KEY", "sk-or-test-key", raising=False)


class _FakeResp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok(content="A duty to account requires the trustee to report."):
    return _FakeResp({
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}]
    })


class TestReasoningParameterFailSafe:
    def test_rejected_reasoning_param_retries_without_it_and_succeeds(self):
        """A 400 naming `reasoning` must fall back to the pre-change payload."""
        seen = []

        def fake_urlopen(req, timeout=30):
            body = json.loads(req.data.decode("utf-8"))
            seen.append(body)
            if "reasoning" in body:
                raise oc.urllib.error.HTTPError(
                    req.full_url, 400, "Bad Request", None,
                    __import__("io").BytesIO(
                        b'{"error":{"message":"reasoning is not supported for this model"}}'
                    ),
                )
            return _ok()

        with patch.object(oc.urllib.request, "urlopen", side_effect=fake_urlopen):
            out = oc._call_openrouter(
                "deepseek/deepseek-v4.1-flash", "sys", "user",
                max_tokens=4000, temperature=0.3, reasoning_effort="low",
            )

        assert out.startswith("A duty to account")
        assert len(seen) == 2, f"expected exactly one retry, got {len(seen)} calls"
        assert "reasoning" in seen[0], "first request should carry the parameter"
        assert "reasoning" not in seen[1], "retry must drop the parameter entirely"

    def test_auth_error_is_not_mistaken_for_parameter_rejection(self):
        """401 must NOT trigger the strip-and-retry loop."""
        calls = []

        def fake_urlopen(req, timeout=30):
            calls.append(json.loads(req.data.decode("utf-8")))
            raise oc.urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", None,
                __import__("io").BytesIO(b'{"error":{"message":"User not found"}}'),
            )

        with patch.object(oc.urllib.request, "urlopen", side_effect=fake_urlopen):
            with pytest.raises(oc.OpenRouterClientError):
                oc._call_openrouter(
                    "deepseek/deepseek-v4.1-flash", "sys", "user",
                    max_tokens=4000, temperature=0.3, reasoning_effort="low",
                )

        assert len(calls) == 1, "401 is not a reasoning-param rejection; must not retry"

    def test_successful_request_sends_reasoning_once(self):
        """Happy path: parameter present, exactly one call, no retry."""
        calls = []

        def fake_urlopen(req, timeout=30):
            calls.append(json.loads(req.data.decode("utf-8")))
            return _ok()

        with patch.object(oc.urllib.request, "urlopen", side_effect=fake_urlopen):
            oc._call_openrouter(
                "deepseek/deepseek-v4.1-flash", "sys", "user",
                max_tokens=4000, temperature=0.3, reasoning_effort="low",
            )

        assert len(calls) == 1
        assert calls[0]["reasoning"] == {"effort": "low"}

    def test_no_reasoning_requested_sends_no_parameter(self):
        """Callers that never asked for reasoning must be byte-identical to before."""
        calls = []

        def fake_urlopen(req, timeout=30):
            calls.append(json.loads(req.data.decode("utf-8")))
            return _ok()

        with patch.object(oc.urllib.request, "urlopen", side_effect=fake_urlopen):
            oc._call_openrouter(
                "deepseek/deepseek-v4.1-flash", "sys", "user",
                max_tokens=400, temperature=0.3,
            )

        assert len(calls) == 1
        assert "reasoning" not in calls[0]
