"""Conversation-document content awareness (2026-12-12, Jeff directive).

When a document is uploaded in a conversation, its extracted text must reach
the assistant's context so it can discuss contents — never 'I can't see files'.
Covers: upload-time caching, receipt-driven injection, member scoping,
extraction-failure soft-fail, and on-demand backfill.
"""
import asyncio
import os
import sys
from pathlib import Path

import motor.motor_asyncio
import mongomock_motor

# Patch motor before any backend import touches database.py
motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

os.environ.setdefault("JWT_SECRET", "test-jwt-secret")
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from routers.chat import _load_conversation_documents  # noqa: E402
from trust_brief import build_trust_brief  # noqa: E402


class _FakeCursor:
    def __init__(self, docs):
        self._docs = docs
    async def to_list(self, n):
        return self._docs[:n]


class _FakeVault:
    def __init__(self, docs):
        self.docs = docs
        self.updates = []
    def find(self, query, projection=None):
        wanted = set(query["doc_id"]["$in"])
        hits = [d for d in self.docs
                if d["doc_id"] in wanted
                and d["user_id"] == query["user_id"]
                and d["trust_id"] == query["trust_id"]]
        return _FakeCursor(hits)
    async def update_one(self, query, update):
        self.updates.append((query, update))
        for d in self.docs:
            if d["doc_id"] == query["doc_id"]:
                d.update(update["$set"])


class _FakeDB:
    def __init__(self, docs):
        self.vault_documents = _FakeVault(docs)


def _receipt_msg(doc_id):
    return {
        "role": "assistant",
        "card_type": "upload_receipt",
        "action_card": {"type": "upload_receipt", "data": {"doc_id": doc_id}},
    }


def _run(coro):
    return asyncio.run(coro)


def test_receipt_doc_text_injected():
    db = _FakeDB([{
        "doc_id": "doc_1", "user_id": "u1", "trust_id": "t1",
        "title": "Container Transfer", "category_label": "Asset Transfer / Assignment",
        "extracted_text": "TRANSFER OF PERSONAL PROPERTY: 20-foot container...",
        "file_content": None, "file_name": "transfer.pdf", "file_size_bytes": 1605,
    }])
    out = _run(_load_conversation_documents(db, "c1", "u1", "t1", [_receipt_msg("doc_1")]))
    assert len(out) == 1
    assert out[0]["text_available"] is True
    assert "20-foot container" in out[0]["extracted_text"]


def test_no_receipts_no_docs():
    db = _FakeDB([])
    out = _run(_load_conversation_documents(db, "c1", "u1", "t1", [{"role": "user", "content": "hi"}]))
    assert out == []


def test_cross_scope_docs_excluded():
    # doc belongs to another user — must never be returned
    db = _FakeDB([{
        "doc_id": "doc_x", "user_id": "OTHER", "trust_id": "t1",
        "title": "Private", "category_label": "Other", "extracted_text": "secret",
        "file_content": None, "file_name": "x.pdf", "file_size_bytes": 10,
    }])
    out = _run(_load_conversation_documents(db, "c1", "u1", "t1", [_receipt_msg("doc_x")]))
    assert out == []


def test_extraction_failure_soft_fails(monkeypatch):
    import trust_doc_analyzer
    def _boom(content, filename=""):
        raise RuntimeError("corrupt pdf")
    monkeypatch.setattr(trust_doc_analyzer, "extract_text", _boom)
    db = _FakeDB([{
        "doc_id": "doc_2", "user_id": "u1", "trust_id": "t1",
        "title": "Broken", "category_label": "Other", "extracted_text": None,
        "file_content": b"%PDF-1.4 broken", "file_name": "b.pdf", "file_size_bytes": 100,
    }])
    out = _run(_load_conversation_documents(db, "c1", "u1", "t1", [_receipt_msg("doc_2")]))
    assert len(out) == 1 and out[0]["text_available"] is False


def test_backfill_on_demand():
    # pre-feature doc: no extracted_text but has bytes -> extract + persist
    txt = b"TRANSFER OF PERSONAL PROPERTY\n20-foot shipping container at Zera Springs"
    db = _FakeDB([{
        "doc_id": "doc_3", "user_id": "u1", "trust_id": "t1",
        "title": "Old Upload", "category_label": "Other", "extracted_text": None,
        "file_content": txt, "file_name": "old.txt", "file_size_bytes": len(txt),
    }])
    out = _run(_load_conversation_documents(db, "c1", "u1", "t1", [_receipt_msg("doc_3")]))
    assert out[0]["text_available"] is True
    assert "Zera Springs" in out[0]["extracted_text"]
    assert db.vault_documents.updates, "backfill must persist extracted_text to the doc"


def test_brief_renders_conversation_documents():
    ctx = {
        "active_trust": {"name": "T", "trust_id": "t1"},
        "trust_details": {},
        "beneficiaries": [], "upcoming_deadlines": [], "tax_deadlines": [],
        "conversation_documents": [{
            "doc_id": "doc_1", "title": "Container Transfer",
            "category_label": "Asset Transfer / Assignment",
            "extracted_text": "TRANSFER OF PERSONAL PROPERTY...",
            "text_available": True,
        }],
    }
    brief = build_trust_brief(ctx)
    assert "Documents Shared in This Conversation" in brief["text"]
    assert "TRANSFER OF PERSONAL PROPERTY" in brief["text"]


def test_text_caps_enforced():
    big = "x" * 50000
    db = _FakeDB([{
        "doc_id": "doc_big", "user_id": "u1", "trust_id": "t1",
        "title": "Big", "category_label": "Other", "extracted_text": big,
        "file_content": None, "file_name": "big.txt", "file_size_bytes": 50000,
    }])
    out = _run(_load_conversation_documents(db, "c1", "u1", "t1", [_receipt_msg("doc_big")]))
    assert len(out[0]["extracted_text"]) == 6000, "per-doc cap is 6000 chars"
