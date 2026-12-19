"""
AI-generation failures must reach error_logs (2026-12-19 outage post-mortem).

On 2026-12-19 seven of eleven production chat requests returned the
"I'm having trouble connecting to my AI backend" fallback. The cause only
reached stdout logging, never the Mongo error_logs collection the TrustOffice
error loop polls — a flagship-feature outage was invisible to monitoring.

Contract pinned here (all against the real generate_response, with
ai_draft and report_error replaced by stand-ins — no Mongo, no network):
  1. A raised AI failure persists one error_logs record via the EXISTING
     mechanism (error_alerting.report_error) with error_type
     'ai_generation_failure', the exception type, a scrubbed+truncated
     message, the provider/model, a failure category and a fingerprint.
  2. The silent failure mode (empty / garbled reply, no exception) is
     persisted too, under a distinct failure_mode.
  3. Repeats group: identical failures carry the SAME fingerprint.
  4. Error reporting is total: if report_error itself raises, the user still
     gets the unchanged fallback message and nothing propagates.
  5. A success path never reports.
"""
import os
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "scratch")

import chat_service  # noqa: E402

FALLBACK_MESSAGE = (
    "I'm having trouble connecting to my AI backend. Please try again in a moment."
)
FAKE_SECRET = "sk-" + "A1b2C3d4E5f6G7h8I9j0K1l2"


class _Recorder:
    def __init__(self, raise_on_call: bool = False):
        self.calls = []
        self.raise_on_call = raise_on_call

    async def __call__(self, **kwargs):
        if self.raise_on_call:
            raise RuntimeError("mongo down during report")
        self.calls.append(kwargs)
        return {"alerted": False, "duplicate": False, "fingerprint": "fp"}


@pytest.fixture
def ai_env(monkeypatch):
    """Replace the AI call and the error-report sink; never touch Mongo."""
    import ai_client
    import error_alerting

    ai_recorder = {"value": None, "exc": None}

    async def fake_ai_draft(**kwargs):
        if ai_recorder["exc"] is not None:
            raise ai_recorder["exc"]
        return ai_recorder["value"]

    monkeypatch.setattr(ai_client, "ai_draft", fake_ai_draft, raising=True)
    report_recorder = _Recorder()
    monkeypatch.setattr(
        error_alerting, "report_error", report_recorder, raising=True
    )
    return ai_recorder, report_recorder


async def _run(intent: str = "general_chat"):
    return await chat_service.generate_response(
        intent=intent,
        entities={},
        user_message="What is a trustee?",
        trust_context={"trust_id": "trust_test"},
        conversation_history=[],
        ai_client_module=None,
    )


def _metadata(call):
    return call["extra_context"]


# --- 1. raised failure is persisted through report_error ---------------------

async def test_raised_ai_failure_is_persisted_to_error_logs(ai_env):
    ai_recorder, report = ai_env
    ai_recorder["exc"] = RuntimeError(
        "All AI providers failed. Errors: OpenRouter error 429: rate limited; "
        f"Authorization: Bearer abc.def.ghi; key={FAKE_SECRET}"
    )

    result = await _run()

    # user-facing behaviour unchanged
    assert result["message"] == FALLBACK_MESSAGE
    assert result["action_card"] is None

    assert len(report.calls) == 1, "exactly one report per failed generation"
    call = report.calls[0]
    assert call["source"] == "server"
    assert call["error_type"] == chat_service.AI_GENERATION_FAILURE_TYPE
    assert call["error_type"] == "ai_generation_failure"
    assert call["request_path"] == chat_service.AI_GENERATION_FAILURE_PATH

    stored = call["error_message"]
    # exception type + message present, for diagnosis next time
    assert stored.startswith("RuntimeError:")
    assert "All AI providers failed" in stored
    assert len(stored) <= chat_service._MAX_STORED_MESSAGE_CHARS + 1

    # the record is diagnosable without leaking anything
    meta = _metadata(call)
    assert meta["capture"] == "ai_generation"
    assert meta["failure_mode"] == "exception"
    assert meta["exception_type"] == "RuntimeError"
    assert meta["failure_category"] == "rate_limit"
    assert meta["intent"] == "general_chat"
    assert meta["provider"]
    assert meta["primary_model"]
    assert meta["fallback_model"]
    assert meta["traceback_tail"]
    # a fingerprint is computed by report_error from error_type|path|tb-line;
    # with no traceback passed, this path yields one stable fingerprint.
    assert call.get("traceback_str") is None


async def test_timeout_is_classified_as_timeout(ai_env):
    ai_recorder, report = ai_env
    ai_recorder["exc"] = TimeoutError("Request timed out after 30s")
    await _run()
    assert _metadata(report.calls[0])["failure_category"] == "timeout"


