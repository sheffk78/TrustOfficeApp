"""Applicability rules for risk findings and health-score criteria.

Applicability answers whether a rule should be evaluated for a trust at all.
It is deliberately separate from finding severity and from criterion no_data:
an inapplicable rule is absent, not a zero-score or an unresolved action.
"""
from typing import Callable, Dict, List

from utils.tax_calendar_math import is_tax_exempt


TrustPredicate = Callable[[dict], bool]


def _always_applicable(trust: dict) -> bool:
    return True


def _tax_deadline_applicable(trust: dict) -> bool:
    return not is_tax_exempt(trust)


def _form_990_applicable(trust: dict) -> bool:
    return (trust.get("tax_status") or "private").lower() == "501c3"


def _foundation_min_distribution_applicable(trust: dict) -> bool:
    """Private-foundation minimum-distribution rule (IRC 4942, 5% rule).

    The Trust schema has no dedicated private-foundation flag (no
    `private_foundation` / `trust_structure` field — see models.py), so the
    private-foundation classification is keyed on tax_status "501c3". 508
    (church) and "private" trusts are never subject to the 5% rule and must
    never see this finding.
    """
    return (trust.get("tax_status") or "private").lower() == "501c3"


def _no_ein_applicable(trust: dict) -> bool:
    # A revocable living grantor trust has no independent EIN obligation.
    return not is_tax_exempt(trust) and trust.get("trust_type") != "revocable"


# Every finding emitted by services.risk_gathering has an explicit entry.
# Keeping the pass-through rules here makes this registry the complete
# applicability contract rather than a partial list of special cases.
RULE_APPLICABILITY: Dict[str, TrustPredicate] = {
    "tax_deadline": _tax_deadline_applicable,
    "form_990": _form_990_applicable,
    "foundation_min_distribution": _foundation_min_distribution_applicable,
    "no_ein": _no_ein_applicable,
    "utc_gap": _always_applicable,
    "notice_required": _always_applicable,
    "no_state": _always_applicable,
    "pending_actions": _always_applicable,
    "missing_document": _always_applicable,
    "uninvested_assets": _always_applicable,
    "no_securities_advisory": _always_applicable,
    "cash_heavy_portfolio": _always_applicable,
    "investment_decline": _always_applicable,
    "separation_alert": _always_applicable,
    "no_benevolence_policy": _always_applicable,
    "policy_not_published": _always_applicable,
    "records_without_policy": _always_applicable,
}


def rule_not_applicable(finding_type: str, trust: dict) -> bool:
    """Public predicate form for generators that skip work before emitting."""
    return not RULE_APPLICABILITY.get(finding_type, _always_applicable)(trust)


def apply_matrix(findings: List[dict], trust: dict) -> List[dict]:
    """Return only findings applicable to this trust, preserving their order.

    Unknown finding types pass through by default so adding a generator never
    silently hides a new risk. Each new type should still be registered above.
    """
    return [
        finding for finding in findings
        if RULE_APPLICABILITY.get(finding.get("type") or "", _always_applicable)(trust)
    ]


def criterion_not_applicable(name: str, trust: dict) -> bool:
    """Whether a health-score criterion is outside the trust's scope.

    All nine current criteria remain applicable. Foundation & Setup is the
    explicit invariant that keeps the score denominator non-zero. Future
    criterion predicates belong here rather than being encoded as no_data.
    """
    if name == "Foundation & Setup":
        return False
    return False
