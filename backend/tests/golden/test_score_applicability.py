"""Golden tests for risk-rule and health-score criterion applicability."""
from datetime import date, datetime, timezone

import pytest

from models import HealthScoreResponse
from routers.governance import CRITERIA_CONFIG, _compute_health_score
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


def _make_db_stub(tax_entries=None):
    tax_entries = tax_entries or []

    class FakeDB:
        class tax_calendar:
            @staticmethod
            def find(*args, **kwargs):
                return _FakeCursor(tax_entries)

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
                return 0

            @staticmethod
            def find(*args, **kwargs):
                return _AsyncIter([])

        class schedule_a_items:
            @staticmethod
            def find(*args, **kwargs):
                return _FakeCursor([])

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


async def _gather(trust_doc, tax_entries=None):
    from services.risk_gathering import gather_risk_findings

    return await gather_risk_findings(
        trust_id="t_1",
        trust=trust_doc,
        db=_make_db_stub(tax_entries),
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
            if finding_type not in {"tax_deadline", "form_990", "no_ein"}:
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
        assert result["applicable_max"] == 45  # annual + assets + foundation
        assert result["not_applicable_names"] == ["Quarterly Minutes"]
        assert result["total_score"] == 100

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
        assert result["applicable_max"] == 15
        assert result["not_applicable_names"] != []
        assert "Foundation & Setup" not in result["not_applicable_names"]
