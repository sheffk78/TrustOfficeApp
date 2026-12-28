#!/usr/bin/env python3
"""Regression tests for multi-turn action-card refinement (2026-12-28).

All four defects asserted here were found by driving the LIVE assistant on
2026-12-28, after the 12-23 acceptance fixes. The existing suite was green
because nothing covered the ordinary way a member supplies an asset: in two
turns, answering the card's own question.

The bug that motivated this file: the model replied "I've updated the
contribution card with those details", the stored card still read
value=null / institution=null, and approving wrote a blank Schedule A row.

Run: .venv/bin/python -m pytest tests/test_action_card_refinement.py -q
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

os.environ.setdefault("JWT_SECRET", "refinement-regression-secret-not-prod")
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27999")
os.environ.setdefault("DB_NAME", "trustoffice_refinement_regression")
os.environ["RATE_LIMIT_DISABLED"] = "1"
os.environ.setdefault("MAILERCLOUD_API_KEY", "")
os.environ.setdefault("DISCORD_WEBHOOK_URL", "")
os.environ.setdefault("POSTMARK_SERVER_TOKEN", "")

import pytest

import action_card_refinement as acr


# --------------------------------------------------------------------------
# 1. Merging rules — the core claim: new detail lands, null never erases.
# --------------------------------------------------------------------------

def test_mergeable_drops_empty_and_control_keys():
    got = acr._mergeable({
        "institution": "Fidelity",
        "value": None,
        "description": "   ",
        "dry_run_result": {"would_succeed": True},
        "conversation_id": "conv_x",
        "account_last_four": "4471",
        "participants": [],
    })
    assert got == {"institution": "Fidelity", "account_last_four": "4471"}


def test_mergeable_rejects_prose_length_garbage():
    """A 600-char blob is the model explaining itself, not a field value."""
    long_text = "x" * 600
    got = acr._mergeable({"institution": "Fidelity", "notes": long_text})
    assert "notes" not in got
    assert got["institution"] == "Fidelity"


def test_changed_fills_blanks_and_reports_real_differences():
    card = {"description": "Brokerage account", "value": None, "institution": ""}
    incoming = {"description": "Brokerage account", "value": 85000,
                "institution": "Fidelity"}
    diffs = acr._changed(card, incoming)
    # Same description is not a diff; the two blanks are.
    assert diffs == {"value": 85000, "institution": "Fidelity"}


def test_changed_empty_when_turn_restates_the_card():
    """Repeating existing detail must not look like an update."""
    card = {"description": "Brokerage account", "value": 85000}
    assert acr._changed(card, {"description": "Brokerage account",
                               "value": 85000}) == {}


# --------------------------------------------------------------------------
# 2. The end-to-end merge, with extractor + action layer stubbed.
# --------------------------------------------------------------------------

class _FakeDB:
    pass


def _patch_pipeline(monkeypatch, extracted, pending_card, dry_run=None,
                    errors=None):
    """Wire refine_pending_card to fakes without touching the real DB."""
    import approval_handler
    import chat_service
    import action_layer
    import actions_seed

    async def fake_pending(conversation_id, user_id):
        return (1, pending_card) if pending_card is not None else (None, None)

    async def fake_extract(*a, **kw):
        return {"extracted": extracted}

    async def fake_call_action(name, mapped, **kw):
        result = dry_run if dry_run is not None else {"would_succeed": True}
        if errors:
            result = dict(result, validation_errors=errors)
        return {"dry_run": True, "result": result}

    monkeypatch.setattr(approval_handler, "get_latest_pending_action",
                        fake_pending)
    monkeypatch.setattr(chat_service, "extract_action_data", fake_extract)
    monkeypatch.setattr(chat_service, "_map_action_card_data",
                        lambda t, d: dict(d))
    monkeypatch.setattr(chat_service, "_map_card_type_to_endpoint",
                        lambda t: "contribute_asset")
    monkeypatch.setattr(actions_seed, "get_chat_intent_action",
                        lambda e: "contribute-property-to-trust")
    monkeypatch.setattr(action_layer, "call_action", fake_call_action)


@pytest.mark.asyncio
async def test_follow_up_details_merge_into_pending_card(monkeypatch):
    """The exact live failure: blank card + detail-rich follow-up."""
    pending = {
        "type": "contribute_asset_preview",
        "confirmation_status": "pending",
        "data": {"description": "Brokerage account", "value": None,
                 "institution": None},
    }
    _patch_pipeline(
        monkeypatch,
        {"institution": "Fidelity", "value": 85000,
         "account_last_four": "4471", "description": "Brokerage account"},
        pending,
    )

    merged, idx, note, blocked = await acr.refine_pending_card(
        db=_FakeDB(), conversation_id="conv_1", user_id="u1",
        message="Fidelity brokerage, about 85000, ending 4471",
        intent="general_chat", entities={}, trust_context={},
        trust_id="trust_x",
    )

    assert blocked is None
    assert idx == 1
    assert merged is not None
    d = merged["data"]
    assert d["institution"] == "Fidelity"
    assert d["value"] == 85000
    assert d["account_last_four"] == "4471"
    # The card stays the same kind of action.
    assert merged["type"] == "contribute_asset_preview"
    # And the stale dry-run must not survive as evidence about new data.
    assert d.get("dry_run_result") == {"would_succeed": True}
    # The model is told exactly what the card holds.
    assert "value=85000" in note and "institution=Fidelity" in note


@pytest.mark.asyncio
async def test_dry_run_failure_blocks_the_merge(monkeypatch):
    """Never persist a card the action layer already knows is invalid."""
    pending = {"type": "contribute_asset_preview",
               "confirmation_status": "pending",
               "data": {"description": "Brokerage account"}}
    _patch_pipeline(
        monkeypatch,
        {"description": "Brokerage account", "value": "not-a-number"},
        pending,
        errors=["value must be numeric"],
    )

    merged, idx, note, blocked = await acr.refine_pending_card(
        db=_FakeDB(), conversation_id="conv_1", user_id="u1",
        message="value is not-a-number", intent="general_chat", entities={},
        trust_context={}, trust_id="trust_x",
    )

    assert merged is None, "an invalid card must not be written"
    assert blocked and "numeric" in blocked["reason"]
    assert note is None


@pytest.mark.asyncio
async def test_no_pending_card_means_nothing_happens(monkeypatch):
    _patch_pipeline(monkeypatch, {"value": 100}, None)
    merged, idx, note, blocked = await acr.refine_pending_card(
        db=_FakeDB(), conversation_id="conv_1", user_id="u1",
        message="add 100", intent="general_chat", entities={},
        trust_context={}, trust_id="trust_x",
    )
    assert (merged, idx, note, blocked) == (None, None, None, None)


@pytest.mark.asyncio
async def test_decided_card_is_never_refined(monkeypatch):
    """An approved or rejected card is history, not editable."""
    pending = {"type": "contribute_asset_preview",
               "confirmation_status": "approved",
               "data": {"description": "Brokerage account"}}
    _patch_pipeline(monkeypatch, {"value": 5000}, pending)
    merged, idx, note, blocked = await acr.refine_pending_card(
        db=_FakeDB(), conversation_id="conv_1", user_id="u1",
        message="actually it was 5000", intent="general_chat", entities={},
        trust_context={}, trust_id="trust_x",
    )
    assert merged is None


@pytest.mark.asyncio
async def test_restating_the_card_reports_current_without_writing(monkeypatch):
    """If the turn adds nothing new, say what the card holds; do not write."""
    pending = {"type": "contribute_asset_preview",
               "confirmation_status": "pending",
               "data": {"description": "Brokerage account", "value": 85000}}
    _patch_pipeline(monkeypatch, {"description": "Brokerage account",
                                  "value": 85000}, pending)
    merged, idx, note, blocked = await acr.refine_pending_card(
        db=_FakeDB(), conversation_id="conv_1", user_id="u1",
        message="so it's 85k, right?", intent="general_chat", entities={},
        trust_context={}, trust_id="trust_x",
    )
    assert merged is None
    assert blocked is None
    assert "value=85000" in note


# --------------------------------------------------------------------------
# 3. History exposure — the model can only avoid inventing an update if it
#    can see the pending card's fields.
# --------------------------------------------------------------------------

def test_pending_card_fields_reach_model_history():
    """Read chat.py as source.

    Deliberately does NOT import routers.chat: importing it binds a real motor
    client, which fights the mongomock rebind that test_oauth_callback_redirects
    performs at its own import time. That interference made this suite's
    ordering decide whether an unrelated oauth test passed.
    """
    path = os.path.join(os.path.dirname(__file__), "..", "routers", "chat.py")
    src = open(path, encoding="utf-8").read()
    assert 'entry["action_card"]["data"]' in src, (
        "pending card fields must be exposed to the model, or it narrates "
        "updates it has no mechanism to make"
    )
    assert '"confirmation_status"] == "pending"' in src


def test_refinement_is_wired_into_both_chat_paths():
    path = os.path.join(os.path.dirname(__file__), "..", "routers", "chat.py")
    src = open(path, encoding="utf-8").read()
    # Both the streaming generator and the batch handler must call the merge.
    assert src.count("refine_pending_card") >= 2, "refinement must be wired into both chat paths"
    assert src.count("persist_merged_card") >= 2, "both paths must persist the merged card"

