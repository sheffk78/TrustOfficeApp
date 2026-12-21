"""Auth attribution contract for the frontend error-report transport.

Local-only: the endpoint is invoked with a mocked Request and mocked reporter;
no network, production error log, or real credential is used.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import jwt
import pytest

from routers.error_reports import FrontendErrorReport, report_frontend_error


@pytest.mark.asyncio
async def test_bearer_token_attaches_user_identity(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "local-unit-test-secret-at-least-32-bytes")
    token = jwt.encode(
        {"user_id": "user_fixture", "email": "fixture@example.test"},
        "local-unit-test-secret-at-least-32-bytes",
        algorithm="HS256",
    )
    request = SimpleNamespace(
        client=SimpleNamespace(host="test"),
        headers={"Authorization": f"Bearer {token}"},
        cookies={},
        path_params={},
        query_params={},
    )
    reporter = AsyncMock()
    payload = FrontendErrorReport(
        error_type="cancel_subscription",
        message="Network error",
        location="CancelFlow",
        failing_operation="cancel_subscription",
    )
    with patch("routers.error_reports.report_error", reporter):
        result = await report_frontend_error(payload, request)

    assert result["status"] == "reported"
    assert reporter.call_args.kwargs["user_id"] == "user_fixture"
    assert reporter.call_args.kwargs["email"] == "fixture@example.test"
    assert reporter.call_args.kwargs["request_path"] == "cancel_subscription"
