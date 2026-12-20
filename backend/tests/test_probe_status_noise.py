"""Tests for the 2026-12-20 probe-status noise contract.

Background: wp-connect-watchdog.py probes /api/subscription/guest/set-password
every 30 minutes and correctly receives a 400. That 400 is the probe PASSING,
but the capture middleware filed each one as http_4xx_rejection — 827 docs
over months, ~95% of the 4xx bucket, indistinguishable from a real member
locked out of setting a password.

Contract under test: a probe sends ``X-Kit-Probe: expect-<status>`` plus a
valid external API key. The status is treated as noise ONLY when the actual
response status matches the declared one.

What these tests are designed to catch:
1. The happy path works at all (the watchdog stops polluting the queue).
2. A probe that gets a DIFFERENT status than declared still files as real —
   the whole point; a suppressed regression is worse than noise.
3. No valid key → no suppression (third parties can't mint silence).
4. Malformed headers → no suppression, no crash.
5. A normal member request with no probe header is unaffected.
"""
import os
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_database")
os.environ.setdefault("JWT_SECRET", "test-secret-for-tests")

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

import http_4xx_capture
from http_4xx_capture import install_4xx_capture, _probe_expected_status

PROBE_KEY = "test-external-api-key-for-probe-contract"
BAD_KEY = "not-the-real-key"

app = FastAPI()
install_4xx_capture(app)


@app.post("/api/subscription/guest/set-password")
async def set_password():
    # The real endpoint's healthy answer for a bogus session_id.
    raise HTTPException(
        status_code=400,
        detail="We couldn't verify your checkout session. Please use the link "
               "from your receipt email or contact support.",
    )


@app.post("/api/probe-would-500")
async def would_fail():
    # Stands in for "the endpoint broke underneath a probe": expects 400,
    # gets something else entirely.
    raise HTTPException(status_code=404, detail="Route vanished")


@app.get("/api/health")
async def health():
    raise HTTPException(status_code=400, detail="unexpected health rejection")


client = TestClient(app, raise_server_exceptions=False)


@pytest.fixture(autouse=True)
def _env_and_capture(monkeypatch):
    """Real key in env; report_error intercepted so nothing hits the pipeline."""
    monkeypatch.setenv("EXTERNAL_API_KEY", PROBE_KEY)
    monkeypatch.delenv("TRUSTOFFICE_EXTERNAL_API_KEY", raising=False)

    calls = []

    async def fake_report_error(**kwargs):
        calls.append(kwargs)
        http_4xx_capture._latest_report_call = kwargs
        return {"alerted": False, "duplicate": False, "fingerprint": "x"}

    monkeypatch.setattr(http_4xx_capture, "report_error", fake_report_error)
    yield calls


def _last_noise_class():
    call = getattr(http_4xx_capture, "_latest_report_call", None)
    assert call is not None, "expected a captured error doc"
    return (call.get("extra_context") or {}).get("noise_class")


def test_matching_expected_status_is_probe_noise():
    """The watchdog's green 400 stops being filed as a member error."""
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_test_probe"},
        headers={
            "X-Kit-Probe": "expect-400",
            "Authorization": f"Bearer {PROBE_KEY}",
        },
    )
    assert r.status_code == 400
    assert _last_noise_class() == "probe"


def test_different_status_than_declared_still_files_as_real():
    """THE critical case: declaring 400 must not silence a 404."""
    r = client.post(
        "/api/probe-would-500",
        headers={
            "X-Kit-Probe": "expect-400",
            "Authorization": f"Bearer {PROBE_KEY}",
        },
    )
    assert r.status_code == 404
    assert _last_noise_class() is None


def test_declaring_a_different_status_does_not_silence_this_one():
    """Declaring expect-500 while the endpoint answers 400 must still file.

    Guards the inverse error: a probe whose expectation drifted (endpoint now
    fails differently) has to surface, not hide.
    """
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_test_probe"},
        headers={
            "X-Kit-Probe": "expect-500",
            "Authorization": f"Bearer {PROBE_KEY}",
        },
    )
    assert r.status_code == 400
    assert _last_noise_class() is None


def test_wrong_key_cannot_mint_silence():
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_test_probe"},
        headers={
            "X-Kit-Probe": "expect-400",
            "Authorization": f"Bearer {BAD_KEY}",
        },
    )
    assert r.status_code == 400
    assert _last_noise_class() is None


def test_no_authorization_header_cannot_mint_silence():
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_test_probe"},
        headers={"X-Kit-Probe": "expect-400"},
    )
    assert r.status_code == 400
    assert _last_noise_class() is None


@pytest.mark.parametrize(
    "header_value",
    [
        "expected-422",       # legacy tag, handled by the other branch
        "expect-",            # no status
        "expect-abc",         # not an int
        "expect-400; DROP",   # junk suffix
        "garbage",
        "",
    ],
)
def test_malformed_probe_header_never_suppresses(header_value):
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_test_probe"},
        headers={
            "X-Kit-Probe": header_value,
            "Authorization": f"Bearer {PROBE_KEY}",
        },
    )
    assert r.status_code == 400
    assert _last_noise_class() is None


def test_member_without_probe_header_is_unaffected():
    """A real member failing to set a password must still be filed."""
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_live_member_session"},
        headers={"Authorization": f"Bearer {PROBE_KEY}"},  # key alone, no tag
    )
    assert r.status_code == 400
    assert _last_noise_class() is None


def test_helper_reads_declared_status():
    """_probe_expected_status returns the declared set only with a valid key."""
    from starlette.requests import Request as StarletteRequest

    def make(headers):
        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        return StarletteRequest({"type": "http", "headers": raw, "method": "POST",
                                 "path": "/x", "query_string": b""})

    assert _probe_expected_status(make({
        "X-Kit-Probe": "expect-400", "Authorization": f"Bearer {PROBE_KEY}",
    })) == {400}
    assert _probe_expected_status(make({
        "X-Kit-Probe": "expect-400,429", "Authorization": f"Bearer {PROBE_KEY}",
    })) == {400, 429}
    assert _probe_expected_status(make({
        "X-Kit-Probe": "expect-400", "Authorization": f"Bearer {BAD_KEY}",
    })) is None
    assert _probe_expected_status(make({"X-Kit-Probe": "expect-400"})) is None
    assert _probe_expected_status(make({"X-Kit-Probe": "expected-422"})) is None
    # 5xx / 2xx declarations have nothing to suppress here.
    assert _probe_expected_status(make({
        "X-Kit-Probe": "expect-500", "Authorization": f"Bearer {PROBE_KEY}",
    })) is None


def test_multi_status_declaration_silences_either():
    """The set-password probe accepts 400 (fake session) and 429 (limiter)."""
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_test_probe"},
        headers={
            "X-Kit-Probe": "expect-400,429",
            "Authorization": f"Bearer {PROBE_KEY}",
        },
    )
    assert r.status_code == 400
    assert _last_noise_class() == "probe"


def test_no_env_key_configured_never_suppresses(monkeypatch):
    """If the key isn't configured, the mechanism is inert (fail open to filing)."""
    monkeypatch.delenv("EXTERNAL_API_KEY", raising=False)
    monkeypatch.delenv("TRUSTOFFICE_EXTERNAL_API_KEY", raising=False)
    r = client.post(
        "/api/subscription/guest/set-password",
        json={"session_id": "cs_test_probe"},
        headers={
            "X-Kit-Probe": "expect-400",
            "Authorization": f"Bearer {PROBE_KEY}",
        },
    )
    assert r.status_code == 400
    assert _last_noise_class() is None
