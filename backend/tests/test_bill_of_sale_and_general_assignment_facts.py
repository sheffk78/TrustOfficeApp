"""Acceptance tests: bill_of_sale and general_assignment state only recorded facts.

Both generators carried the same defect set found in the 2026-12-29 fabrication
audit (tier-2, second batch of the four-generator closure):

  * ``[Grantor]``, ``[Description]`` and ``[Date]`` brackets printed into a
    complete, signable instrument when no grantor, description or date had been
    entered.
  * ``N/A`` printed as an identifier / location — asserting the property HAS no
    identifier rather than that none was recorded.
  * ``float(value or 0)`` erased an absent value into the recital
    "$1.00 (One Dollar) and other good and valuable consideration", and the same
    string was recited again as the consideration whose
    "receipt and sufficiency is hereby acknowledged" — asserting both a payment
    and its receipt, neither of which anybody recorded.
  * ``ValueError`` on a value a trustee would actually type: "18,500".
  * A deliberate zero erased into the same nominal recital.
  * "TRUSTEE ACKNOWLEDGMENT OF RECEIPT" capped the trustee signature and borrowed
    the sale date — asserting a receipt that is a separate recorded act.
  * "executed in conjunction with the trust's acceptance resolution dated {date}"
    presumed a resolution nobody recorded, and dated it by copying.

Each test below pins one of those, so a future edit that reintroduces any of them
fails here rather than shipping a page a trustee could sign.
"""

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.banned_assertions import BannedAssertion  # noqa: E402
from routers.minutes import (  # noqa: E402
    generate_template_document,
    missing_spec_facts,
)

TRUST = {"trustees": ["Alan Chen"], "name": "The Vane Family Trust"}

FULL = {
    "trustees_present": ["Alan Chen"],
    "meeting_date": "2026-01-30",
    "grantor_name": "Marisol Vane",
    "property_description": "A 1967 Ford Mustang, black, V8",
    "property_identifier": "VIN 7R02C123456",
    "property_location": "Garage, 12 Elm Street",
    "property_value": "18500",
    "conveyance_date": "2026-03-03",
}

# Nothing but the meeting shell: no grantor, description, date or value.
BARE = {"trustees_present": ["Alan Chen"], "meeting_date": "2026-01-30"}

TEMPLATES = ["bill_of_sale", "general_assignment"]

BRACKETS = ["[Grantor]", "[Description]", "[Date]", "[Trust Name]", "[Trustee]", "[State]", "[EIN]"]


def _render(template_type: str, data: dict) -> str:
    return generate_template_document(TRUST, template_type, dict(data))


# ── the defect itself: no bracket may ever reach a signable page ─────────────

@pytest.mark.parametrize("template_type", TEMPLATES)
@pytest.mark.parametrize("bracket", BRACKETS)
def test_no_bracket_placeholder_survives(template_type, bracket):
    """An absent fact is stated as absent; it is never a blank-fill slot."""
    for data in (FULL, BARE):
        out = _render(template_type, data)
        assert bracket not in out, (
            f"{template_type} printed {bracket!r} — a blank-fill slot in a "
            f"document a trustee can sign"
        )


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_absent_facts_are_stated_as_not_recorded(template_type):
    out = _render(template_type, BARE)
    assert "not recorded" in out
    # Every absence is named, so a reader can tell what is missing.
    assert "not recorded (grantor)" in out or "not recorded (assignor)" in out


# ── the nominal consideration recital ───────────────────────────────────────

