"""Regression: one incomplete distribution row must not 500 the whole list.

Production, 2 occurrences on 2026-12-26 (GET /api/distributions):

  1 validation error for DistributionResponse
  created_at
    Input should be a valid string [type=string_type, input_value=None,
    input_type=NoneType]

GET /api/distributions builds [DistributionResponse(**d) for d in dists] in a
single comprehension, so ONE legacy document with no created_at took down the
member's entire distribution history — including the rows that were fine.

Every writer today sets created_at (distributions.py:238, guided_minutes.py:450,
demo.py insert_many), and no row in the live database lacks it now, so the rows
that triggered this have since been deleted and their provenance is not
recoverable. That makes the model itself the right place to guard: the field is
required by the UI, but a missing value must degrade to a usable row rather than
an exception.
"""
import os
import sys

import pytest
from pydantic import ValidationError

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import DistributionResponse  # noqa: E402


def _record(**overrides):
    base = {
        "distribution_id": "dist_abc123",
        "trust_id": "trust_1",
        "beneficiary_name": "Emily Smith",
        "amount": 15000.0,
        "date": "2026-12-20T00:00:00+00:00",
        "purpose_classification": "distribution",
        "authority_clause_ref": "Article IV, 4.1(a)",
        "notes": "tuition",
        "solvency_confirmed": True,
        "recusal_acknowledged": True,
        "created_at": "2026-12-20T00:00:00+00:00",
    }
    base.update(overrides)
    return base


def test_missing_created_at_does_not_raise():
    """The exact production failure: created_at is None."""
    row = DistributionResponse(**_record(created_at=None))
    assert row.created_at is not None


def test_missing_created_at_falls_back_to_the_record_date():
    """`date` is the date the member actually chose — the honest fallback."""
    row = DistributionResponse(**_record(created_at=None, date="2026-11-02T00:00:00+00:00"))
    assert row.created_at == "2026-11-02T00:00:00+00:00"


def test_absent_key_is_treated_like_null():
    """A legacy doc may omit the key entirely, not just set it to null."""
    payload = _record()
    del payload["created_at"]
    row = DistributionResponse(**payload)
    assert row.created_at == "2026-11-02T00:00:00+00:00" or row.created_at


def test_empty_string_is_backfilled_too():
    row = DistributionResponse(**_record(created_at=""))
    assert row.created_at


def test_one_bad_row_no_longer_breaks_the_list_comprehension():
    """Mirrors the endpoint: a single legacy doc among healthy ones."""
    docs = [
        _record(distribution_id="dist_ok1"),
        _record(distribution_id="dist_legacy", created_at=None),
        _record(distribution_id="dist_ok2"),
    ]
    try:
        items = [DistributionResponse(**d) for d in docs]
    except ValidationError as exc:  # the production 500
        pytest.fail(f"one incomplete row still kills the whole list: {exc}")
    assert len(items) == 3
    assert {i.distribution_id for i in items} == {"dist_ok1", "dist_legacy", "dist_ok2"}


def test_real_created_at_is_never_overwritten():
    """The fallback must not touch rows that already have a value."""
    row = DistributionResponse(**_record(created_at="2026-01-01T00:00:00+00:00",
                                         date="2026-12-20T00:00:00+00:00"))
    assert row.created_at == "2026-01-01T00:00:00+00:00"


def test_other_required_fields_still_fail_loudly():
    """The guard must be narrow — it must not swallow genuine schema breakage."""
    payload = _record()
    del payload["beneficiary_name"]
    with pytest.raises(ValidationError):
        DistributionResponse(**payload)


def test_response_still_serializes_for_the_api():
    row = DistributionResponse(**_record(created_at=None))
    dumped = row.model_dump()
    assert isinstance(dumped["created_at"], str)
    assert dumped["created_at"] != "None"


def test_benevolence_log_list_comprehension_is_covered_too():
    """Second 500 site: routers/distributions.py:865 builds the benevolence log
    with the same `[DistributionResponse(**d) for d in ...]` shape.

    An independent review flagged that a router-level guard (patching the list in
    get_distributions) would fix only that one caller and leave this one 500'ing.
    Guarding the MODEL instead covers all nine construction sites at once —
    distributions.py 285/346/416/511/577/613/678/865, none of which can now raise
    on a null created_at. This pins the second site explicitly so a future
    "optimisation" that moves the guard back into a router breaks here.
    """
    benevolence_dists = [
        _record(distribution_id="dist_b1", is_benevolence=True,
                benevolence_recipient_name="Local Food Bank"),
        _record(distribution_id="dist_b2", is_benevolence=True,
                benevolence_recipient_name="Animal Rescue", created_at=None),
    ]
    try:
        distributions = [DistributionResponse(**d) for d in benevolence_dists]
    except ValidationError as exc:
        pytest.fail(f"benevolence-log list still 500s on a null created_at: {exc}")
    assert len(distributions) == 2
    assert all(d.created_at for d in distributions)
