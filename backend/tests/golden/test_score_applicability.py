"""Golden tests for risk-rule and health-score criterion applicability."""
from datetime import date, datetime, timezone

import pytest

from models import HealthScoreResponse
from routers.governance import CRITERIA_CONFIG, TOTAL_MAX_POINTS, _compute_health_score
from utils.score_applicability import (
    RULE_APPLICABILITY,
    apply_matrix,
    criterion_not_applicable,
)
from utils.tax_calendar_math import _generate_entries

pytestmark = [pytest.mark.golden]


class _AsyncIter:
    def __init__(self, items):
        self._items = iter(items)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._items)
        except StopIteration:
            raise StopAsyncIteration


class _FakeCursor:
    def __init__(self, items):
        self._items = items

    def sort(self, *args, **kwargs):
        return self

    async def to_list(self, limit):
        return list(self._items)


def _matches(doc: dict, query: dict) -> bool:
    """Minimal Mongo query matcher for the stub (equality + $gte / $ne)."""
    for field, condition in (query or {}).items():
        value = doc.get(field)
        if isinstance(condition, dict):
            for op, operand in condition.items():
                if op == "$gte":
                    if value is None or value < operand:
                        return False
                elif op == "$ne":
                    if value == operand:
                        return False
                elif op == "$exists":
                    if (field in doc) != bool(operand):
                        return False
                elif op == "$nin":
                    if value in operand:
                        return False
                else:
                    return False
        elif value != condition:
            return False
    return True


def _make_db_stub(tax_entries=None, distribution_records=None,
                  investments=None, schedule_a_items=None):
    tax_entries = tax_entries or []
    distribution_records = distribution_records or []
    investments = investments or []
    schedule_a_items = schedule_a_items or []

    class FakeDB:
        class tax_calendar:
            @staticmethod
            def find(*args, **kwargs):
                return _FakeCursor(tax_entries)

        class distribution_records:
            @staticmethod
            def find(query=None, *args, **kwargs):
                matched = [d for d in distribution_records if _matches(d, query or {})]
                return _FakeCursor(matched)

        class state_compliance_profiles:
            @staticmethod
            async def find_one(*args, **kwargs):
                return None

        class trust_state_compliance:
            @staticmethod
            async def find_one(*args, **kwargs):
                return None

        class communications:
            @staticmethod
            def find(*args, **kwargs):
                return _FakeCursor([])

        class vault_documents:
            @staticmethod
            def find(*args, **kwargs):
                return _AsyncIter([])

        class investments:
            @staticmethod
            async def count_documents(*args, **kwargs):
                return len(investments)

            @staticmethod
            def find(*args, **kwargs):
                return _AsyncIter(investments)

        class schedule_a_items:
            @staticmethod
            def find(*args, **kwargs):
                return _FakeCursor(schedule_a_items)

        class separation_alerts:
            @staticmethod
            async def count_documents(*args, **kwargs):
                return 0

        class benevolence_policies:
            @staticmethod
            async def find_one(*args, **kwargs):
                return {"current_version_status": "published"}

        class benevolence_records:
            @staticmethod
            async def count_documents(*args, **kwargs):
                return 0

    return FakeDB()


async def _gather(trust_doc, tax_entries=None, distribution_records=None,
                   investments=None, schedule_a_items=None):
    from services.risk_gathering import gather_risk_findings

    return await gather_risk_findings(
        trust_id="t_1",
        trust=trust_doc,
        db=_make_db_stub(tax_entries, distribution_records, investments, schedule_a_items),
        today=date(2026, 6, 15),
        include_separation_alerts=False,
        include_upcoming_tax=True,
    )


def _finding(finding_type):
    return {
        "type": finding_type,
        "severity": "high",
        "module": "tax_calendar",
        "title": finding_type,
        "detail": "",
        "action": "",
        "deeplink": "/tax-calendar",
    }


