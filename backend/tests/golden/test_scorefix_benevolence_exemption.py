"""Golden test: benevolence/tax-exempt exemption parity between calendar and scoring.
Backlog #51 — interim fix. Ensures trusts with tax_status=508/501c3 but no
benevolence_enabled flag are NOT penalized with missing-document / no-ein findings.
Run: env -u PYTHONPATH .venv/bin/python -m pytest backend/tests/golden -q
"""
import pytest
from datetime import date

pytestmark = [pytest.mark.golden]


class _AsyncIter:
    """Wrap a sync iterable into an async iterator."""
    def __init__(self, items):
        self._items = list(items)
        self._idx = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._idx >= len(self._items):
            raise StopAsyncIteration
        item = self._items[self._idx]
        self._idx += 1
        return item


class _FakeCursor:
    def __init__(self, items):
        self._items = items
    def sort(self, *a, **k):
        return self
    async def to_list(self, n):
        return list(self._items)


def _make_db_stub(tax_entries=None, vault_docs=None):
    """Return a minimal async DB stub that gather_risk_findings accepts."""
    if tax_entries is None:
        tax_entries = []
    if vault_docs is None:
        vault_docs = []

    class FakeDB:
        class tax_calendar:
            @staticmethod
            def find(*a, **k):
                return _FakeCursor(tax_entries)
        class state_compliance_profiles:
            @staticmethod
            async def find_one(*a, **k):
                return None
        class trust_state_compliance:
            @staticmethod
            async def find_one(*a, **k):
                return None
        class communications:
            @staticmethod
            def find(*a, **k):
                return _FakeCursor([])
        class vault_documents:
            @staticmethod
            def find(*a, **k):
                return _AsyncIter(vault_docs)
        class investments:
            @staticmethod
            async def count_documents(*a, **k):
                return 0
            @staticmethod
            def find(*a, **k):
                return _AsyncIter([])
        class schedule_a_items:
            @staticmethod
            def find(*a, **k):
                return _FakeCursor([])
        class benevolence_policies:
            @staticmethod
            async def find_one(*a, **k):
                return None

    return FakeDB()


async def _gather(trust_doc):
    from services.risk_gathering import gather_risk_findings
    db = _make_db_stub()
    findings = await gather_risk_findings(
        trust_id="t_1",
        trust=trust_doc,
        db=db,
        today=date(2026, 6, 15),
        include_separation_alerts=False,
        include_upcoming_tax=False,
    )
    return findings


def _has_missing_tax_return(findings):
    return any(
        f["type"] == "missing_document" and "Tax Return" in f.get("title", "")
        for f in findings
    )


def _has_no_ein(findings):
    return any(f["type"] == "no_ein" for f in findings)


def _has_any_tax_calendar(findings):
    return any(f.get("module") == "tax_calendar" for f in findings)


class TestScorefixBenevolenceExemption:
    async def test_508_no_flag_no_tax_return_penalty(self):
        """a) tax_status=508 but benevolence_enabled absent → NO tax_return penalty."""
        findings = await _gather({"tax_status": "508"})
        assert not _has_missing_tax_return(findings), findings
        assert not _has_no_ein(findings), findings
        assert not _has_any_tax_calendar(findings), findings

    async def test_501c3_no_flag_no_tax_return_penalty(self):
        """a-variant) tax_status=501c3 but flag absent → same exemption."""
        findings = await _gather({"tax_status": "501c3"})
        assert not _has_missing_tax_return(findings), findings
        assert not _has_no_ein(findings), findings

    async def test_flag_true_no_tax_status_no_tax_return_penalty(self):
        """b) benevolence_enabled=True but tax_status absent → NO tax-return penalty."""
        findings = await _gather({"benevolence_enabled": True})
        assert not _has_missing_tax_return(findings), findings
        assert not _has_no_ein(findings), findings

    async def test_private_trust_tax_return_penalty_still_appears(self):
        """c) private trust (neither 508/501c3 nor benevolence) → tax_return penalty STILL APPEARS."""
        findings = await _gather({"tax_status": "private"})
        assert _has_missing_tax_return(findings), findings
        assert _has_no_ein(findings), findings

    async def test_trust_with_neither_field_tax_return_penalty(self):
        """c-variant) trust missing BOTH fields → tax_return penalty APPEARS."""
        findings = await _gather({})
        assert _has_missing_tax_return(findings), findings
        assert _has_no_ein(findings), findings

    async def test_tax_calendar_exemption_parity(self):
        """d) Calendar.py logic and scoring agree for every interesting case."""
        from utils.tax_calendar_math import is_tax_exempt as calendar_is_tax_exempt, filter_income_tax_entries
        cases = [
            {"tax_status": "508"},
            {"tax_status": "501c3"},
            {"tax_status": "508", "benevolence_enabled": False},
            {"tax_status": "501c3", "benevolence_enabled": False},
            {"benevolence_enabled": True},
            {"benevolence_enabled": True, "tax_status": "private"},
            {"tax_status": "private"},
            {},
            {"tax_status": "private", "benevolence_enabled": False},
        ]
        for trust_doc in cases:
            calendar_exempt = calendar_is_tax_exempt(trust_doc)
            findings = await _gather(trust_doc)
            has_tax_penalty = _has_missing_tax_return(findings)
            has_ein_penalty = _has_no_ein(findings)
            if calendar_exempt:
                assert not has_tax_penalty, f"calendar says exempt but scoring penalized: {trust_doc}"
                assert not has_ein_penalty, f"calendar says exempt but scoring penalized EIN: {trust_doc}"
            else:
                assert has_tax_penalty, f"calendar says NOT exempt but scoring spared tax_return: {trust_doc}"
                assert has_ein_penalty, f"calendar says NOT exempt but scoring spared EIN: {trust_doc}"
            # Also assert scoring exemption == filter_income_tax_entries() behavior
            sample_entries = [
                {"deadline_type": "federal_1041"},
                {"deadline_type": "form_990"},
            ]
            filtered = filter_income_tax_entries(sample_entries, trust_doc)
            scoring_exempt = not has_tax_penalty
            calendar_filtered_exempt = all(e.get("deadline_type") not in {"federal_1041", "federal_1041_extension", "k1_beneficiaries", "estimated_q1", "estimated_q2", "estimated_q3", "estimated_q4"} for e in filtered)
            assert scoring_exempt == calendar_filtered_exempt, (
                f"scoring exemption ({scoring_exempt}) != filter_income_tax_entries exemption ({calendar_filtered_exempt}) for {trust_doc}"
            )
