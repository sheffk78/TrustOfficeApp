"""
Tests for minutes_summary.py — deterministic per-minutes title/description generation.
"""
import pytest
from minutes_summary import build_minutes_summary, _fmt_currency, _property_items_from_data


class TestFmtCurrency:
    def test_fmt_currency_basic(self):
        assert _fmt_currency(12500) == "$12,500"

    def test_fmt_currency_decimal(self):
        assert _fmt_currency(12500.50) == "$12,500.50"

    def test_fmt_currency_zero(self):
        assert _fmt_currency(0) == "$0"

    def test_fmt_currency_none(self):
        assert _fmt_currency(None) == ""

    def test_fmt_currency_string(self):
        assert _fmt_currency("48000") == "$48,000"

    def test_fmt_currency_invalid(self):
        assert _fmt_currency("abc") == ""


class TestPropertyItemsFromData:
    def test_multi_item(self):
        data = {"property_items": [{"property_description": "A"}, {"property_description": "B"}]}
        assert len(_property_items_from_data(data)) == 2

    def test_legacy_single(self):
        data = {"property_description": "A"}
        items = _property_items_from_data(data)
        assert len(items) == 1
        assert items[0]["property_description"] == "A"

    def test_empty_list(self):
        data = {"property_items": []}
        items = _property_items_from_data(data)
        assert len(items) == 1
        assert items[0] == data


class TestBuildMinutesSummaryAcceptanceOfProperty:
    """acceptance_of_property — conveyance type"""

    def test_single_item(self):
        result = build_minutes_summary("acceptance_of_property", {
            "property_description": "2004 Ford F-150",
            "property_value": 12500,
            "grantor_name": "John Doe",
        })
        assert result["title"] == "Accepted 2004 Ford F-150 est. $12,500 from John Doe"
        assert "2004 Ford F-150" in result["description"]
        assert "$12,500" in result["description"]
        assert "John Doe" in result["description"]

    def test_multi_item(self):
        result = build_minutes_summary("acceptance_of_property", {
            "property_items": [
                {"property_description": "2004 Ford F-150", "property_value": 12500},
                {"property_description": "3 acres in Provo", "property_value": 35700},
            ],
            "grantor_name": "Jane Smith",
        })
        assert "Accepted 2 properties" in result["title"]
        assert "$48,200 total" in result["title"]
        assert "2004 Ford F-150" in result["title"]
        assert "3 acres in Provo" in result["title"]
        assert "2 properties accepted" in result["description"]
        assert "$48,200" in result["description"]

    def test_missing_description_fallback(self):
        result = build_minutes_summary("acceptance_of_property", {
            "grantor_name": "John Doe",
        })
        assert result["title"] == "Accepted property from John Doe"
        assert "John Doe" in result["description"]

    def test_zero_value_fallback(self):
        result = build_minutes_summary("acceptance_of_property", {
            "property_description": "Old desk",
            "property_value": 0,
            "grantor_name": "John Doe",
        })
        # summary builder still shows description even if value is $0
        assert result["title"] == "Accepted Old desk est. $0 from John Doe"
        assert "Old desk" in result["description"]

    def test_missing_value(self):
        result = build_minutes_summary("acceptance_of_property", {
            "property_description": "Old desk",
            "grantor_name": "John Doe",
        })
        # No value at all → still shows description (value omitted)
        assert "Accepted Old desk" in result["title"]
        assert "from John Doe" in result["title"]


class TestBuildMinutesSummaryDisposition:
    def test_disposition_full(self):
        result = build_minutes_summary("disposition_of_asset", {
            "disposition_asset_description": "2010 Chevy Camaro",
            "disposition_reason": "sale",
            "disposition_value": 18500,
            "disposition_date": "2025-03-15",
        })
        assert result["title"] == "Disposed 2010 Chevy Camaro (sale) — est. $18,500"
        assert "2010 Chevy Camaro" in result["description"]
        assert "$18,500" in result["description"]

    def test_disposition_missing_asset(self):
        result = build_minutes_summary("disposition_of_asset", {
            "disposition_reason": "donation",
        })
        assert result["title"] == "Disposed trust asset (donation)"


