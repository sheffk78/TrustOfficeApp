"""
Unit tests for upload-receipt route and lightweight intent recent_vault_uploads.
In-process (mongomock) — no live server, no prod writes.
"""
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import motor.motor_asyncio
import mongomock_motor
import pytest

# Patch motor before any backend import touches database.py
motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

os.environ.setdefault("JWT_SECRET", "test-jwt-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import database  # noqa: E402
import dependencies  # noqa: E402

from routers.chat import (
    ChatMessage,
    ChatAction,
    UploadReceiptBody,
    post_upload_receipt,
)
from chat_service import build_trust_context


@pytest.fixture
def fresh_db(monkeypatch):
    import routers.chat as chat_mod
    import chat_service as cs_mod
    client = mongomock_motor.AsyncMongoMockClient()
    db = client["trustoffice"]
    monkeypatch.setattr(database, "db", db, raising=True)
    monkeypatch.setattr(dependencies, "db", db, raising=False)
    monkeypatch.setattr(chat_mod, "db", db, raising=False)
    monkeypatch.setattr(cs_mod, "db", db, raising=False)
    return db


@pytest.fixture
def user():
    return {"user_id": "user_123", "email": "test@example.com"}


class TestUploadReceiptRoute:
    @pytest.mark.asyncio
    async def test_happy_path(self, fresh_db, user):
        await fresh_db.chat_conversations.insert_one({
            "conversation_id": "conv_abc",
            "user_id": "user_123",
            "trust_id": "trust_t1",
            "title": "Test",
            "messages": [],
            "message_count": 0,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        body = UploadReceiptBody(
            doc_id="doc_1",
            title="My Doc",
            category="tax_return",
            confidence=0.85,
            needs_review=False,
            file_name="my.pdf",
        )
        resp = await post_upload_receipt("conv_abc", body, user)
        assert resp["message"]["role"] == "assistant"
        assert resp["message"]["content"] == "Document uploaded to vault: My Doc"
        assert resp["message"]["card_type"] == "upload_receipt"
        assert resp["message"]["action_card"]["type"] == "upload_receipt"
        assert resp["message"]["action_card"]["data"]["doc_id"] == "doc_1"

    @pytest.mark.asyncio
    async def test_unknown_conversation_404(self, fresh_db, user):
        body = UploadReceiptBody(
            doc_id="doc_1",
            title="X",
            category="other",
        )
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc:
            await post_upload_receipt("conv_missing", body, user)
        assert exc.value.status_code == 404

    @pytest.mark.asyncio
    async def test_wrong_user_denied(self, fresh_db, user):
        await fresh_db.chat_conversations.insert_one({
            "conversation_id": "conv_other",
            "user_id": "user_999",
            "trust_id": "trust_t1",
            "title": "Other",
            "messages": [],
            "message_count": 0,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        body = UploadReceiptBody(doc_id="doc_1", title="X", category="other")
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc:
            await post_upload_receipt("conv_other", body, user)
        assert exc.value.status_code == 404


class TestRecentVaultUploadsContext:
    @pytest.mark.asyncio
    async def test_lightweight_intent_has_recent_vault_uploads(self, fresh_db):
        # seed trust
        await fresh_db.trusts.insert_one({
            "trust_id": "trust_t1",
            "user_id": "user_123",
            "name": "Test Trust",
            "trust_type": "revocable",
            "status": "active",
        })
        # seed vault docs
        for i in range(3):
            await fresh_db.vault_documents.insert_one({
                "doc_id": f"doc_{i}",
                "trust_id": "trust_t1",
                "user_id": "user_123",
                "title": f"Doc {i}",
                "category": "tax_return",
                "category_label": "Tax Return",
                "created_at": datetime.now(timezone.utc).isoformat(),
            })
        ctx = await build_trust_context("user_123", "trust_t1", intent="ask_knowledge")
        assert "recent_vault_uploads" in ctx
        assert isinstance(ctx["recent_vault_uploads"], list)
        assert len(ctx["recent_vault_uploads"]) > 0
        first = ctx["recent_vault_uploads"][0]
        assert "doc_id" in first
        assert "title" in first
        assert "category" in first
        assert "category_label" in first
        assert "uploaded_at" in first


class TestPlainLanguageInstruction:
    @pytest.mark.asyncio
    async def test_system_prompt_includes_plain_language_guard(self, fresh_db, monkeypatch):
        import chat_service as cs
        # monkeypatch db in chat_service for trust lookup
        monkeypatch.setattr(cs, "db", fresh_db, raising=False)
        await fresh_db.trusts.insert_one({
            "trust_id": "trust_t1",
            "user_id": "user_123",
            "name": "Test Trust",
            "trust_type": "revocable",
            "status": "active",
        })
        ctx = await cs.build_trust_context("user_123", "trust_t1", intent="general_chat")
        prompt = cs._build_system_prompt("general_chat", "hello", ctx, [], stream_mode=False)
        assert "Never include internal route paths" in prompt
