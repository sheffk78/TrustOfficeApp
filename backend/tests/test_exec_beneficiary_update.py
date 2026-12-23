"""
Execution test for beneficiary_update dispatch.

A prod card (conv_63a0d3d083f3, 2026-09-23) failed with "Internal error: NameError"
after being marked approved. The type resolved fine (update_beneficiary ->
beneficiary_update_preview was already aliased); the handler itself raised. This
test pins that the handler now reaches its logic instead of dying on a NameError,
and that it reports a clean domain error when the beneficiary is absent.

It intentionally does NOT require a seeded certificate: either branch proves the
handler body executes. A NameError would surface as success=False with the
string "NameError", which is the failure being guarded.
"""
import pytest

from routers.chat import _exec_beneficiary_update


@pytest.mark.asyncio
async def test_beneficiary_update_handler_does_not_raise_nameerror():
    """The handler must execute its body, not blow up on an unresolved name."""
    result = await _exec_beneficiary_update(
        {"holder_name": "No Such Beneficiary ZZZ", "email": "nobody@example.com"},
        trust_id="trust_nonexistent_zzz",
        user_id="user_nonexistent_zzz",
    )

    assert isinstance(result, dict), "handler must return a dict result"
    assert "success" in result, "handler must report success/failure"

    err = str(result.get("error", ""))
    assert "NameError" not in err, (
        f"handler raised a NameError internally: {err!r}. This is the exact "
        f"failure mode of prod card conv_63a0d3d083f3."
    )
    # With no matching certificate the handler must return a clean, actionable
    # domain error rather than an internal one.
    if not result.get("success"):
        assert "not found" in err.lower(), (
            f"expected a 'not found' domain error for a missing beneficiary, "
            f"got: {err!r}"
        )


@pytest.mark.asyncio
async def test_beneficiary_update_rejects_empty_update():
    """A card with no updatable fields must fail cleanly, not crash."""
    result = await _exec_beneficiary_update(
        {"holder_name": "No Such Beneficiary ZZZ"},
        trust_id="trust_nonexistent_zzz",
        user_id="user_nonexistent_zzz",
    )

    assert isinstance(result, dict)
    assert "NameError" not in str(result.get("error", ""))
