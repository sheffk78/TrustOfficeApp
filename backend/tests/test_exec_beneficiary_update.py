"""
Execution test for beneficiary_update dispatch.

A prod card (conv_63a0d3d083f3, 2026-09-23) failed with "Internal error: NameError"
after being marked approved. The type resolved fine (update_beneficiary ->
beneficiary_update_preview was already aliased); the handler itself raised. This
test pins that the handler now reaches its logic instead of dying on a NameError,
and that it reports a clean domain error when the beneficiary is absent.

It intentionally does NOT require a seeded certificate: either branch proves the
handler body executes. A NameError would surface as an internal error string,
which is the failure being guarded.

DB BINDING (2026-12-23): same leak as test_exec_wired_handlers.py —
tests/test_education_links.py replaces rc.db at module level and never restores
it. Each test binds its own mock db so suite ordering cannot break it.
"""
import pytest

from routers.chat import _exec_beneficiary_update

TRUST = "trust_nonexistent_zzz"
USER = "user_nonexistent_zzz"

INTERNAL_MARKERS = (
    "NameError",
    "ImportError",
    "AttributeError",
    "TypeError",
    "UnboundLocalError",
    "_StubDB",
)


@pytest.fixture(autouse=True)
def bound_db():
    """Give each test a real (in-memory) db, immune to cross-suite leakage."""
    import routers.chat as rc
    from mongomock_motor import AsyncMongoMockClient

    previous = getattr(rc, "db", None)
    rc.db = AsyncMongoMockClient()["trustoffice_test_exec_beneficiary_update"]
    try:
        yield rc.db
    finally:
        rc.db = previous


def _assert_no_internal(error_text, label):
    for marker in INTERNAL_MARKERS:
        assert marker not in str(error_text), (
            f"{label}: handler hit an internal error ({marker}): "
            f"{str(error_text)!r}. This is the exact failure mode of prod card "
            f"conv_63a0d3d083f3."
        )


@pytest.mark.asyncio
async def test_beneficiary_update_handler_does_not_raise_nameerror():
    """The handler must execute its body, not blow up on an unresolved name."""
    result = await _exec_beneficiary_update(
        {"holder_name": "No Such Beneficiary ZZZ", "email": "nobody@example.com"},
        trust_id=TRUST,
        user_id=USER,
    )

    assert isinstance(result, dict), "handler must return a dict result"
    assert "success" in result, "handler must report success/failure"

    err = str(result.get("error", ""))
    _assert_no_internal(err, "beneficiary_update")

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
        trust_id=TRUST,
        user_id=USER,
    )

    assert isinstance(result, dict)
    _assert_no_internal(result.get("error", ""), "beneficiary_update/empty")
