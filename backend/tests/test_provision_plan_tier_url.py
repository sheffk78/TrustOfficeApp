"""Regression tests for WingPoint set-password / resend URL plan derivation.

Bug (2026-12-01 live-prod): the frontend WingPointWelcomePage called
/auth/verify-reset-token without the /api prefix, and the backend built
set-password/resend activation URLs from source_package while ignoring the
explicit plan_tier sent by WingPoint.

This file pins:
  1. _resolve_provision_plan returns plan_tier when present.
  2. _resend_activation derives plan from request_payload.plan_tier when present.
"""
import asyncio
import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_provision_plan_tier_url_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-plan-tier-url")

from routers import external as external_module

pytestmark = pytest.mark.asyncio(loop_scope="module")


def test_resolve_provision_plan_returns_plan_tier():
    """Explicit plan_tier wins over source_package mapping."""
    result = external_module._resolve_provision_plan("single_trust", "user_001", "wingpoint")
    assert asyncio.run(result) == "wingpoint"


def test_resolve_provision_plan_falls_back_to_source_package():
    """Without plan_tier, source_package mapping is preserved (builder_bundle maps to estate)."""

    class FakeColl:
        async def count_documents(self, _filter):
            return 0

    class FakeDB:
        trusts = FakeColl()

    real_db = external_module.db
    try:
        external_module.db = FakeDB()
        assert asyncio.run(external_module._resolve_provision_plan("single_trust", "user_001")) == "trustee"
        assert asyncio.run(external_module._resolve_provision_plan("estate_bundle", "user_001")) == "estate"
        assert asyncio.run(external_module._resolve_provision_plan("builder_bundle", "user_001")) == "estate"
    finally:
        external_module.db = real_db


async def _run_resend(provision, monkeypatch):
    """Helper that runs _resend_activation with a fresh event loop context.

    We avoid asyncio.run inside async tests because the module-scoped asyncio
    mark already provides an event loop; running a coroutine directly works.
    """
    sent = {}

    async def fake_send_email(to_email, first_name, set_password_url, **_kwargs):
        sent["url"] = set_password_url
        return {"status": "pending"}

    async def fake_update_one(*_args, **_kwargs):
        pass

    monkeypatch.setattr(external_module, "_send_wingpoint_set_password_email", fake_send_email)
    monkeypatch.setattr(external_module.db.password_resets, "update_one", fake_update_one)
    monkeypatch.setattr(external_module.db.external_provisions, "update_one", fake_update_one)

    result = await external_module._resend_activation(provision, {"partner_id": "wingpoint"})
    return result, sent["url"]


async def test_resend_activation_prefers_plan_tier_from_payload(monkeypatch):
    """_resend_activation builds URL with plan=wingpoint even if source_package=estate_bundle."""
    provision = {
        "user_id": "user_resend_001",
        "email": "resend@example.com",
        "wingpoint_ref": "WP-RESEND-001",
        "coupon_code": "WINGPOINT20",
        "request_payload": {
            "source_package": "estate_bundle",
            "plan_tier": "wingpoint",
        },
    }
    result, url = await _run_resend(provision, monkeypatch)
    assert result["email_status"] == "pending"
    assert "plan=wingpoint" in url, f"Expected plan=wingpoint in {url}"
    assert "coupon=WINGPOINT20" in url


async def test_resend_activation_falls_back_to_source_package(monkeypatch):
    """_resend_activation still falls back to package mapping when no plan_tier."""
    provision = {
        "user_id": "user_resend_002",
        "email": "resend2@example.com",
        "wingpoint_ref": "WP-RESEND-002",
        "coupon_code": None,
        "request_payload": {
            "source_package": "estate_bundle",
        },
    }
    result, url = await _run_resend(provision, monkeypatch)
    assert result["email_status"] == "pending"
    assert "plan=estate" in url, f"Expected plan=estate in {url}"


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
