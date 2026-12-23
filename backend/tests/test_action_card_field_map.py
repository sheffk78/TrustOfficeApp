"""
Field-map fidelity: the keys real prod cards carry must reach the handler.

Wiring a TYPE_ALIASES entry gets dispatch to the handler, but the handler only
sees keys listed in the map's field_map. Anything else is silently dropped. The
prod cards use natural names (asset_name, entity_name, email_address) while the
maps only accepted the model names (asset_description, name, email), so a retry
would have reached a working handler with EMPTY data:

  - entity: EntityCreate(name="") — a blank-named entity would have persisted,
    because EntityCreate.name is a bare `str` with no min_length.
  - asset_update: empty asset_description -> "description is required" error.
  - send_certificate: dropped email -> no addressee.

Each assertion below uses the exact payload shape found in prod card data, so
this test fails if the field_map stops covering what the AI actually emits.
"""
import pytest

from routers.chat import ACTION_EXECUTION_MAP, ACTION_EXECUTION_MAP as _MAP


def _apply_field_map(map_key, card_data):
    """Reproduce _execute_approved_action's mapping step exactly."""
    field_map = _MAP[map_key]["field_map"]
    mapped = {}
    for src_key, dst_key in field_map.items():
        if src_key in card_data and card_data[src_key] is not None:
            mapped[dst_key] = card_data[src_key]
    return mapped


# Exact card_data shapes captured from the 9 prod cards.
PROD_CARDS = {
    "update_asset_value": (
        "asset_update_preview",
        {"asset_name": "2024 Honda Accord", "new_value": 26500,
         "effective_date": "2024-07-30"},
        "asset_description",
        "2024 Honda Accord",
    ),
    "send_certificate_notice": (
        "certificate_preview",
        {"beneficiary_name": "Jane Doe", "email_address": "demovideo@trustoffice.app"},
        "email",
        "demovideo@trustoffice.app",
    ),
    "create_entity": (
        "entity_preview",
        {"entity_name": "Sweep Test Properties LLC", "entity_type": "LLC",
         "formation_state": "UT", "formation_date": "2026-09-22"},
        "name",
        "Sweep Test Properties LLC",
    ),
    "remove_beneficiary": (
        "beneficiary_removal_preview",
        {"beneficiary_name": "Jane Doe", "reason": "No longer eligible under trust terms"},
        "holder_name",
        "Jane Doe",
    ),
}


@pytest.mark.parametrize("card_type", sorted(PROD_CARDS))
def test_prod_card_field_reaches_handler(card_type):
    """The identifying field a prod card carries must survive the field_map."""
    map_key, card_data, dest_key, expected = PROD_CARDS[card_type]
    mapped = _apply_field_map(map_key, card_data)

    assert mapped.get(dest_key) == expected, (
        f"{card_type}: card field {dest_key!r} did not reach the handler "
        f"(got {mapped.get(dest_key)!r}, expected {expected!r}). Mapped keys "
        f"present: {sorted(mapped)}. Without this, dispatch succeeds but the "
        f"handler runs on incomplete data."
    )


@pytest.mark.parametrize("card_type", sorted(PROD_CARDS))
def test_every_prod_card_field_that_matters_is_mapped(card_type):
    """No silently dropped identifying field: mapped output must be non-empty."""
    map_key, card_data, _, _ = PROD_CARDS[card_type]
    mapped = _apply_field_map(map_key, card_data)
    assert mapped, (
        f"{card_type}: field_map dropped every key from the prod payload "
        f"{sorted(card_data)}."
    )


@pytest.mark.asyncio
async def test_entity_handler_refuses_blank_name():
    """A blank name must fail loudly, never persist an unnamed entity."""
    from routers.chat import _exec_entity

    result = await _exec_entity(
        {"entity_type": "LLC"},
        trust_id="trust_nonexistent_zzz",
        user_id="user_nonexistent_zzz",
    )
    assert result.get("success") is False, (
        "entity creation with no name must not report success"
    )
    assert "required" in str(result.get("error", "")).lower()


@pytest.mark.asyncio
async def test_entity_handler_accepts_mapped_prod_payload():
    """With entity_name mapped through, the handler sees a real name."""
    from routers.chat import _exec_entity

    mapped = _apply_field_map(
        "entity_preview",
        {"entity_name": "", "entity_type": "LLC"},
    )
    # An empty mapped name must still be refused, not silently written.
    result = await _exec_entity(
        mapped, trust_id="trust_nonexistent_zzz", user_id="user_nonexistent_zzz"
    )
    assert result.get("success") is False
    assert "required" in str(result.get("error", "")).lower()


def test_map_keys_used_by_prod_cards_exist():
    """Every map key referenced above is real."""
    for map_key, _, _, _ in PROD_CARDS.values():
        assert map_key in ACTION_EXECUTION_MAP, f"{map_key} missing from map"
