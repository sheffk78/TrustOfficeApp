"""distribution_simulation.py — read-only preview of proposed distributions.

Wave 3 (2026-12-04): trustees must be able to PREVIEW consequences before
committing. This module is pure calculation — no writes.
"""
from datetime import datetime, timezone
from typing import Any, Optional


async def simulate_distribution(
    db,
    trust_id: str,
    user_id: str,
    beneficiary_name: str,
    amount: float,
    purpose: str = "other",
) -> dict[str, Any]:
    """
    Calculate the consequences of a proposed distribution without writing it.

    Returns:
        - remaining_schedule_a_value
        - beneficiary_unit_impact (current units vs post-distribution %)
        - solvency_flag (True if trust still solvent after distribution)
        - current_cash_on_hand (approximated from liquid assets)
        - proposed_amount
        - trust_total_value
    """
    # 1. Schedule A total
    schedule_items = await db.schedule_a_items.find(
        {"trust_id": trust_id, "user_id": user_id, "status": {"$ne": "deleted"}},
        {"_id": 0, "approximate_value": 1, "category": 1},
    ).to_list(None)

    total_value = 0.0
    liquid_value = 0.0
    for item in schedule_items:
        val = item.get("approximate_value") or 0
        total_value += float(val)
        cat = str(item.get("category", "")).lower()
        if cat in ("cash", "bank_account", "money_market", "checking", "savings"):
            liquid_value += float(val)

    # 2. Pending/approved distributions sum
    pending_dists = await db.distribution_records.find(
        {
            "trust_id": trust_id,
            "user_id": user_id,
            "status": {"$in": ["review", "pending", "approved"]},
        },
        {"_id": 0, "amount": 1},
    ).to_list(None)
    committed = sum(float(d.get("amount", 0)) for d in pending_dists)

    # 3. Beneficiary units
    certs = await db.trust_unit_certificates.find(
        {"trust_id": trust_id, "user_id": user_id, "status": "active"},
        {"_id": 0, "holder_name": 1, "units": 1},
    ).to_list(None)
    total_units = sum(float(c.get("units", 0)) for c in certs)
    b_current = next(
        (c for c in certs if str(c.get("holder_name", "")).lower() == beneficiary_name.lower()),
        None,
    )
    b_units = float(b_current.get("units", 0)) if b_current else 0.0

    # 4. Post-distribution calculations
    remaining_total = total_value - amount
    remaining_liquid = liquid_value - committed - amount
    solvency_flag = remaining_liquid >= 0 and remaining_total >= 0

    # 5. Prepare before/after shaped response for DistributionSimulationCard
    before_solvency = (liquid_value - committed) >= 0 and total_value >= 0
    after_solvency = solvency_flag

    before_units = 0.0
    current_percentage = 0.0
    unit_impact = {}
    if total_units > 0 and b_current:
        before_units = b_units
        current_percentage = round((b_units / total_units) * 100, 2)
        unit_impact = {
            "beneficiary_name": beneficiary_name,
            "current_units": b_units,
            "total_units": total_units,
            "current_percentage": current_percentage,
            "distribution_as_pct_of_total": round((amount / total_value) * 100, 2) if total_value else 0,
        }
    else:
        unit_impact = {
            "beneficiary_name": beneficiary_name,
            "note": "No active unit certificate found for this beneficiary.",
            "distribution_as_pct_of_total": round((amount / total_value) * 100, 2) if total_value else 0,
        }

    return {
        "success": True,
        "endpoint": "distribution_simulation",
        "verified": True,
        "verification_readonly": True,
        "simulation": True,
        "proposed_amount": round(amount, 2),
        "purpose": purpose,
        "proposed_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "before": {
            "schedule_a_value": round(total_value, 2),
            "beneficiary_units": before_units,
            "solvency_status": "Solvent" if before_solvency else "Insolvent",
        },
        "after": {
            "schedule_a_value": round(remaining_total, 2),
            "beneficiary_units": before_units,  # units don't change on distribution
            "solvency_status": "Solvent" if after_solvency else "Insolvent",
        },
        # Keep underlying data for debugging / richer displays
        "trust_total_value": round(total_value, 2),
        "current_cash_on_hand": round(liquid_value - committed, 2),
        "committed_pending_distributions": round(committed, 2),
        "remaining_schedule_a_value": round(remaining_total, 2),
        "remaining_liquid_after": round(remaining_liquid, 2),
        "solvency_flag": solvency_flag,
        "solvency_concern": not solvency_flag,
        "beneficiary_unit_impact": unit_impact,
    }
