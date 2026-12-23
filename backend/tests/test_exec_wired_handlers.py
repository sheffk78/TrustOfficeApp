"""
Execution smoke tests for the four newly-wired card types.

Wiring an alias only helps if the target handler actually runs. These drive each
handler directly with data that cannot match a record, so the handler must reach
its clean domain-error branch. A NameError / ImportError / AttributeError inside
the handler surfaces as a raw internal error, which is what these guard against.

Prod context: four cards sat approved-but-failed with "Unknown action type",
and a fifth (beneficiary_update) died with "Internal error: NameError" after its
type resolved fine. Type resolution tests cannot see inside a handler, so this
file closes that gap.
"""
import pytest

from routers.chat import (
    _exec_asset_update,
    _exec_beneficiary_removal,
    _exec_entity,
    _exec_send_certificate,
)

TRUST = "trust_nonexistent_zzz"
USER = "user_nonexistent_zzz"

# An internal failure is any exception class name leaking into the result.
INTERNAL_MARKERS = ("NameError", "ImportError", "AttributeError", "TypeError", "UnboundLocalError")


def _assert_clean(result, label):
    assert isinstance(result, dict), f"{label}: handler must return a dict"
    assert "success" in result, f"{label}: handler must report success/failure"
    err = str(result.get("error", ""))
    for marker in INTERNAL_MARKERS:
        assert marker not in err, (
            f"{label}: handler hit an internal {marker}: {err!r}. The type is "
            f"wired but the handler is broken, so approve would still fail."
        )
    return err


@pytest.mark.asyncio
async def test_asset_update_handler_runs():
    """update_asset_value -> asset_update_preview -> _exec_asset_update."""
    result = await _exec_asset_update(
        {"asset_description": "No Such Asset ZZZ", "estimated_value": 1234},
        trust_id=TRUST,
        user_id=USER,
    )
    err = _assert_clean(result, "asset_update")
    if not result.get("success"):
        assert "asset" in err.lower(), f"expected an asset domain error, got: {err!r}"


@pytest.mark.asyncio
async def test_send_certificate_handler_runs():
    """send_certificate_notice -> certificate_preview -> _exec_send_certificate."""
    result = await _exec_send_certificate(
        {"holder_name": "No Such Person ZZZ", "email": "nobody@example.com"},
        trust_id=TRUST,
        user_id=USER,
    )
    _assert_clean(result, "send_certificate")


@pytest.mark.asyncio
async def test_beneficiary_removal_handler_runs():
    """remove_beneficiary -> beneficiary_removal_preview -> _exec_beneficiary_removal."""
    result = await _exec_beneficiary_removal(
        {"holder_name": "No Such Person ZZZ"},
        trust_id=TRUST,
        user_id=USER,
    )
    _assert_clean(result, "beneficiary_removal")


@pytest.mark.asyncio
async def test_entity_handler_runs():
    """create_entity -> entity_preview -> _exec_entity."""
    result = await _exec_entity(
        {"name": "ZZZ Nonexistent Entity", "entity_type": "LLC"},
        trust_id=TRUST,
        user_id=USER,
    )
    _assert_clean(result, "entity")