def _score_data(**overrides):
    data = {
        "now": datetime(2026, 9, 16, tzinfo=timezone.utc),
        "quarterly_minutes": 2,
        "total_tasks": 0,
        "overdue_tasks": 0,
        "comp_plan": None,
        "ytd_total": 0,
        "approved_amount": 0,
        "dist_count": 0,
        "benevolence_dists": [],
        "annual_review": {"task_id": "annual_1"},
        "pending_annual_review": None,
        "trust_created_at": "2025-01-01T00:00:00+00:00",
        "active_assets": [{"last_valued_date": "2026-06-01T00:00:00+00:00"}],
        "twelve_months_ago": datetime(2025, 9, 16, tzinfo=timezone.utc),
        "total_txns": 0,
        "classified_txns": 0,
        "active_alert_count": 0,
        "risk_findings": [],
        "onboarding_state_raw": {},
        "benevolence_enabled": False,
        "tax_status": "private",
    }
    data.update(overrides)
    return data


class TestRuleApplicability:
    @pytest.mark.parametrize("tax_status", ["508", "501c3"])
    async def test_exempt_tax_deadlines_suppressed_at_generation_and_matrix(self, tax_status):
        trust = {"tax_status": tax_status}
        overdue = [{
            "due_date": "2026-06-01",
            "description": "Form 1041",
            "deadline_type": "federal_1041",
        }]
        findings = await _gather(trust, overdue)
        assert not any(f["type"] == "tax_deadline" for f in findings)
        assert not any(f["type"] == "tax_deadline" for f in apply_matrix([_finding("tax_deadline")], trust))

    async def test_benevolence_exemption_suppresses_tax_deadlines_too(self):
        trust = {"benevolence_enabled": True}
        findings = await _gather(trust, [{"due_date": "2026-06-01", "description": "Form 1041"}])
        assert not any(f["type"] == "tax_deadline" for f in findings)
        assert apply_matrix([_finding("tax_deadline")], trust) == []

    async def test_private_trust_tax_findings_unchanged(self):
        trust = {"tax_status": "private"}
        findings = await _gather(trust, [{"due_date": "2026-06-01", "description": "Form 1041"}])
        tax_findings = [f for f in findings if f["type"] == "tax_deadline"]
        assert len(tax_findings) == 1
        assert apply_matrix(tax_findings, trust) == tax_findings
        assert any(f["type"] == "no_ein" for f in findings)

    @pytest.mark.parametrize("tax_status,expected", [
        ("501c3", True),
        ("508", False),
        ("private", False),
    ])
    def test_form_990_only_applies_to_501c3(self, tax_status, expected):
        trust = {"trust_id": "t_1", "tax_status": tax_status}
        generated = [e for e in _generate_entries(trust, 2026) if e["deadline_type"] == "form_990"]
        filtered = apply_matrix([_finding("form_990")], trust)
        assert bool(generated) is expected
        assert bool(filtered) is expected

    @pytest.mark.parametrize("trust", [
        {"tax_status": "508", "trust_type": "revocable"},
        {"tax_status": "501c3", "trust_type": "revocable"},
        {"benevolence_enabled": True, "trust_type": "revocable"},
        {"tax_status": "private", "trust_type": "revocable"},
    ])
    async def test_revocable_or_exempt_no_ein_suppressed(self, trust):
        findings = await _gather(trust)
        assert not any(f["type"] == "no_ein" for f in findings)
        assert apply_matrix([_finding("no_ein")], trust) == []

    async def test_irrevocable_private_still_requires_ein(self):
        trust = {"tax_status": "private", "trust_type": "irrevocable"}
        findings = await _gather(trust)
        assert any(f["type"] == "no_ein" for f in findings)

    def test_all_existing_non_special_rules_default_to_applicable(self):
        for finding_type, predicate in RULE_APPLICABILITY.items():
            if finding_type not in {"tax_deadline", "form_990", "no_ein",
                                    "foundation_min_distribution"}:
                assert predicate({"tax_status": "private"}) is True, finding_type


