"""
Unit tests for the 3-tier document classifier (backend/doc_type_inference.py).

Covers:
- Tier 1 filename regex (kept, deterministic)
- Tier 2 content-based classification (mocked ai_haiku)
- Tier 3 vision classification (mocked _call_openrouter_vision)
- Orchestrator decision logic (classify_upload)

Run: pytest backend/tests/test_doc_type_classifier.py -v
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


@pytest.fixture(autouse=True)
def _patch_ai_client(monkeypatch):
    """Stub ai_client so doc_type_inference can import it."""
    import ai_client
    async def _fake_ai_haiku(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
        return ""
    monkeypatch.setattr(ai_client, "ai_haiku", _fake_ai_haiku)


@pytest.fixture
def patch_extract_text(monkeypatch):
    def _make(text):
        import trust_doc_analyzer
        monkeypatch.setattr(trust_doc_analyzer, "extract_text", lambda fc, filename="": text)
    return _make


class TestTier1FilenameRegex:
    def test_trust_instrument_from_filename(self):
        from doc_type_inference import infer_doc_type
        assert infer_doc_type("Trust_Agreement_John_Doe.pdf") == "trust_instrument"

    def test_amendment_from_title(self):
        from doc_type_inference import infer_doc_type
        assert infer_doc_type("doc.pdf", title="First Amendment") == "amendment"

    def test_ein_letter_from_filename(self):
        from doc_type_inference import infer_doc_type
        assert infer_doc_type("CP575.pdf") == "ein_letter"

    def test_no_match_returns_none(self):
        from doc_type_inference import infer_doc_type
        assert infer_doc_type("IMG_0001.jpg") is None


class TestTier2ContentClassification:
    @pytest.mark.asyncio
    async def test_trust_instrument_text(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_content

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return '{"category": "trust_instrument", "confidence": 0.92, "needs_review": false, "reason": "contains trust language"}'

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)

        result = await infer_doc_type_from_content("This is a revocable trust agreement.")
        assert result["category"] == "trust_instrument"
        assert result["confidence"] == pytest.approx(0.92)
        assert result["needs_review"] is False

    @pytest.mark.asyncio
    async def test_cp575_letter_text(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_content

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return '{"category": "ein_letter", "confidence": 0.88, "needs_review": false, "reason": "CP575 language"}'

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)

        result = await infer_doc_type_from_content("Employer Identification Number CP575")
        assert result["category"] == "ein_letter"
        assert result["confidence"] == pytest.approx(0.88)

    @pytest.mark.asyncio
    async def test_garbage_text_needs_review(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_content

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return '{"category": "other", "confidence": 0.2, "needs_review": true, "reason": "unreadable"}'

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)

        result = await infer_doc_type_from_content("asdf1234!!!")
        assert result["category"] == "other"
        assert result["needs_review"] is True

    @pytest.mark.asyncio
    async def test_ai_client_unavailable(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_content

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", None)

        result = await infer_doc_type_from_content("some text")
        assert result["category"] == "other"
        assert result["needs_review"] is True
        assert "unavailable" in result["reason"]

    @pytest.mark.asyncio
    async def test_parse_failure_falls_back(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_content

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return "not json at all"

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)

        result = await infer_doc_type_from_content("text")
        assert result["category"] == "other"
        assert result["needs_review"] is True

    @pytest.mark.asyncio
    async def test_low_confidence_forces_review(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_content

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return '{"category": "trust_instrument", "confidence": 0.4, "needs_review": false, "reason": "maybe"}'

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)

        result = await infer_doc_type_from_content("maybe a trust")
        assert result["category"] == "trust_instrument"
        assert result["confidence"] == pytest.approx(0.4)
        assert result["needs_review"] is True


class TestTier3VisionClassification:
    @pytest.mark.asyncio
    async def test_image_classification(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_image

        def _fake_vision(model, system_prompt, user_content, image_b64, image_mime="image/jpeg", max_tokens=400, temperature=0.3):
            return '{"category": "bank_statement", "confidence": 0.85, "needs_review": false, "reason": "layout matches"}'

        import openrouter_client
        monkeypatch.setattr(openrouter_client, "_call_openrouter_vision", _fake_vision)

        result = await infer_doc_type_from_image(b"fake_image_bytes", "image/png")
        assert result["category"] == "bank_statement"
        assert result["confidence"] == pytest.approx(0.85)
        assert result["needs_review"] is False

    @pytest.mark.asyncio
    async def test_vision_client_unavailable(self, monkeypatch):
        from doc_type_inference import infer_doc_type_from_image

        import openrouter_client
        monkeypatch.delattr(openrouter_client, "_call_openrouter_vision", raising=False)

        result = await infer_doc_type_from_image(b"fake_image_bytes", "image/png")
        assert result["category"] == "other"
        assert result["needs_review"] is True
        assert "unavailable" in result["reason"]

    @pytest.mark.asyncio
    async def test_vision_empty_image(self):
        from doc_type_inference import infer_doc_type_from_image
        result = await infer_doc_type_from_image(b"", "image/jpeg")
        assert result["category"] == "other"
        assert result["needs_review"] is True


class TestOrchestratorClassifyUpload:
    @pytest.mark.asyncio
    async def test_tier1_agrees_with_tier2(self, monkeypatch, patch_extract_text):
        from doc_type_inference import classify_upload

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return '{"category": "trust_instrument", "confidence": 0.92, "needs_review": false, "reason": "agree"}'

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)
        patch_extract_text("This is a trust agreement.")

        result = await classify_upload(
            file_content=b"%PDF text",
            file_name="Trust_Agreement.pdf",
            title="Trust Agreement",
            content_type="application/pdf",
        )
        assert result["category"] == "trust_instrument"
        assert result["via"] == "filename"
        assert result["needs_review"] is False

    @pytest.mark.asyncio
    async def test_tier2_disagrees_low_confidence(self, monkeypatch, patch_extract_text):
        from doc_type_inference import classify_upload

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return '{"category": "bank_statement", "confidence": 0.4, "needs_review": true, "reason": "unsure"}'

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)
        patch_extract_text("some text")

        result = await classify_upload(
            file_content=b"%PDF text",
            file_name="Trust_Agreement.pdf",
            title="Trust Agreement",
            content_type="application/pdf",
        )
        assert result["category"] == "other"
        assert result["needs_review"] is True
        assert result["via"] == "content"

    @pytest.mark.asyncio
    async def test_no_tier1_tier2_confident(self, monkeypatch, patch_extract_text):
        from doc_type_inference import classify_upload

        async def _fake(system_prompt, user_content, max_tokens=400, temperature=0.3, document_id=None):
            return '{"category": "ein_letter", "confidence": 0.88, "needs_review": false, "reason": "CP575"}'

        import ai_client
        monkeypatch.setattr(ai_client, "ai_haiku", _fake)
        patch_extract_text("CP575 language")

        result = await classify_upload(
            file_content=b"%PDF text",
            file_name="scan.pdf",
            title="Scan",
            content_type="application/pdf",
        )
        assert result["category"] == "ein_letter"
        assert result["via"] == "content"
        assert result["needs_review"] is False

    @pytest.mark.asyncio
    async def test_image_content_type_uses_vision(self, monkeypatch):
        from doc_type_inference import classify_upload

        def _fake_vision(model, system_prompt, user_content, image_b64, image_mime="image/jpeg", max_tokens=400, temperature=0.3):
            return '{"category": "deed", "confidence": 0.75, "needs_review": false, "reason": "signature block visible"}'

        import openrouter_client
        monkeypatch.setattr(openrouter_client, "_call_openrouter_vision", _fake_vision)

        result = await classify_upload(
            file_content=b"\x89PNG\r\n\x1a\n",
            file_name="photo.png",
            title="Photo",
            content_type="image/png",
        )
        assert result["category"] == "deed"
        assert result["via"] == "vision"
        assert result["needs_review"] is False

    @pytest.mark.asyncio
    async def test_no_signals_fallback(self):
        from doc_type_inference import classify_upload

        result = await classify_upload(
            file_content=b"",
            file_name="",
            title="",
            content_type="application/octet-stream",
        )
        assert result["category"] == "other"
        assert result["via"] is None
        assert result["needs_review"] is True
