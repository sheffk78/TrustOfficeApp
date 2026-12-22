"""Declaration analysis failure semantics. All providers and storage are mocked."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import mongomock_motor
import motor.motor_asyncio
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_declaration_analysis_test")
# Standalone runs (and fresh worktrees, which have no gitignored backend/.env)
# import trust_doc_analyzer -> routers -> dependencies, which hard-fails at
# import without JWT_SECRET. Self-seed like the sibling suites do.
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-for-declaration-analysis-tests")

# This suite mocks all storage, but importing trust_doc_analyzer pulls in
# routers -> database, which builds a REAL motor client at import time. Pytest
# collects every module before running any test, so that client is created
# before sibling suites install their mongomock shim, and their `db` handle then
# binds to a dead loop -- "Event loop is closed" at every later fixture setup
# (measured: 66 errors in test_leads_service alone). Install the in-memory shim
# before the import so this suite never mints a real client.
motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

import openrouter_client
import trust_doc_analyzer


class _MockHTTPResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


def _http_response(payload):
    return _MockHTTPResponse(payload)


def test_truncated_provider_completion_is_not_accepted(monkeypatch):
    monkeypatch.setattr(openrouter_client, "OPENROUTER_API_KEY", "local-test-key")
    monkeypatch.setattr(openrouter_client.urllib.request, "urlopen", lambda *a, **k: _http_response({
        "choices": [{"message": {"content": '{"trust_type":'}, "finish_reason": "length"}],
    }))
    with pytest.raises(openrouter_client.OpenRouterOutputTruncatedError, match="truncated"):
        openrouter_client._call_openrouter("fixture-model", "fixture", "fixture")


@pytest.mark.asyncio
async def test_truncated_primary_retries_existing_fallback_model(monkeypatch):
    attempts = []

    # Mirrors the real `_call_openrouter` signature (openrouter_client.py), which
    # gained `reasoning_effort` and then `usage_out` (d7b8c6e, 2026-12-19 token
    # metering) after this stub was written; a positional-only stub raised
    # TypeError on `usage_out=`. Production still passes usage_out=None here, so
    # this test asserts the retry wiring, not the metering sink.
    def complete(model, system_prompt, user_content, max_tokens=1000, temperature=0.3,
                 reasoning_effort=None, usage_out=None):
        attempts.append(model)
        if model == "primary-fixture":
            raise openrouter_client.OpenRouterOutputTruncatedError("truncated")
        return '{"status": "complete"}'

    monkeypatch.setattr(openrouter_client, "OPENROUTER_DEFAULT_MODEL", "primary-fixture")
    monkeypatch.setattr(openrouter_client, "OPENROUTER_FALLBACK_MODEL", "fallback-fixture")
    monkeypatch.setattr(openrouter_client, "_call_openrouter", complete)
    result = await openrouter_client.call_openrouter_sonnet(
        "fixture", "fixture", max_tokens=4000, fallback_on_truncation=True
    )
    assert result == '{"status": "complete"}'
    assert attempts == ["primary-fixture", "fallback-fixture"]


@pytest.mark.asyncio
async def test_other_sonnet_callers_do_not_retry_truncation_by_default(monkeypatch):
    attempts = []

    def truncated(model, *args, **kwargs):
        attempts.append(model)
        raise openrouter_client.OpenRouterOutputTruncatedError("truncated")

    monkeypatch.setattr(openrouter_client, "OPENROUTER_DEFAULT_MODEL", "primary-fixture")
    monkeypatch.setattr(openrouter_client, "OPENROUTER_FALLBACK_MODEL", "fallback-fixture")
    monkeypatch.setattr(openrouter_client, "_call_openrouter", truncated)
    with pytest.raises(openrouter_client.OpenRouterOutputTruncatedError):
        await openrouter_client.call_openrouter_sonnet("fixture", "fixture")
    assert attempts == ["primary-fixture"]


@pytest.mark.asyncio
async def test_document_analyzer_explicitly_opts_into_truncation_fallback(analysis_db, monkeypatch):
    captured = {}

    async def fake_ai_sonnet(*args, **kwargs):
        captured.update(kwargs)
        return '{"trust_type": "revocable"}'

    monkeypatch.setattr(trust_doc_analyzer, "extract_text", lambda *a: "local fixture text")
    monkeypatch.setattr(trust_doc_analyzer, "ai_sonnet", fake_ai_sonnet)
    monkeypatch.setattr(trust_doc_analyzer, "_populate_trust_fields", _noop)
    monkeypatch.setattr(trust_doc_analyzer, "_populate_entity_fields", _noop)
    monkeypatch.setattr(trust_doc_analyzer, "apply_or_suggest_ein", _noop)
    result = await trust_doc_analyzer.analyze_trust_document(
        "trust_fixture", "user_fixture", "doc_fixture", b"fixture"
    )
    assert result["status"] == "complete"
    assert captured["document_id"] == "doc_fixture"
    assert captured["fallback_on_truncation"] is True


@pytest.mark.asyncio
async def test_truncated_primary_and_fallback_remain_a_typed_failure(monkeypatch):
    monkeypatch.setattr(openrouter_client, "_call_openrouter", lambda *a, **k: (_ for _ in ()).throw(
        openrouter_client.OpenRouterOutputTruncatedError("truncated")
    ))
    with pytest.raises(openrouter_client.OpenRouterOutputTruncatedError):
        await openrouter_client.call_openrouter_sonnet("fixture", "fixture")


def test_complete_provider_completion_is_returned(monkeypatch):
    monkeypatch.setattr(openrouter_client, "OPENROUTER_API_KEY", "local-test-key")
    monkeypatch.setattr(openrouter_client.urllib.request, "urlopen", lambda *a, **k: _http_response({
        "choices": [{"message": {"content": '{"trust_type": "revocable"}'}, "finish_reason": "stop"}],
    }))
    assert json.loads(openrouter_client._call_openrouter("fixture-model", "fixture", "fixture"))["trust_type"] == "revocable"


@pytest.fixture
def analysis_db(monkeypatch):
    db = mongomock_motor.AsyncMongoMockClient()["local_declaration_analysis"]
    monkeypatch.setattr(trust_doc_analyzer, "db", db)
    monkeypatch.setattr(trust_doc_analyzer, "_update_onboarding_step", _noop)
    monkeypatch.setattr(trust_doc_analyzer, "ocr_pdf", lambda *a: None)
    return db


async def _noop(*args, **kwargs):
    return None


@pytest.mark.asyncio
async def test_analyzer_reports_truncation_without_document_or_provider_details(analysis_db, monkeypatch):
    monkeypatch.setattr(trust_doc_analyzer, "extract_text", lambda *a: "local fixture text")
    monkeypatch.setattr(trust_doc_analyzer, "ai_sonnet", _truncated)
    result = await trust_doc_analyzer.analyze_trust_document(
        "trust_fixture", "user_fixture", "doc_fixture", b"fixture"
    )
    assert result["status"] == "failed"
    assert result["failure_code"] == "output_truncated"
    assert "fixture text" not in result["error"]
    record = await analysis_db.trust_document_analysis.find_one({})
    assert record["failure_code"] == "output_truncated"
    assert "cut off" in record["error_message"].lower()


async def _truncated(*args, **kwargs):
    raise openrouter_client.OpenRouterClientError("The AI response was truncated before it completed.")


@pytest.mark.asyncio
async def test_analyzer_classifies_unreadable_document(analysis_db, monkeypatch):
    monkeypatch.setattr(trust_doc_analyzer, "extract_text", lambda *a: None)
    result = await trust_doc_analyzer.analyze_trust_document(
        "trust_fixture", "user_fixture", "doc_fixture", b"fixture"
    )
    assert result["failure_code"] == "text_unreadable"
    record = await analysis_db.trust_document_analysis.find_one({})
    assert record["status"] == "failed"
    assert record["failure_code"] == "text_unreadable"


@pytest.mark.asyncio
async def test_analyzer_does_not_leak_raw_parse_error_to_member(analysis_db, monkeypatch):
    monkeypatch.setattr(trust_doc_analyzer, "extract_text", lambda *a: "local fixture text")
    monkeypatch.setattr(trust_doc_analyzer, "ai_sonnet", _invalid_json)
    result = await trust_doc_analyzer.analyze_trust_document(
        "trust_fixture", "user_fixture", "doc_fixture", b"fixture"
    )
    assert result["failure_code"] == "response_invalid"
    assert "line" not in result["error"].lower()
    assert (await analysis_db.trust_document_analysis.find_one({}))["failure_code"] == "response_invalid"


async def _invalid_json(*args, **kwargs):
    return '{"unterminated":'


@pytest.mark.asyncio
async def test_status_classifies_legacy_unterminated_json_without_echo(monkeypatch):
    from routers import trust_doc_analysis

    db = mongomock_motor.AsyncMongoMockClient()["local_declaration_status"]
    monkeypatch.setattr(trust_doc_analysis, "db", db)
    await db.trusts.insert_one({"trust_id": "trust_fixture", "user_id": "user_fixture"})
    await db.trust_document_analysis.insert_many([
        {"trust_id": "trust_fixture", "user_id": "user_fixture", "status": "failed",
         "vault_document_id": "doc_fixture", "created_at": "2026-12-03T02:26:21+00:00",
         "error_message": "AI returned invalid JSON: Unterminated string starting at: line 63 column 16 (char 4854)"},
        {"trust_id": "trust_fixture", "user_id": "another_tenant", "status": "failed",
         "vault_document_id": "doc_other", "created_at": "2026-12-04T00:00:00+00:00",
         "error_message": "unrelated private failure marker"},
    ])
    result = await trust_doc_analysis.get_analysis_status(
        "trust_fixture", doc_id="doc_fixture", user={"user_id": "user_fixture"}
    )
    assert result["failure_code"] == "output_truncated"
    assert "cut off" in result["error_message"]
    assert "unterminated" not in result["error_message"].lower()
    assert "line 63" not in result["error_message"]
    assert "private failure marker" not in str(result)


def test_unknown_legacy_provider_error_is_not_exposed():
    from routers.trust_doc_analysis import safe_analysis_failure
    result = safe_analysis_failure("provider response: sensitive response body", None)
    assert result["failure_code"] == "analysis_failed"
    assert "sensitive response body" not in str(result)
