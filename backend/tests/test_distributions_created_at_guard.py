"""Regression: one incomplete distribution row must not 500 the whole list.

Production, 2 occurrences on 2026-12-26 (GET /api/distributions):

  1 validation error for DistributionResponse
  created_at
    Input should be a valid string [type=string_type, input_value=None,
    input_type=NoneType]

GET /api/distributions builds [DistributionResponse(**d) for d in dists] in a
single comprehension, so ONE legacy document with no created_at took down the
member's entire distribution history — including the rows that were fine.

The first version of this fix backfilled created_at from `date`. A pre-deploy
security review BLOCKED it, and was right: in a fiduciary record created_at is the
audit timestamp written once at insert (routers/distributions.py:238), while `date`
is the business date the member chose and can still edit. Copying one onto the other
would put a member-supplied value where an auditor reads a system timestamp — silent
misrepresentation in the one place the product must be exact.

So the contract these tests pin is:
  * a legacy row must not 500 the list                 (the original bug)
  * created_at must NOT be fabricated from `date`      (the review's block)
  * a real created_at must pass through untouched
  * other required fields must still fail loudly
The audit trail compensates by rendering the distribution's business date, which is
a real date, rather than inventing a creation timestamp.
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
    assert row.created_at is None


def test_missing_created_at_is_not_fabricated_from_the_business_date():
    """THE review finding, pinned.

    created_at is an audit timestamp; `date` is member-editable. Deriving the former
    from the latter would make an auditor read a member-supplied date as a system
    record of when the row was created. Absent must stay absent.
    """
    row = DistributionResponse(
        **_record(created_at=None, date="2026-11-02T00:00:00+00:00")
    )
    assert row.created_at is None, (
        "created_at was backfilled from the member-editable `date` — that "
        "misrepresents a fiduciary record's provenance"
    )


def test_absent_key_is_treated_like_null():
    """A legacy doc may omit the key entirely, not just set it to null."""
    payload = _record()
    del payload["created_at"]
    row = DistributionResponse(**payload)
    assert row.created_at is None


def test_empty_string_is_treated_as_absent_not_kept():
    """An empty string must not survive as a fake timestamp."""
    row = DistributionResponse(**_record(created_at=""))
    assert row.created_at is None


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
    """Rows that already have a value must be untouched."""
    row = DistributionResponse(
        **_record(created_at="2026-01-01T00:00:00+00:00",
                  date="2026-12-20T00:00:00+00:00")
    )
    assert row.created_at == "2026-01-01T00:00:00+00:00"


def test_other_required_fields_still_fail_loudly():
    """The guard must be narrow — it must not swallow genuine schema breakage."""
    payload = _record()
    del payload["beneficiary_name"]
    with pytest.raises(ValidationError):
        DistributionResponse(**payload)


def test_response_still_serializes_for_the_api():
    """None must serialize as null, not the string 'None'."""
    dumped = DistributionResponse(**_record(created_at=None)).model_dump()
    assert dumped["created_at"] is None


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
    assert distributions[1].created_at is None