class TestCriterionApplicability:
    def test_all_current_criteria_remain_applicable(self):
        for name in CRITERIA_CONFIG:
            assert criterion_not_applicable(name, {}) is False
        result = _compute_health_score(_score_data())
        assert all(c.not_applicable is False for c in result["criteria"])
        assert result["not_applicable_names"] == []

    def test_denominator_excludes_not_applicable_criteria(self, monkeypatch):
        # Exercise the scoring contract with a future applicability axis without
        # asserting an invented product exemption for any current criterion.
        monkeypatch.setattr(
            "routers.governance.criterion_not_applicable",
            lambda name, trust: name == "Quarterly Minutes",
        )
        result = _compute_health_score(_score_data())
        quarterly = next(c for c in result["criteria"] if c.name == "Quarterly Minutes")
        assert quarterly.not_applicable is True
        assert quarterly.no_data is False
        assert result["applicable_max"] == 25  # annual 10 + assets 10 + foundation 5
        assert result["not_applicable_names"] == ["Quarterly Minutes"]
        # A not_applicable criterion is excluded from BOTH sides of the ratio:
        # its points do not count toward base_score either. Otherwise the
        # trust would collect credit for a rule it is never asked about.
        assert result["base_score"] == 20  # annual 10 + assets 10 + foundation 0
        assert result["scaled_base"] == 80  # 20 / 25

    def test_not_applicable_criterion_points_do_not_count_toward_score(self, monkeypatch):
        """Wave-3 fix: the wave-2 contract excluded a not_applicable criterion
        from the denominator but still counted its points in base_score, which
        inflated the score (and could push it above 100). Excluded from both.
        """
        baseline = _compute_health_score(_score_data())
        monkeypatch.setattr(
            "routers.governance.criterion_not_applicable",
            lambda name, trust: name == "Quarterly Minutes",
        )
        excluded = _compute_health_score(_score_data())
        # Quarterly Minutes earned 15 points in the baseline. With the rule out
        # of scope, those points must not survive in the score.
        assert baseline["base_score"] - excluded["base_score"] == 15
        assert excluded["total_score"] < baseline["total_score"]
        assert excluded["total_score"] <= 100

    def test_not_applicable_names_serialize_in_response_model(self):
        result = _compute_health_score(_score_data())
        response = HealthScoreResponse(
            trust_id="t_1",
            total_score=result["total_score"],
            color=result["color"].value,
            base_score=result["base_score"],
            applicable_max=result["applicable_max"],
            scaled_base=result["scaled_base"],
            criteria=[c.model_dump() for c in result["criteria"]],
            not_applicable_names=["Quarterly Minutes"],
            calculated_at=result["now"].isoformat(),
        ).model_dump()
        assert response["not_applicable_names"] == ["Quarterly Minutes"]
        assert all("not_applicable" in criterion for criterion in response["criteria"])

    def test_foundation_guarantees_nonzero_denominator(self, monkeypatch):
        monkeypatch.setattr(
            "routers.governance.criterion_not_applicable",
            lambda name, trust: name != "Foundation & Setup",
        )
        result = _compute_health_score(_score_data())
        assert result["applicable_max"] == 5
        assert result["not_applicable_names"] != []
        assert "Foundation & Setup" not in result["not_applicable_names"]


class TestPointScale:
    """Wave-3 point scale (council seat 2 §b).

    The nine criterion weights now total exactly 100 so max_points maps 1:1
    to the displayed 0-100 score with no scaling distortion, and ongoing
    governance disciplines outweigh one-time setup artifacts.
    """

    def test_criteria_weights_total_100(self):
        assert TOTAL_MAX_POINTS == 100
        assert sum(c["max_points"] for c in CRITERIA_CONFIG.values()) == 100

    def test_ongoing_disciplines_outweigh_one_time_setup(self):
        weights = {name: cfg["max_points"] for name, cfg in CRITERIA_CONFIG.items()}
        # Ongoing governance disciplines carry the most weight.
        assert weights["Quarterly Minutes"] == 15
        assert weights["Task Compliance"] == 15
        assert weights["Separation Alert Health"] == 15
        # Foundation & Setup is a one-time onboarding checklist — it must not
        # be worth the same as an ongoing quarterly discipline.
        assert weights["Foundation & Setup"] == 5
        assert weights["Foundation & Setup"] < weights["Quarterly Minutes"]

    def test_weight_map_matches_council_target_scale(self):
        weights = {name: cfg["max_points"] for name, cfg in CRITERIA_CONFIG.items()}
        assert weights == {
            "Quarterly Minutes": 15,
            "Task Compliance": 15,
            "Compensation Alignment": 10,
            "Distribution Documentation": 10,
            "Annual Review": 10,
            "Asset Valuation Freshness": 10,
            "Transaction Classification": 10,
            "Separation Alert Health": 15,
            "Foundation & Setup": 5,
        }