class TestBuildMinutesSummaryBankAccount:
    def test_bank_full(self):
        result = build_minutes_summary("bank_account_authorization", {
            "bank_name": "Chase",
            "account_type": "checking",
            "authorized_signers": ["Alice", "Bob"],
        })
        assert result["title"] == "Opened checking at Chase"
        assert "Chase" in result["description"]
        assert "Alice" in result["description"]

    def test_bank_missing_name(self):
        result = build_minutes_summary("bank_account_authorization", {
            "account_type": "savings",
        })
        assert result["title"] == "Opened savings account"


class TestBuildMinutesSummaryDistribution:
    def test_distribution_single_recipient(self):
        result = build_minutes_summary("distribution_to_beneficiaries", {
            "distribution_total": 50000,
            "distribution_recipient": "Jane Smith",
            "distribution_date": "2025-04-01",
            "distribution_characterization": "principal",
        })
        assert result["title"] == "Distributed $50,000 to Jane Smith"
        assert "$50,000" in result["description"]
        assert "principal" in result["description"]

    def test_distribution_multi(self):
        result = build_minutes_summary("distribution_to_beneficiaries", {
            "distribution_total": 100000,
            "distribution_items": [
                {"beneficiary_name": "A", "amount": 50000},
                {"beneficiary_name": "B", "amount": 50000},
            ],
        })
        assert result["title"] == "Distributed $100,000 to 2 beneficiaries"


class TestBuildMinutesSummaryTrusteeAppointment:
    def test_successor_trustee(self):
        result = build_minutes_summary("appointment_successor_trustee", {
            "new_trustee_name": "Robert Jones",
            "effective_date": "2025-06-01",
        })
        assert result["title"] == "Appointed Robert Jones as successor trustee"
        assert "Robert Jones" in result["description"]
        assert "2025-06-01" in result["description"]

    def test_additional_trustee(self):
        result = build_minutes_summary("appointment_additional_trustee", {
            "new_trustee_name": "Mary Chen",
        })
        assert result["title"] == "Appointed Mary Chen as additional trustee"


class TestBuildMinutesSummaryAnnualQuarterly:
    def test_annual_review(self):
        result = build_minutes_summary("annual_review", {
            "fiscal_year": "2025",
            "trustees_present": ["Alice", "Bob"],
        })
        assert result["title"] == "Annual Review 2025"
        assert "2025" in result["description"]

    def test_quarterly_review(self):
        result = build_minutes_summary("quarterly_review", {
            "quarter": 2,
            "fiscal_year": "2025",
        })
        assert result["title"] == "Q2 2025 Review"
        assert "Q2 2025" in result["description"]


class TestBuildMinutesSummaryGeneral:
    def test_general_meeting(self):
        result = build_minutes_summary("general_meeting", {
            "meeting_date": "2025-01-15",
            "trustees_present": ["Alice"],
        })
        assert result["title"] == "General Meeting — 2025-01-15"
        assert "2025-01-15" in result["description"]

    def test_initial_trustee_meeting(self):
        result = build_minutes_summary("initial_trustee_meeting", {
            "meeting_date": "2025-01-01",
        })
        assert result["title"] == "Initial Trustee Meeting — 2025-01-01"

    def test_trustee_compensation(self):
        result = build_minutes_summary("trustee_compensation", {})
        assert result["title"] == "Approved trustee compensation"

    def test_designation_of_beneficiaries(self):
        result = build_minutes_summary("designation_of_beneficiaries", {})
        assert result["title"] == "Designated beneficiaries"

    def test_trust_amendment(self):
        result = build_minutes_summary("trust_amendment", {})
        assert result["title"] == "Trust Amendment"

    def test_unknown_type_fallback(self):
        result = build_minutes_summary("some_rare_type", {
            "grantor_name": "Alice",
            "meeting_date": "2025-01-01",
        })
        assert "Some Rare Type" in result["title"]
        assert "Alice" in result["description"]
