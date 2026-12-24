"""Deed -> Schedule A: the uploaded document must reach the extractor AND land on the record.

Two separate defects, both required for Jeff's test to pass:

  1. BLIND EXTRACTOR — extract_action_data() only ever received the raw chat
     message. generate_action_card() got trust_context (which carries the
     uploaded doc text for the reply) but never passed it to the extractor, so
     the extracted text never reached the model. Measured before the fix: 0 of 6
     deed facts present in the extractor prompt, while the deed text was right
     there in hand.

  2. DEAD-END FIELDS — ScheduleAItemCreate has `identifier` and `location`, but
     neither appeared in the contribute_asset field_map nor in the handler, so a
     deed's APN and legal description were read and then discarded even when
     extraction worked.

These tests fail if either half regresses.
"""
import os
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

from routers.chat import ACTION_EXECUTION_MAP  # noqa: E402
import action_registry  # noqa: E402


def _map_action_card_data(card_type, card_data):
    """Reproduce _execute_approved_action's mapping step exactly."""
    mapping = ACTION_EXECUTION_MAP.get(card_type)
    if not mapping:
        return None
    field_map = mapping["field_map"]
    mapped = {}
    for src_key, dst_key in field_map.items():
        if src_key in card_data and card_data[src_key] is not None:
            mapped[dst_key] = card_data[src_key]
    return mapped


DEED_FACTS = {
    "grantor": "Robert J. Halverson",
    "apn": "34-052-0112",
    "legal": "SUNSET ACRES",
    "value": "418,000",
    "recording": "Book 6214",
    "instrument": "QUITCLAIM",
}


# ---------------------------------------------------------------- extractor wiring

@pytest.mark.asyncio
async def test_extractor_receives_uploaded_document_text(monkeypatch):
    """generate_action_card must forward conversation_documents text to the extractor."""
    import chat_service
    import ai_client

    captured = {}

    async def fake_extract(user_message, intent, entities, ai_client_module,
                           document_text="", document_titles=None):
        captured["document_text"] = document_text
        captured["document_titles"] = document_titles or []
        return {"action_type": intent, "extracted": {"description": "x"}}

    monkeypatch.setattr(chat_service, "extract_action_data", fake_extract)
    monkeypatch.setattr(ai_client, "ai_draft", lambda **kw: None)

    deed_text = "QUITCLAIM DEED ... APN 34-052-0112 ... Robert J. Halverson ..."
    trust_context = {
        "conversation_documents": [{
            "doc_id": "doc_1",
            "title": "quitclaim-deed.pdf",
            "category_label": "Deed / Property Document",
            "extracted_text": deed_text,
            "text_available": True,
        }]
    }

    await chat_service.generate_action_card(
        "contribute_asset", {}, "transfer this into my trust",
        trust_context, "I can help.", user_id=None, trust_id=None,
    )

    assert captured.get("document_text", "").strip() == deed_text.strip()
    assert "quitclaim-deed.pdf" in captured.get("document_titles", [])


@pytest.mark.asyncio
async def test_extractor_prompt_contains_document_block(monkeypatch):
    """The built prompt must carry the deed text inside a fenced block."""
    import chat_service
    import ai_client

    captured = {}

    async def fake_ai_draft(system_prompt=None, user_content=None, **kw):
        captured["content"] = user_content or ""
        return '{"extracted": {}}'

    monkeypatch.setattr(ai_client, "ai_draft", fake_ai_draft)

    await chat_service.extract_action_data(
        "transfer the property in this deed into my trust",
        "contribute_asset", {}, None,
        document_text="QUITCLAIM DEED APN 34-052-0112 Robert J. Halverson",
        document_titles=["quitclaim-deed.pdf"],
    )

    content = captured["content"]
    assert "--- DOCUMENT START ---" in content
    assert "--- DOCUMENT END ---" in content
    for needle in ("QUITCLAIM", "34-052-0112", "Robert J. Halverson"):
        assert needle in content
    # the user's own words must survive alongside the document
    assert "transfer the property in this deed" in content


@pytest.mark.asyncio
async def test_no_document_means_no_document_block(monkeypatch):
    """Absent a document the prompt stays exactly as it was before the change."""
    import chat_service
    import ai_client

    captured = {}

    async def fake_ai_draft(system_prompt=None, user_content=None, **kw):
        captured["content"] = user_content or ""
        return '{"extracted": {}}'

    monkeypatch.setattr(ai_client, "ai_draft", fake_ai_draft)

    await chat_service.extract_action_data("add my car", "contribute_asset", {}, None)

    assert "--- DOCUMENT START ---" not in captured["content"]


def test_document_text_is_capped():
    """A huge document must not blow the extractor's context."""
    import chat_service
    assert chat_service.DOCUMENT_TEXT_LIMIT > 0
    assert chat_service.DOCUMENT_TEXT_LIMIT <= 20000


# ---------------------------------------------------------- identifiers survive

def test_contribute_asset_field_map_carries_title_identifiers():
    """APN / legal description / address spellings must survive the strict allowlist."""
    field_map = ACTION_EXECUTION_MAP["contribute_asset_preview"]["field_map"]

    assert field_map.get("identifier") == "identifier"
    assert field_map.get("apn") == "identifier"
    assert field_map.get("parcel_number") == "identifier"
    assert field_map.get("account_number") == "identifier"
    assert field_map.get("vin") == "identifier"

    assert field_map.get("location") == "location"
    assert field_map.get("legal_description") == "location"
    assert field_map.get("address") == "location"
    assert field_map.get("property_address") == "location"


def test_deed_card_data_maps_to_handler_keys():
    """A realistic deed card must produce identifier + location for the handler."""
    card_data = {
        "asset_type": "real_property",
        "description": "Single-family residence, Provo UT",
        "value": 418000,
        "date_acquired": "2019-04-09",
        "apn": "34-052-0112",
        "legal_description": "Lot 14, Block 3, SUNSET ACRES SUBDIVISION",
        "grantor_name": "Robert J. Halverson",
    }

    mapped = _map_action_card_data("contribute_asset_preview", card_data)

    assert mapped is not None
    assert mapped["identifier"] == "34-052-0112"
    assert "SUNSET ACRES" in mapped["location"]
    assert mapped["description"] == "Single-family residence, Provo UT"
    assert mapped["approximate_value"] == 418000
    assert mapped["grantor_name"] == "Robert J. Halverson"


def test_action_schema_exposes_identifier_and_location():
    """The extractor only emits fields the action schema advertises."""
    fields = action_registry.ACTION_REGISTRY["contribute_asset"]["fields"]
    names = {f["name"] for f in fields}

    assert "identifier" in names
    assert "location" in names