class TestFoundationMinDistribution:
    """Private-foundation minimum-distribution finding (IRC 4942, 5% rule).

    Keyed on tax_status "501c3" because the Trust schema has no dedicated
    private-foundation field (verified: no `private_foundation`,
    `trust_structure`, or `foreign_jurisdiction` in models.py). 508 and
    private trusts must never see this finding.
    """

    def test_registered_in_rule_applicability(self):
        assert "foundation_min_distribution" in RULE_APPLICABILITY

    @pytest.mark.parametrize("tax_status,expected", [
        ("501c3", True),
        ("508", False),
        ("private", False),
        (None, False),
    ])
    def test_applicable_only_to_501c3(self, tax_status, expected):
        trust = {"trust_id": "t_1", "tax_status": tax_status}
        assert RULE_APPLICABILITY["foundation_min_distribution"](trust) is expected
        assert bool(apply_matrix([_finding("foundation_min_distribution")], trust)) is expected

    async def test_501c3_with_no_assets_fires_no_finding(self):
        """No tracked investment assets -> no base to measure against."""
        findings = await _gather({"tax_status": "501c3"})
        assert not any(f["type"] == "foundation_min_distribution" for f in findings)

    async def test_508_never_sees_the_finding(self):
        """508 churches are never subject to the 5% rule."""
        trust = {"tax_status": "508"}
        findings = await _gather(trust)
        assert not any(f["type"] == "foundation_min_distribution" for f in findings)

    async def test_private_trust_never_sees_the_finding(self):
        trust = {"tax_status": "private"}
        findings = await _gather(trust)
        assert not any(f["type"] == "foundation_min_distribution" for f in findings)

    async def test_zero_asset_base_fires_no_finding(self):
        """Net investment assets of zero -> nothing to distribute 5% of."""
        findings = await _gather({"tax_status": "501c3"})
        assert not any(f["type"] == "foundation_min_distribution" for f in findings)

    async def test_501c3_below_five_percent_fires_high_finding(self):
        """$1,000,000 in tracked investment assets, $0 distributed ->
        5% = $50,000 required -> High finding."""
        findings = await _gather(
            {"tax_status": "501c3"},
            investments=[{
                "trust_id": "t_1", "is_active": True,
                "asset_name": "Brokerage", "current_value": 1_000_000,
                "cost_basis": 1_000_000,
            }],
        )
        finding = next(f for f in findings if f["type"] == "foundation_min_distribution")
        assert finding["severity"] == "high"
        assert finding["module"] == "distributions"
        assert finding["deeplink"] == "/distributions"
        assert "$50,000" in finding["detail"]
        assert "5%" in finding["detail"]

    async def test_501c3_at_or_above_five_percent_fires_no_finding(self):
        """$1,000,000 assets with $50,000 charitable distributions meets the
        5% minimum -> no finding."""
        findings = await _gather(
            {"tax_status": "501c3"},
            investments=[{
                "trust_id": "t_1", "is_active": True,
                "asset_name": "Brokerage", "current_value": 1_000_000,
                "cost_basis": 1_000_000,
            }],
            distribution_records=[{
                "trust_id": "t_1", "amount": 50_000, "date": "2026-03-01",
                "is_benevolence": True, "status": "approved",
            }],
        )
        assert not any(f["type"] == "foundation_min_distribution" for f in findings)

    async def test_non_charitable_distributions_do_not_count(self):
        """Only charitable (is_benevolence) distributions count toward the
        4942 minimum — a beneficiary distribution is not a qualifying
        distribution."""
        findings = await _gather(
            {"tax_status": "501c3"},
            investments=[{
                "trust_id": "t_1", "is_active": True,
                "asset_name": "Brokerage", "current_value": 1_000_000,
                "cost_basis": 1_000_000,
            }],
            distribution_records=[{
                "trust_id": "t_1", "amount": 50_000, "date": "2026-03-01",
                "is_benevolence": False, "status": "approved",
            }],
        )
        finding = next(f for f in findings if f["type"] == "foundation_min_distribution")
        assert finding["severity"] == "high"

    async def test_schedule_a_cash_counts_toward_investment_assets(self):
        """Schedule A financial_accounts value is part of the investment base."""
        findings = await _gather(
            {"tax_status": "501c3"},
            schedule_a_items=[{
                "trust_id": "t_1", "status": "active",
                "category": "financial_accounts", "approximate_value": 400_000,
            }],
        )
        finding = next(f for f in findings if f["type"] == "foundation_min_distribution")
        # 5% of $400,000 = $20,000
        assert "$20,000" in finding["detail"]

    async def test_declined_distributions_excluded(self):
        """A declined distribution is not a distribution."""
        findings = await _gather(
            {"tax_status": "501c3"},
            investments=[{
                "trust_id": "t_1", "is_active": True,
                "asset_name": "Brokerage", "current_value": 1_000_000,
                "cost_basis": 1_000_000,
            }],
            distribution_records=[{
                "trust_id": "t_1", "amount": 50_000, "date": "2026-03-01",
                "is_benevolence": True, "status": "declined",
            }],
        )
        finding = next(f for f in findings if f["type"] == "foundation_min_distribution")
        assert finding["severity"] == "high"

    async def test_distributions_outside_current_tax_year_excluded(self):
        """A prior-year distribution does not satisfy the current year's
        minimum."""
        findings = await _gather(
            {"tax_status": "501c3"},
            investments=[{
                "trust_id": "t_1", "is_active": True,
                "asset_name": "Brokerage", "current_value": 1_000_000,
                "cost_basis": 1_000_000,
            }],
            distribution_records=[{
                "trust_id": "t_1", "amount": 50_000, "date": "2025-03-01",
                "is_benevolence": True, "status": "approved",
            }],
        )
        finding = next(f for f in findings if f["type"] == "foundation_min_distribution")
        assert finding["severity"] == "high"

    async def test_501c3_assets_without_finding_still_pass_through_matrix(self):
        """A 501c3 trust with a shortfall keeps the finding through the
        applicability matrix (it is in scope for this trust)."""
        findings = await _gather(
            {"tax_status": "501c3"},
            investments=[{
                "trust_id": "t_1", "is_active": True,
                "asset_name": "Brokerage", "current_value": 1_000_000,
                "cost_basis": 1_000_000,
            }],
        )
        kept = apply_matrix(findings, {"tax_status": "501c3"})
        assert any(f["type"] == "foundation_min_distribution" for f in kept)

    def test_fiscal_year_trust_uses_fiscal_tax_year_window(self):
        """A fiscal-year trust's distribution window starts after its
        configured year end, not January 1."""
        from services.risk_gathering import _current_tax_year_start
        trust = {
            "is_fiscal_year": True,
            "tax_year_end_month": 6,
            "tax_year_end_day": 30,
        }
        # Mid-July 2026 -> the fiscal year that ended 2026-06-30 is current.
        assert _current_tax_year_start(trust, date(2026, 7, 15)) == date(2026, 7, 1)
        # Early January 2026 -> still inside the FY that ends 2026-06-30.
        assert _current_tax_year_start(trust, date(2026, 1, 15)) == date(2025, 7, 1)

    def test_calendar_year_trust_starts_january_first(self):
        from services.risk_gathering import _current_tax_year_start
        assert _current_tax_year_start({}, date(2026, 6, 15)) == date(2026, 1, 1)
