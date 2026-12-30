"""Acceptance tests: user-typed money must never crash or fabricate a figure.

Defect class found 2026-12-29 (systemic, not per-template). Benevolence crashed
outright on ``float("$5,000")``. The same raw cast appeared at 24 more sites:
``float(threshold or 0)``, ``float(value or 0)``, and five consecutive
``float(data.get("beginning_balance") or 0)`` in the quarterly/annual reports.

Two distinct failures, and they need different fixes:

  * A CRASH (unhandled ValueError → 500) whenever a trustee types an amount the
    way a human types it: "$5,000", "12,500", "$500".
  * A FABRICATED FIGURE: ``x or 0`` turns a blank into $0.00, which asserts a
    zero balance, a zero grant, or a zero net change that nobody recorded.

The second fix is not uniform, and these tests pin the distinction:

  * In a REPORT (a record of facts), an absent figure becomes a stated absence.
  * In a CONVEYANCE blank, "$______________" is kept — it is an execution line a
    trustee fills in by hand, not a claim, and a stated absence would read as a
    finding in a deed.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    _money_or_absent,
    _parse_money,
    generate_property_acceptance_content,
    generate_quarterly_review_content,
    generate_trustee_appointment_content,
)

TRUSTEES = ["Alan Chen"]

# Every form a trustee plausibly types, and what it means.
TYPED = [
    ("5000", 5000.0),
    ("5,000", 5000.0),
    ("$5,000", 5000.0),
    ("$5,000.00", 5000.0),
    ("12,500", 12500.0),
    ("  $18,500  ", 18500.0),
    (5000, 5000.0),
    ("0", 0.0),
    ("-250", -250.0),
    ("(250)", -250.0),
]


@pytest.mark.parametrize("typed,expected", TYPED)
def test_the_parser_accepts_what_people_type(typed, expected):
    assert _parse_money(typed) == pytest.approx(expected)


@pytest.mark.parametrize("absent", ["", "   ", None, "abc", "$", "-"])
def test_an_absent_or_unparseable_figure_is_not_zero(absent):
    """``x or 0`` coerced all of these to a recorded $0.00."""
    assert _parse_money(absent) is None
    assert "not recorded" in _money_or_absent(absent, "figure")


def test_a_genuine_zero_still_renders_as_zero():
    """Only an ABSENT figure becomes a stated absence."""
    assert _money_or_absent("0", "figure") == "$0.00"
    assert _money_or_absent(0, "figure") == "$0.00"


# ── the crash sites ────────────────────────────────────────────────────────

@pytest.mark.parametrize("typed", ["50,000", "$50,000", "100000"])
def test_signature_threshold_accepts_a_typed_amount(typed):
    """``float(threshold or 0)`` raised ValueError on "50,000"."""
    out = generate_trustee_appointment_content(
        {"trustees_present": TRUSTEES, "new_trustee_name": "Dale Ruiz",
         "signature_requirement": "threshold", "signature_threshold": typed},
        "additional",
    )
    assert "$50,000.00" in out or "$100,000.00" in out


def test_an_absent_signature_threshold_is_not_a_dollar_bracket():
    """It rendered "...up to $[amount]." — a placeholder in a signed resolution."""
    out = generate_trustee_appointment_content(
        {"trustees_present": TRUSTEES, "new_trustee_name": "Dale Ruiz",
         "signature_requirement": "threshold", "signature_threshold": ""},
        "additional",
    )
    assert "$[amount]" not in out
    assert "threshold not recorded" in out


@pytest.mark.parametrize("field", ["beginning_balance", "ending_balance",
                                   "income_received", "expenses_paid",
                                   "distributions_made"])
def test_quarterly_review_accepts_a_typed_amount(field):
    """Five consecutive ``float(x or 0)`` casts in the quarterly report."""
    data = {
        "trustees_present": TRUSTEES,
        "beginning_balance": "$50,000",
        "ending_balance": "62,500",
        "income_received": "15,000",
        "expenses_paid": "$2,500",
        "distributions_made": "0",
    }
    data[field] = "$1,234"
    out = generate_quarterly_review_content(data)
    assert "$1,234.00" in out


def test_quarterly_net_change_is_computed_when_both_balances_exist():
    out = generate_quarterly_review_content({
        "trustees_present": TRUSTEES,
        "beginning_balance": "$50,000",
        "ending_balance": "62,500",
    })
    assert "Net Change:" in out
    assert "$12,500.00" in out


@pytest.mark.parametrize("missing", [
    {"beginning_balance": "", "ending_balance": "62,500"},
    {"beginning_balance": "$50,000", "ending_balance": ""},
    {"beginning_balance": "", "ending_balance": ""},
])
def test_a_net_change_needs_both_balances(missing):
    """Subtracting from an unrecorded figure invents a number nobody can stand behind."""
    data = {"trustees_present": TRUSTEES}
    data.update(missing)
    out = generate_quarterly_review_content(data)
    assert "not recorded (both balances required)" in out
    # the critical assertion: no dollar figure was invented for net change
    line = [l for l in out.splitlines() if "Net Change:" in l][0]
    assert "$" not in line


# ── the conveyance blank is deliberately NOT a stated absence ─────────────

def test_an_absent_conveyance_value_keeps_its_execution_blank():
    """A deed blank is filled in by hand at signing — it is not a claim."""
    out = generate_property_acceptance_content({
        "grantor_name": "Jane Grantor",
        "property_items": [{"property_description": "Parcel A"}],
    })
    assert "$______________" in out


def test_a_typed_conveyance_value_is_not_double_prefixed():
    out = generate_property_acceptance_content({
        "grantor_name": "Jane Grantor",
        "property_items": [{"property_description": "Parcel A", "property_value": "$250,000"}],
    })
    assert "$250,000.00" in out
    assert "$$" not in out
