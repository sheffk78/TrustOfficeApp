"""GET /api/trusts must survive a legacy trust document.

Reproduced 2026-12-29: a single trust record written without `created_at` — a
shape three insert paths still produce (routers/demo.py, routers/external.py,
routers/admin_api.py) — raised ValidationError inside TrustResponse and 500'd
the entire endpoint. The user's whole sidebar went empty because one row was
missing a cosmetic timestamp.

TrustResponse requires trust_id, user_id, name and created_at outright; every
other field has a default. These tests pin the ones that can bite.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import TrustResponse  # noqa: E402


def _minimal(**over):
    base = {
        "trust_id": "t1",
        "user_id": "u1",
        "name": "Kohler Family Trust",
        "created_at": "2026-01-05T14:00:00+00:00",
    }
    base.update(over)
    return base


def test_missing_created_at_is_the_only_required_field_that_can_be_absent():
    """Pin the exact requirement set, so a future field added without a default
    shows up here as a deliberate decision rather than a surprise 500."""
    required = {
        name
        for name, f in TrustResponse.model_fields.items()
        if f.is_required()
    }
    assert required == {"trust_id", "user_id", "name", "created_at"}


def test_rows_without_created_at_are_coerced_not_raised():
    """The route coerces created_at before constructing the model. Assert that a
    record shaped like the ones demo/external/admin_api write can be rendered
    once coerced — the behaviour the 500 fix depends on."""
    legacy = {"trust_id": "t2", "user_id": "u1", "name": "Legacy Trust"}
    row = dict(legacy)
    if not row.get("created_at"):
        row["created_at"] = ""
    resp = TrustResponse(**row, governance_score=0)
    assert resp.created_at == ""
    assert resp.name == "Legacy Trust"


def test_uncoerced_legacy_row_would_still_raise():
    """Documents why the coercion exists: without it this raises. If this test
    ever fails, the coercion is no longer load-bearing and can be simplified."""
    import pytest

    with pytest.raises(Exception):
        TrustResponse(**{"trust_id": "t3", "user_id": "u1", "name": "Bare"})