@pytest.mark.parametrize("template_type", TEMPLATES)
def test_nominal_dollar_consideration_is_never_invented(template_type):
    """The single worst assertion: a $1.00 payment nobody recorded."""
    out = _render(template_type, BARE)
    assert "1.00 (One Dollar)" not in out
    assert "good and valuable consideration" not in out


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_receipt_and_sufficiency_is_never_asserted(template_type):
    """A conveyance does not acknowledge receipt of a payment nobody made."""
    for data in (FULL, BARE):
        out = _render(template_type, data)
        assert "receipt and sufficiency" not in out


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_recorded_value_is_not_restated_as_consideration(template_type):
    """The recorded value is a valuation; it is not what the Trust paid."""
    out = _render(template_type, FULL)
    assert "for and in consideration" not in out.lower()
    # The disclaimer is soft-wrapped in the rendered page, so match on a
    # whitespace-normalised copy rather than on the source literal.
    assert "not a statement of consideration" in " ".join(out.split())


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_a_recorded_zero_stays_a_zero(template_type):
    """`float(value or 0)` erased a deliberate zero into a nominal recital."""
    for zero in (0, "0"):
        data = dict(FULL)
        data["property_value"] = zero
        out = _render(template_type, data)
        assert "$0.00" in out
        assert "1.00 (One Dollar)" not in out


@pytest.mark.parametrize("template_type", TEMPLATES)
@pytest.mark.parametrize("raw", ["18500", "18,500", "$18,500", " 18500 ", 18500])
def test_a_recorded_value_renders_in_any_form_a_trustee_types(template_type, raw):
    """'18,500' raised ValueError. A recorded figure is never rejected."""
    data = dict(FULL)
    data["property_value"] = raw
    out = _render(template_type, data)
    assert "$18,500.00" in out


@pytest.mark.parametrize("template_type", TEMPLATES)
@pytest.mark.parametrize("blank", ["", None, "abc"])
def test_an_absent_value_is_a_stated_absence_not_zero(template_type, blank):
    data = dict(FULL)
    data["property_value"] = blank
    out = _render(template_type, data)
    assert "$0.00" not in out
    assert "not recorded" in out


# ── assertions about acts that were never recorded ──────────────────────────

@pytest.mark.parametrize("template_type", TEMPLATES)
def test_no_trustee_receipt_of_the_property_is_asserted(template_type):
    """Receipt is a separate recorded act; a bill of sale is the seller's paper."""
    out = _render(template_type, FULL)
    assert "ACKNOWLEDGMENT OF RECEIPT" not in out


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_no_acceptance_resolution_is_presumed_or_dated(template_type):
    out = _render(template_type, FULL)
    assert "acceptance resolution" not in out.lower()


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_n_a_is_never_printed_for_an_unrecorded_field(template_type):
    out = _render(template_type, BARE)
    assert "N/A" not in out


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_notary_venue_is_never_a_bracket(template_type):
    out = _render(template_type, FULL)  # no state on the trust record
    assert "[State]" not in out
    assert "State of" in out


# ── the completeness gate now enforces what the registry marks required ─────

@pytest.mark.parametrize("template_type", TEMPLATES)
def test_completeness_gate_requires_the_mandatory_facts(template_type):
    """Without a gate entry a record with no grantor/description/date generated."""
    missing = missing_spec_facts(template_type, dict(BARE))
    assert len(missing) == 3
    assert any("Grantor" in m for m in missing)
    assert any("Description" in m for m in missing)
    assert any("Date" in m for m in missing)


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_completeness_gate_is_satisfied_by_a_complete_record(template_type):
    assert missing_spec_facts(template_type, dict(FULL)) == []


# ── a complete record still renders, and renders the facts ──────────────────

@pytest.mark.parametrize("template_type", TEMPLATES)
def test_a_complete_record_renders_every_recorded_fact(template_type):
    out = _render(template_type, FULL)
    assert "Marisol Vane" in out
    assert "A 1967 Ford Mustang" in out
    assert "VIN 7R02C123456" in out
    assert "$18,500.00" in out
    assert "2026-03-03" in out


@pytest.mark.parametrize("template_type", TEMPLATES)
def test_the_recorded_date_is_stamped_once_as_the_execution_date(template_type):
    """The one recorded date belongs to the grantor's signature, not a second block."""
    out = _render(template_type, FULL)
    assert out.count("Date: 2026-03-03") == 1
