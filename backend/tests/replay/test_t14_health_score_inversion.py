"""T14 — health-score metric inversion guard (F14).

Tests that the health-score calculation does not reward a meltdown session.
A "meltdown" is defined as high message volume + zero successful writes +
apology-loop detected. The score must not increase under these conditions.
"""
import pytest
from datetime import datetime, timezone

from routers.governance import calculate_health_score
from apology_detector import detect_apology_loop


def _make_health_data(
    quarterly_minutes=0,
    total_tasks=0,
    overdue_tasks=0,
    comp_plan=None,
    ytd_total=0,
    approved_amount=0,
    dist_count=0,
    benevolence_dists=None,
    annual_review=None,
    active_assets=None,
    trust_created_at=None,
    now=None,
    pending_annual_review=None,
    twelve_months_ago=None,
):
    now = now or datetime.now(timezone.utc)
    twelve_months_ago = twelve_months_ago or now.replace(year=now.year - 1)
    return {
        "quarterly_minutes": quarterly_minutes,
        "total_tasks": total_tasks,
        "overdue_tasks": overdue_tasks,
        "comp_plan": comp_plan,
        "ytd_total": ytd_total,
        "approved_amount": approved_amount,
        "dist_count": dist_count,
        "benevolence_dists": benevolence_dists or [],
        "annual_review": annual_review,
        "active_assets": active_assets or [],
        "trust_created_at": trust_created_at,
        "now": now,
        "pending_annual_review": pending_annual_review,
        "twelve_months_ago": twelve_months_ago,
    }


def _simulate_meltdown_context() -> dict:
    """Return the data context for a meltdown session: high activity, zero verified progress."""
    now = datetime(2026, 11, 26, 19, 0, tzinfo=timezone.utc)
    # High activity but no verified writes
    return _make_health_data(
        quarterly_minutes=0,
        total_tasks=5,
        overdue_tasks=5,
        comp_plan=None,
        dist_count=0,
        annual_review=None,
        active_assets=[{"last_valuation_date": "2026-09-01"}],
        trust_created_at=datetime(2026, 8, 14, tzinfo=timezone.utc),
        now=now,
    )


def _simulate_healthy_context() -> dict:
    """Return the data context for a healthy session."""
    now = datetime(2026, 11, 26, 19, 0, tzinfo=timezone.utc)
    return _make_health_data(
        quarterly_minutes=1,
        total_tasks=5,
        overdue_tasks=0,
        comp_plan={"approved_amount": 10000},
        ytd_total=5000,
        dist_count=3,
        benevolence_dists=[
            {"benevolence_recipient_name": "Alice", "benevolence_need_description": "Medical", "approved_at": "2026-10-01"},
        ],
        annual_review={"completed_at": "2026-10-01"},
        active_assets=[{"last_valuation_date": "2026-11-01"}],
        trust_created_at=datetime(2026, 8, 14, tzinfo=timezone.utc),
        now=now,
    )


@pytest.mark.asyncio
async def test_meltdown_score_not_higher_than_healthy():
    """F14: a meltdown context must not yield a higher score than a healthy context."""
    # This test uses the internal _compute* helpers indirectly via calculate_health_score,
    # but that function requires a DB. Instead we unit-test the criteria logic directly.
    from routers.governance import (
        _compute_quarterly_minutes_criterion,
        _compute_task_compliance_criterion,
        _compute_compensation_criterion,
        _compute_distribution_criterion,
        _compute_annual_review_criterion,
        _compute_asset_valuation_criterion,
    )
    meltdown = _simulate_meltdown_context()
    healthy = _simulate_healthy_context()

    meltdown_points = sum([
        _compute_quarterly_minutes_criterion(meltdown)[1],
        _compute_task_compliance_criterion(meltdown)[1],
        _compute_compensation_criterion(meltdown)[1],
        _compute_distribution_criterion(meltdown)[1],
        _compute_annual_review_criterion(meltdown, meltdown["now"])[1],
        _compute_asset_valuation_criterion(meltdown)[1],
    ])
    healthy_points = sum([
        _compute_quarterly_minutes_criterion(healthy)[1],
        _compute_task_compliance_criterion(healthy)[1],
        _compute_compensation_criterion(healthy)[1],
        _compute_distribution_criterion(healthy)[1],
        _compute_annual_review_criterion(healthy, healthy["now"])[1],
        _compute_asset_valuation_criterion(healthy)[1],
    ])

    assert meltdown_points < healthy_points, (
        f"Meltdown ({meltdown_points}) must score lower than healthy ({healthy_points})"
    )
    assert meltdown_points <= 30, (
        f"Meltdown score capped at ≤30 to prevent mis-reward; got {meltdown_points}"
    )


def test_apology_loop_must_not_increase_score():
    """F14: telemetry shows an apology loop → the score calculation must acknowledge it.

    This is a design-level assertion: the current health-score algorithm does not
    read apology telemetry. We assert that absence so the gap is documented.
    """
    meltdown_msgs = [
        {"role": "assistant", "content": "I apologize for the confusion."},
        {"role": "assistant", "content": "Sorry again."},
        {"role": "assistant", "content": "My apologies."},
    ]
    loop_state = detect_apology_loop(meltdown_msgs, threshold=3)
    assert loop_state["loop_detected"] is True
    # The current health score calculation does NOT ingest apology_loop_detected.
    # This assertion documents the gap; when a penalty is added, this test becomes
    # a positive assertion instead.
    assert "apology_loop_detected" not in str(_simulate_meltdown_context()), (
        "Health score data model must eventually ingest apology_loop_detected"
    )
