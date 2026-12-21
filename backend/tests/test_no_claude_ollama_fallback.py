"""
Regression contract: TrustOffice has NO Anthropic/Claude LLM dependency.

Founder decision (2026-12-19): OpenRouter is the only primary provider; the
emergency fallback is Ollama (one of our own Ollama accounts). The Claude
client was deleted. These tests pin that contract so a re-introduction (or an
accidental drift back to a vendor key) fails loudly instead of silently.

All HTTP is stubbed — no network, no API keys, hermetic.
"""
import asyncio
import importlib
import os
import sys
import urllib.error
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_no_claude_contract_test")

import ai_client  # noqa: E402
import ollama_client  # noqa: E402


def test_claude_client_module_is_gone_and_not_imported():
    """claude_client.py must not exist, and ai_client must not import it."""
    backend = Path(__file__).resolve().parent.parent
    assert not (backend / "claude_client.py").exists(), \
        "claude_client.py was re-introduced; the Claude client is removed for good"
    src = (backend / "ai_client.py").read_text()
    assert "claude_client" not in src
    assert "anthropic" not in src.lower()
    assert "CLAUDE_API_KEY" not in src
    assert "EMERGENT_LLM_KEY" not in src


def test_ai_client_uses_ollama_as_the_emergency_fallback():
    """The fallback wiring points at Ollama, and the legacy fallback is gone."""
    assert ai_client.OLLAMA_AVAILABLE is True
    assert not hasattr(ai_client, "CLAUDE_AVAILABLE")
    assert not hasattr(ai_client, "CLAUDE_API_KEY")
    assert not hasattr(ai_client, "_try_claude")
    assert callable(getattr(ai_client, "_try_ollama"))
    # AI_ENABLED: primary key OR importable Ollama — no vendor key involved.
    # ollama_client imports here, so AI_ENABLED must be True even without a key.
    assert ai_client.AI_ENABLED is True
    # Primary key is either unset (None/"") or a string — it must never be the
    # thing that enables AI when Ollama alone is available.
    assert ai_client.OPENROUTER_API_KEY is None or isinstance(ai_client.OPENROUTER_API_KEY, str)


def test_requirements_do_not_pin_anthropic():
    req = (Path(__file__).resolve().parent.parent / "requirements.txt").read_text()
    assert "anthropic" not in req.lower()


def test_try_ollama_reports_unreachable_in_errors_list(monkeypatch):
    """Unreachable Ollama must land in the errors list (contract), not escape."""
    async def boom(*a, **k):
        raise ollama_client.OllamaUnavailableError("Ollama server unreachable at http://stub")

    monkeypatch.setattr(ai_client, "OLLAMA_AVAILABLE", True)
    errors = []
    out = asyncio.run(ai_client._try_ollama(boom, "s", "u", 10, 0.1, errors))
    assert out is None
    assert any("Ollama unavailable" in e for e in errors)


def test_try_ollama_rejects_garbled_output(monkeypatch):
    """An empty reply from the fallback is a failure, not a success."""
    async def empty(*a, **k):
        return ""

    monkeypatch.setattr(ai_client, "OLLAMA_AVAILABLE", True)
    errors = []
    out = asyncio.run(ai_client._try_ollama(empty, "s", "u", 10, 0.1, errors))
    assert out is None
    assert any("garbled" in e for e in errors)


def test_try_ollama_when_module_missing(monkeypatch):
    """If ollama_client is not importable, the chain records it and fails closed."""
    monkeypatch.setattr(ai_client, "OLLAMA_AVAILABLE", False)
    errors = []
    out = asyncio.run(ai_client._try_ollama(None, "s", "u", 10, 0.1, errors))
    assert out is None
    assert any("not available" in e for e in errors)


def test_health_report_has_ollama_not_claude(monkeypatch):
    """Health/status reports the Ollama fallback (truthfully) and has no Claude entry."""
    async def fake_ping():
        return True

    monkeypatch.setattr(ai_client, "OLLAMA_AVAILABLE", True)
    monkeypatch.setattr(ai_client, "ping_ollama", fake_ping, raising=False)
    monkeypatch.setattr(ai_client, "OPENROUTER_AVAILABLE", False)
    monkeypatch.setattr(ai_client, "OPENROUTER_API_KEY", None)
    health = asyncio.run(ai_client.ai_health_check())
    assert "ollama" in health
    assert "claude" not in health
    assert health["ollama"]["available"] is True
    assert isinstance(health["ollama"]["configured"], bool)


def test_ollama_auth_header_only_when_key_configured(monkeypatch):
    """A local Ollama needs no auth; a hosted one gets a bearer token — never both forced."""
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.setattr(ollama_client, "OLLAMA_API_KEY", None)
    assert "Authorization" not in ollama_client._ollama_headers()

    monkeypatch.setenv("OLLAMA_API_KEY", "stub-not-a-real-secret")
    headers = ollama_client._ollama_headers()
    assert headers["Authorization"] == "Bearer stub-not-a-real-secret"
    assert headers["Content-Type"] == "application/json"


@pytest.mark.parametrize(
    "reason",
    [ConnectionRefusedError(), TimeoutError(), OSError("Name or service not known")],
    ids=["conn-refused", "timeout", "dns-failure"],
)
def test_unreachable_host_is_classified_as_unavailable(monkeypatch, reason):
    """Every 'cannot reach the host' shape must surface as OllamaUnavailableError.

    On a container host with the default localhost OLLAMA_HOST, or a wrong
    remote host, this is the path the emergency fallback takes. It must be
    reported as 'unreachable' rather than as an opaque API error.
    """
    def fake_urlopen(req, timeout=None):
        raise urllib.error.URLError(reason)

    monkeypatch.setattr(ollama_client.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ollama_client.OllamaUnavailableError):
        ollama_client._call_ollama_chat("stub-model", "s", "u", 5, 0.0)
