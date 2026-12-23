"""
Regression: card types that fell through to "Unknown action type" in prod.

Evidence: 9 prod action cards (June-Sep 2026) were marked confirmation_status
"approved" while execution_result.success was false. Four of them failed solely
because the AI emitted a natural action name instead of the *_preview type the
execution map keys on, so dispatch never reached a handler.

This test asserts the RESOLUTION, not the table's literal text: it recovers the
TYPE_ALIASES table from _execute_approved_action's own source, applies the same
alias-then-lookup the function performs, and requires a real mapping with a
usable endpoint_type. A grep of a table that dispatch never consults would pass
and prove nothing.

Verified to bite: removing the four added aliases makes the first test fail.
"""
import inspect
import re

import pytest


# Card types observed in prod that died with "Unknown action type".
PROD_FAILED_CARD_TYPES = [
    "update_asset_value",
    "send_certificate_notice",
    "remove_beneficiary",
    "create_entity",
]

# Types that already worked. Guarded so a future table edit cannot break them.
ALREADY_WORKING = [
    "log_minutes",
    "log_minutes_preview",
    "contribute_asset",
    "update_beneficiary",
    "add_asset",
    "task_preview",
    "create_beneficiary_preview",
    "remove_beneficiary_preview",
]

_ALIAS_BLOCK = re.compile(r"TYPE_ALIASES\s*=\s*\{(.*?)\n    \}", re.S)
_PAIR = re.compile(r'"([a-z0-9_]+)"\s*:\s*"([a-z0-9_]+)"')


def _alias_table() -> dict:
    """Recover the TYPE_ALIASES dict from the function that actually uses it."""
    from routers import chat as chat_mod

    src = inspect.getsource(chat_mod._execute_approved_action)
    block = _ALIAS_BLOCK.search(src)
    assert block is not None, (
        "TYPE_ALIASES dict not found inside _execute_approved_action. If the "
        "resolution moved, update this test rather than deleting it."
    )
    return dict(_PAIR.findall(block.group(1)))


@pytest.fixture(scope="module")
def execution_map():
    from routers.chat import ACTION_EXECUTION_MAP

    assert ACTION_EXECUTION_MAP, "ACTION_EXECUTION_MAP must not be empty"
    return ACTION_EXECUTION_MAP


def _resolve(card_type: str, aliases: dict, execution_map: dict):
    """Same two steps _execute_approved_action performs: alias once, then look up."""
    return execution_map.get(aliases.get(card_type, card_type))


@pytest.mark.parametrize("card_type", PROD_FAILED_CARD_TYPES)
def test_prod_failed_card_types_now_reach_a_handler(card_type, execution_map):
    """Each prod-failed type must dispatch instead of falling through."""
    aliases = _alias_table()
    target = aliases.get(card_type)
    assert target is not None, (
        f"{card_type!r} has no alias and is not itself an execution-map key, so "
        f"approve fails with 'Unknown action type: {card_type}'. That is the "
        f"exact prod failure this test guards."
    )
    assert target in execution_map, (
        f"alias {card_type!r} -> {target!r}, but {target!r} is not in "
        f"ACTION_EXECUTION_MAP, so dispatch would still fail."
    )

    mapping = execution_map[target]
    assert mapping.get("endpoint_type"), (
        f"{target!r} has no endpoint_type, so no handler can be selected."
    )
    assert mapping.get("field_map") is not None, (
        f"{target!r} has no field_map, so card data cannot be mapped."
    )


@pytest.mark.parametrize("card_type", ALREADY_WORKING)
def test_historical_card_types_still_resolve(card_type, execution_map):
    """The paths that already worked must keep working."""
    aliases = _alias_table()
    resolved = aliases.get(card_type, card_type)
    assert resolved in execution_map, (
        f"{card_type!r} resolves to {resolved!r}, which is not dispatchable."
    )


def test_no_alias_points_at_a_missing_map_key(execution_map):
    """Whole-table invariant: no alias may point at a key the map lacks."""
    aliases = _alias_table()
    dangling = {
        alias: target
        for alias, target in aliases.items()
        if target not in execution_map
    }
    assert not dangling, (
        f"These aliases point at keys absent from ACTION_EXECUTION_MAP and "
        f"would fail at approve time: {dangling}"
    )


def test_every_prod_failed_type_is_covered_by_this_guard():
    """If prod grows a new unmapped type, this list is where to add it.

    Keeps the known-bad set explicit rather than silently shrinking.
    """
    assert len(PROD_FAILED_CARD_TYPES) == 4
    assert len(set(PROD_FAILED_CARD_TYPES)) == 4
