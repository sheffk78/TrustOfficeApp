"""Duplicate WingPoint connection guard and provisioning retry contract."""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_duplicate_guard_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-duplicate-guard")

from routers import auth as auth_module
from routers import external as external_module

pytestmark = pytest.mark.asyncio(loop_scope="module")
DUPLICATE_MESSAGE = "This trust is already connected to your TrustOffice account."


class TrustCollection:
    def __init__(self, existing, insert_error=None):
        self.existing = existing
        self.insert_error = insert_error
        self.insert_one = AsyncMock(side_effect=insert_error)
        self.update_one = AsyncMock()
        self.find_one = AsyncMock(side_effect=self._find_one)

    async def _find_one(self, query, projection=None):
        if self.existing and query.get("wingpoint_ref") == "WP-STABLE-123":
            return dict(self.existing)
        return None


def _link_request():
    return external_module.LinkTrustRequest(
        trustoffice_user_id="user_existing",
        wingpoint_ref="WP-STABLE-123",
        trust_name="Stable Trust",
        jurisdiction="TX",
    )


async def test_link_trust_rejects_duplicate_at_write_boundary(monkeypatch):
    """A second transfer neither imports another trust nor mutates the original."""
    trusts = TrustCollection({"trust_id": "trust_original", "user_id": "user_existing"})
    monkeypatch.setattr(
        external_module,
        "db",
        SimpleNamespace(
            users=SimpleNamespace(find_one=AsyncMock(return_value={"user_id": "user_existing"})),
            trusts=trusts,
        ),
    )

    with pytest.raises(HTTPException) as exc:
        await external_module.link_trust(
            _link_request(), partner={"partner_id": "wingpoint"}
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == DUPLICATE_MESSAGE
    trusts.insert_one.assert_not_awaited()
    trusts.update_one.assert_not_awaited()


async def test_provision_with_new_key_cannot_bypass_duplicate_guard(monkeypatch):
    """A ledger miss under another key still stops at the exact source ID."""
    trusts = TrustCollection({"trust_id": "trust_original", "user_id": "user_existing"})
    monkeypatch.setattr(external_module, "db", SimpleNamespace(trusts=trusts))
    request = external_module.WingPointProvisionRequest(
        email="member@example.com",
        wingpoint_ref="WP-STABLE-123",
        trust_name="Stable Trust",
        jurisdiction="TX",
    )
    trust_doc = external_module._build_trust_doc(
        request, "user_existing", "family", "", "trust_second",
        datetime.now(timezone.utc),
    )

    with pytest.raises(HTTPException) as exc:
        await external_module._create_trust(
            request, trust_doc, "trust_second", "user_existing",
            datetime.now(timezone.utc),
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == DUPLICATE_MESSAGE
    trusts.insert_one.assert_not_awaited()
    trusts.update_one.assert_not_awaited()


async def test_same_account_insert_race_resolves_to_duplicate_rejection(monkeypatch):
    """The unique source-ID index closes a concurrent second transfer."""
    trusts = TrustCollection(
        {"trust_id": "trust_original", "user_id": "user_existing"},
        insert_error=Exception("E11000 duplicate key wingpoint_ref_1"),
    )
    trusts.find_one = AsyncMock(side_effect=[
        None,
        {"trust_id": "trust_original", "user_id": "user_existing"},
    ])
    monkeypatch.setattr(external_module, "db", SimpleNamespace(trusts=trusts))
    request = _link_request()
    trust_doc = external_module._build_link_trust_doc(
        request, "user_existing", "family", "", "trust_second",
        datetime.now(timezone.utc),
    )

    with pytest.raises(HTTPException) as exc:
        await external_module._resolve_or_create_trust(
            request, trust_doc, "trust_second", "user_existing",
            datetime.now(timezone.utc), "LinkTrust",
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == DUPLICATE_MESSAGE
    trusts.insert_one.assert_awaited_once()
    trusts.update_one.assert_not_awaited()


async def test_cross_account_duplicate_cannot_reassign_trust(monkeypatch):
    trusts = TrustCollection({"trust_id": "trust_original", "user_id": "user_original"})
    monkeypatch.setattr(external_module, "db", SimpleNamespace(trusts=trusts))
    request = _link_request()
    trust_doc = external_module._build_link_trust_doc(
        request, "user_different", "family", "", "trust_second",
        datetime.now(timezone.utc),
    )
    with pytest.raises(HTTPException) as exc:
        await external_module._resolve_or_create_trust(
            request, trust_doc, "trust_second", "user_different",
            datetime.now(timezone.utc), "LinkTrust",
        )
    assert exc.value.status_code == 409
    assert "Contact support@trustoffice.app" in exc.value.detail
    trusts.insert_one.assert_not_awaited()
    trusts.update_one.assert_not_awaited()


async def test_connect_confirmation_rejects_duplicate_before_token_or_user_write(monkeypatch):
    trusts = TrustCollection({"trust_id": "trust_original", "user_id": "user_existing"})
    users = SimpleNamespace(update_one=AsyncMock())
    monkeypatch.setattr(auth_module, "db", SimpleNamespace(trusts=trusts, users=users))
    audit = AsyncMock()
    monkeypatch.setattr(auth_module, "log_audit_event", audit)

    with pytest.raises(HTTPException) as exc:
        await auth_module.connect_wingpoint_confirm(
            auth_module.WingPointConnectConfirm(wp_ref="WP-STABLE-123"),
            user={"user_id": "user_existing", "email": "member@example.com"},
        )

    assert exc.value.status_code == 409
    assert exc.value.detail == DUPLICATE_MESSAGE
    users.update_one.assert_not_awaited()
    audit.assert_not_awaited()


async def test_completed_ledger_retry_returns_existing_provision(monkeypatch):
    """The same request/key remains a successful replay, not a duplicate error."""
    request = external_module.WingPointProvisionRequest(
        email="member@example.com",
        wingpoint_ref="WP-STABLE-123",
        trust_name="Stable Trust",
        jurisdiction="TX",
    )
    existing = {
        "provision_id": "prov_original",
        "idem_key": "retry-key-123",
        "wingpoint_ref": "WP-STABLE-123",
        "status": "complete",
        "user_id": "user_existing",
        "trust_id": "trust_original",
        "email": "member@example.com",
        "trust_name": "Stable Trust",
        "request_payload": request.model_dump(),
    }
    provisions = SimpleNamespace(find_one=AsyncMock(return_value=existing))
    monkeypatch.setattr(external_module, "db", SimpleNamespace(external_provisions=provisions))
    monkeypatch.setattr(external_module, "check_rate_limit", AsyncMock())
    resolve_user = AsyncMock()
    create_trust = AsyncMock()
    replay = AsyncMock(return_value={
        "status": "already_exists",
        "trust_id": "trust_original",
    })
    monkeypatch.setattr(external_module, "_resolve_user_id", resolve_user)
    monkeypatch.setattr(external_module, "_create_trust", create_trust)
    monkeypatch.setattr(external_module, "_handle_idempotent_replay", replay)

    result = await external_module.provision_trustoffice(
        request,
        idempotency_key="retry-key-123",
        partner={"partner_id": "wingpoint"},
    )

    assert result["status"] == "already_exists"
    assert result["trust_id"] == "trust_original"
    replay.assert_awaited_once_with(existing)
    resolve_user.assert_not_awaited()
    create_trust.assert_not_awaited()