async def test_auth_is_classified_as_auth_even_with_429_text(ai_env):
    ai_recorder, report = ai_env
    ai_recorder["exc"] = RuntimeError(
        "OpenRouter error 401: invalid api key (upstream said 429)"
    )
    await _run()
    assert _metadata(report.calls[0])["failure_category"] == "auth"


# --- secrets never reach the record ------------------------------------------

async def test_stored_message_never_contains_secrets_or_headers(ai_env):
    ai_recorder, report = ai_env
    ai_recorder["exc"] = RuntimeError(
        "OpenRouter error 401: {\"error\": \"invalid key\"}; "
        f"Authorization: Bearer tok-en-val.ue; api_key={FAKE_SECRET}; "
        f"token={FAKE_SECRET}"
    )
    await _run()

    call = report.calls[0]
    persisted = call["error_message"] + str(call["extra_context"])
    assert FAKE_SECRET not in persisted, "API key leaked into error_logs record"
    assert "tok-en-val.ue" not in persisted, "Bearer token leaked"
    assert "Bearer abc" not in persisted
    assert "REDACTED" in call["error_message"]


async def test_message_is_truncated(ai_env):
    ai_recorder, report = ai_env
    ai_recorder["exc"] = RuntimeError("x" * 20000)
    await _run()
    assert len(report.calls[0]["error_message"]) <= (
        chat_service._MAX_STORED_MESSAGE_CHARS + 1
    )


# --- 2. silent failure mode (no exception) is persisted too ------------------

@pytest.mark.parametrize("bad_reply", [None, "", "   ", "```", "[DONE]"])
async def test_empty_or_garbled_reply_is_persisted(ai_env, bad_reply):
    ai_recorder, report = ai_env
    ai_recorder["value"] = bad_reply

    result = await _run()

    assert result["message"] == FALLBACK_MESSAGE
    assert len(report.calls) == 1
    call = report.calls[0]
    assert call["error_type"] == "ai_generation_failure"
    assert _metadata(call)["failure_mode"] == "empty_or_garbled"
    assert _metadata(call)["exception_type"] is None


# --- 3. repeats group on one fingerprint -------------------------------------

async def test_identical_failures_share_one_fingerprint(ai_env):
    """Fingerprint = error_type|path|first traceback line (report_error).
    We pass a fixed path and no traceback, so the exception's varying
    message must NOT fragment the fingerprint."""
    import error_alerting

    ai_recorder, report = ai_env
    for n in (1, 2, 3):
        ai_recorder["exc"] = RuntimeError(f"rate limited, attempt {n}")
        await _run()

    assert len(report.calls) == 3, "every occurrence is stored (forensics)"
    fps = {
        error_alerting._fingerprint(
            c["error_type"], c["request_path"], c.get("traceback_str") or ""
        )
        for c in report.calls
    }
    assert len(fps) == 1, f"repeats did not group: {len(fps)} fingerprints"


# --- 4. reporting is total: it can never break the chat path -----------------

async def test_report_failure_never_breaks_fallback_or_raises(ai_env, monkeypatch):
    import error_alerting

    ai_recorder, _ = ai_env
    ai_recorder["exc"] = RuntimeError("provider down")
    monkeypatch.setattr(
        error_alerting, "report_error", _Recorder(raise_on_call=True), raising=True
    )

    result = await _run()  # must not raise

    assert result["message"] == FALLBACK_MESSAGE
    assert result["action_card"] is None


async def test_report_import_failure_never_breaks_fallback(ai_env, monkeypatch):
    """Even if the reporting module itself can't be imported, chat degrades
    to the fallback rather than 500ing."""
    import builtins

    ai_recorder, _ = ai_env
    ai_recorder["exc"] = RuntimeError("provider down")
    real_import = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "error_alerting":
            raise ImportError("reporting module unavailable")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)
    result = await _run()
    assert result["message"] == FALLBACK_MESSAGE


# --- 5. success paths never report -------------------------------------------

async def test_successful_generation_never_reports(ai_env):
    ai_recorder, report = ai_env
    ai_recorder["value"] = '{"message": "A trustee holds legal title.", "action_card": null}'
    result = await _run()
    assert result["message"] == "A trustee holds legal title."
    assert report.calls == []


async def test_plain_text_generation_never_reports(ai_env):
    ai_recorder, report = ai_env
    ai_recorder["value"] = "A trustee holds legal title for the beneficiaries."
    result = await _run()
    assert result["message"].startswith("A trustee holds")
    assert report.calls == []
