"""
Wiring tests for vault upload classification fields.

Verifies that the upload handler stores the new doc classification fields
(doc_classified_via, doc_classification_confidence, doc_needs_review) on the
vault document record.

Run: pytest backend/tests/test_vault_upload_classifier_wiring.py -v
"""

import io
import os
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test")
os.environ.setdefault("JWT_SECRET", "test-secret-not-used-in-unit-tests")


class FakeCollection:
    def __init__(self, find_one_result=None):
        self._find_one_result = find_one_result
        self.last_record = None

    async def find_one(self, *a, **k):
        return self._find_one_result

    async def insert_one(self, record):
        self.last_record = record
        return None

    async def update_one(self, *a, **k):
        return None


class FakeDB:
    def __init__(self):
        self.trusts = FakeCollection(find_one_result={"trust_id": "t1", "user_id": "test_user_1"})
        self.vault_documents = FakeCollection()
        self.trust_document_analysis = FakeCollection()

    def __getattr__(self, name):
        col = FakeCollection()
        setattr(self, name, col)
        return col


@pytest.fixture
def fake_db(monkeypatch):
    import routers.vault as vault
    import utils.audit as audit
    import trust_doc_analyzer

    db = FakeDB()
    monkeypatch.setattr(vault, "db", db)

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(audit, "log_audit_event", _noop)
    monkeypatch.setattr(vault, "log_audit_event", _noop)
    monkeypatch.setattr(trust_doc_analyzer, "analyze_trust_document", _noop)
    return db


@pytest.fixture
def client(fake_db, monkeypatch):
    import dependencies

    fake_user = {"user_id": "test_user_1", "email": "qa@trustoffice.app"}

    async def fake_get_current_user():
        return fake_user

    async def fake_require_write_access():
        return fake_user

    import routers.vault as vault
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    test_app = FastAPI()
    test_app.include_router(vault.router, prefix="/api")
    test_app.dependency_overrides[dependencies.get_current_user] = fake_get_current_user
    test_app.dependency_overrides[dependencies.require_write_access] = fake_require_write_access
    return TestClient(test_app)


class TestVaultUploadClassifierWiring:
    def test_new_fields_stored_on_upload(self, client, fake_db, monkeypatch):
        import doc_type_inference

        async def _fake_classify_upload(file_content, file_name, title, content_type):
            return {
                "category": "trust_instrument",
                "confidence": 0.92,
                "needs_review": False,
                "via": "content",
                "reason": "ai agreed with filename",
            }

        monkeypatch.setattr(doc_type_inference, "classify_upload", _fake_classify_upload)

        small_pdf = (
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"trailer<</Root 1 0 R>>\n%%EOF"
        )
        resp = client.post(
            "/api/trusts/t1/vault/upload",
            files={"file": ("trust.pdf", io.BytesIO(small_pdf), "application/pdf")},
            data={"title": "Trust Declaration", "category": "other"},
        )
        assert resp.status_code == 200, f"got {resp.status_code}: {resp.text[:300]}"
        body = resp.json()
        assert body.get("doc_id", "").startswith("doc_")
        # response contract: FE confirm-chip reads these keys
        assert body["doc_category"] == "trust_instrument"
        assert body["doc_classified_via"] == "content"
        assert body["doc_classification_confidence"] == pytest.approx(0.92)
        assert body["doc_needs_review"] is False

        saved = getattr(fake_db.vault_documents, "last_record", None)
        assert saved is not None
        assert saved["category"] == "trust_instrument"
        assert saved["doc_classified_via"] == "content"
        assert saved["doc_classification_confidence"] == pytest.approx(0.92)
        assert saved["doc_needs_review"] is False
        assert saved["doc_type_inferred"] is True

    def test_member_chosen_category_wins(self, client, fake_db, monkeypatch):
        import doc_type_inference

        async def _fake_classify_upload(file_content, file_name, title, content_type):
            return {
                "category": "bank_statement",
                "confidence": 0.88,
                "needs_review": False,
                "via": "content",
                "reason": "looks like a statement",
            }

        monkeypatch.setattr(doc_type_inference, "classify_upload", _fake_classify_upload)

        small_pdf = (
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"trailer<</Root 1 0 R>>\n%%EOF"
        )
        resp = client.post(
            "/api/trusts/t1/vault/upload",
            files={"file": ("trust.pdf", io.BytesIO(small_pdf), "application/pdf")},
            data={"title": "Trust Declaration", "category": "trust_instrument"},
        )
        assert resp.status_code == 200, f"got {resp.status_code}: {resp.text[:300]}"

        saved = getattr(fake_db.vault_documents, "last_record", None)
        assert saved is not None
        # member chose trust_instrument; classifier said bank_statement
        assert saved["category"] == "trust_instrument"
        assert saved["doc_classified_via"] == "content"
        assert saved["doc_type_inferred"] is False

    def test_upload_response_keeps_existing_fields(self, client, fake_db, monkeypatch):
        import doc_type_inference

        async def _fake_classify_upload(file_content, file_name, title, content_type):
            return {
                "category": "other",
                "confidence": 0.0,
                "needs_review": True,
                "via": None,
                "reason": "no signal",
            }

        monkeypatch.setattr(doc_type_inference, "classify_upload", _fake_classify_upload)

        small_pdf = (
            b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"trailer<</Root 1 0 R>>\n%%EOF"
        )
        resp = client.post(
            "/api/trusts/t1/vault/upload",
            files={"file": ("scan.pdf", io.BytesIO(small_pdf), "application/pdf")},
            data={"title": "Scan", "category": "other"},
        )
        assert resp.status_code == 200, f"got {resp.status_code}: {resp.text[:300]}"
        body = resp.json()
        # existing fields must still be present
        assert "doc_id" in body
        assert "category" in body
        assert "category_label" in body
        assert "file_name" in body
        assert "file_size" in body
        assert "tags" in body
        assert "message" in body
        # new fields should be in the stored record even if not in response
        saved = getattr(fake_db.vault_documents, "last_record", None)
        assert saved is not None
        assert "doc_classified_via" in saved
        assert "doc_classification_confidence" in saved
        assert "doc_needs_review" in saved
