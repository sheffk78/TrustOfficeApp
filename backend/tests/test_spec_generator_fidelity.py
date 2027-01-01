"""The three generators that had no spec must not invent facts at render time.

Before this file, `loan_authorization`, `beneficiary_loan` and
`hems_distribution` were the only three minutes templates with `fields: []`,
no spec, and no `_SPEC_GATES` entry. Their generators read structured data
loosely and filled every gap with a plausible default:

    term_months = data.get("term_months", 60)          -> a five-year loan
    interest_rate = data.get("interest_rate") or "to be stated (see AFR rules)"
    collateral or "Promissory note and personal guarantee"
    purpose or "As described in loan application"
    hems_category = data.get("hems_category", "support")

Three of those defaults appear in the frontend too (form prefill '60',
builder `parseInt(...) || 60`, repayment select pre-selected 'monthly'), so an
untouched form recorded terms nobody chose.

A spec declaring a ban does not stop a generator emitting the banned text -
`enforce_banned_assertions` can only match literal claims. These tests assert
the invention is gone at the source: given recorded facts, the generator
states them; given a gap, it states the absence in words a reader can see.
"""
import pytest

from routers.minutes import (
    generate_beneficiary_loan_content,
    generate_hems_distribution_content,
    generate_loan_authorization_content,
)

# Every string below was a hardcoded invention in one of the three generators.
FABRICATED_TERMS = [
    "60 months",
    "to be stated (see applicable federal rate rules)",
    "Promissory note and personal guarantee",
    "As described in loan application",
    "Trust administration and investment purposes",
    "As required by lender",
    "Unsecured; beneficiary interest may serve as informal security",
    "Personal use",
    "The loan serves a legitimate purpose",
    "The terms are fair and reasonable",
    "Adequate security exists",
    "The loan will not impair",
    "The beneficiary has the ability to repay",
    "arm's-length terms and is not a disguised gift",
    "Trust Indenture permits loans to beneficiaries",
    "Solvency Declaration requirements have been satisfied",
    "Vote: Unanimous approval",
    "Effective Date: Immediately upon adoption",
    "Effective Date: Upon execution of Promissory Note",
    "[Borrower Name]",
    "[Lender Name]",
    "[Beneficiary Name]",
    "[Trustee Name]",
    "$0.00",
]


def _assert_no_fabrication(text: str, context: str = ""):
    lowered = text.lower()
    hits = [term for term in FABRICATED_TERMS if term.lower() in lowered]
    assert not hits, f"generator emitted fabricated content {hits} ({context})"


# ── loan_authorization ───────────────────────────────────────────────────────

LOAN_MAKING = {
    "loan_direction": "making",
    "borrower_name": "Dana Whitfield",
    "loan_amount": "50000",
    "interest_rate": "AFR",
    "term_months": "24",
    "loan_purpose": "Bridge financing for the rental property at 44 Elm",
    "collateral_description": "Second deed of trust on 44 Elm",
}


def test_loan_authorization_records_recorded_terms_and_invents_nothing():
    text = generate_loan_authorization_content(dict(LOAN_MAKING))
    _assert_no_fabrication(text, "loan making, all facts present")
    assert "Dana Whitfield" in text
    assert "Bridge financing for the rental property at 44 Elm" in text
    assert "Second deed of trust on 44 Elm" in text
    assert "$50,000.00" in text
    assert "24 months" in text


def test_loan_authorization_names_only_the_counterparty_the_direction_requires():
    """A borrowing resolution that names a borrower misstates who owes whom."""
    text = generate_loan_authorization_content(dict(LOAN_MAKING))
    assert "lender" not in text.lower(), "lending resolution must not name a lender"

    receiving = {
        "loan_direction": "receiving",
        "lender_name": "First Utah Bank",
        "loan_amount": "120000",
        "interest_rate": "6.25% fixed",
        "term_months": "120",
        "loan_purpose": "Acquisition of commercial property",
    }
    text_r = generate_loan_authorization_content(receiving)
    _assert_no_fabrication(text_r, "loan receiving")
    assert "First Utah Bank" in text_r
    assert "borrower" not in text_r.lower(), "borrowing resolution must not name a borrower"


def test_loan_authorization_states_absence_instead_of_defaulting_a_term():
    """The three-place 60-month default is the canonical example of invention."""
    gaps = {
        "loan_direction": "making",
        "borrower_name": "Dana Whitfield",
        "loan_amount": "50000",
        "interest_rate": "AFR",
        "term_months": "24",
        "loan_purpose": "",
        "collateral_description": "",
    }
    text = generate_loan_authorization_content(gaps)
    _assert_no_fabrication(text, "loan with blank purpose and collateral")
    assert "not recorded (purpose of the loan)" in text
    assert "not recorded (no collateral was recorded" in text
    # A blank collateral section must not be read as "secured" or "unsecured".
    assert "unsecured" not in text.lower()


def test_loan_authorization_does_not_assert_board_findings():
    text = generate_loan_authorization_content(dict(LOAN_MAKING))
    for finding in (
        "legitimate purpose",
        "fair and reasonable",
        "adequate security",
        "will not impair",
    ):
        assert finding not in text.lower(), f"asserted unrecorded finding: {finding}"


def test_loan_authorization_states_absent_principal_rather_than_zero():
    partial = {"loan_direction": "making", "borrower_name": "Dana Whitfield",
               "interest_rate": "AFR", "term_months": "24", "loan_purpose": "Bridge"}
    text = generate_loan_authorization_content(partial)
    assert "$0.00" not in text
    assert "not recorded (principal amount)" in text.lower()


# ── beneficiary_loan ─────────────────────────────────────────────────────────

BENEFICIARY_LOAN = {
    "beneficiary_name": "Marcus Reyes",
    "loan_amount": "25000",
    "interest_rate": "AFR",
    "term_months": "36",
    "repayment_terms": "quarterly installments",
    "loan_purpose": "Graduate tuition",
    "collateral_description": "",
}


def test_beneficiary_loan_records_recorded_terms_and_invents_nothing():
    text = generate_beneficiary_loan_content(dict(BENEFICIARY_LOAN))
    _assert_no_fabrication(text, "beneficiary loan")
    assert "Marcus Reyes" in text
    assert "$25,000.00" in text
    assert "36 months" in text
    assert "quarterly installments" in text
    assert "Graduate tuition" in text


def test_beneficiary_loan_does_not_default_the_repayment_schedule():
    """The form pre-selected 'monthly installments'; a gap must not inherit it."""
    partial = dict(BENEFICIARY_LOAN)
    partial["repayment_terms"] = ""
    text = generate_beneficiary_loan_content(partial)
    assert "monthly installments" not in text.lower()
    assert "not recorded (repayment schedule)" in text


def test_beneficiary_loan_does_not_assert_tax_or_legal_conclusions():
    """Arm's-length / disguised-gift / indenture-permits are not trustee findings."""
    text = generate_beneficiary_loan_content(dict(BENEFICIARY_LOAN)).lower()
    for conclusion in ("arm's-length", "disguised gift", "indenture permits",
                       "ability to repay", "will not impair"):
        assert conclusion not in text, f"asserted unrecorded conclusion: {conclusion}"


def test_beneficiary_loan_states_absence_rather_than_characterizing_security():
    text = generate_beneficiary_loan_content(dict(BENEFICIARY_LOAN))
    assert "not recorded (no collateral was recorded" in text
    assert "unsecured" not in text.lower()


# ── hems_distribution ────────────────────────────────────────────────────────

HEMS = {
    "beneficiary_name": "Elena Reyes",
    "hems_category": "education",
    "distribution_amount": "12000",
    "specific_purpose": "Fall semester tuition at Utah Valley University",
    "supporting_documentation": ["UVU tuition statement, Aug 2026"],
    "recurring": False,
}


def test_hems_records_recorded_facts_and_invents_nothing():
    text = generate_hems_distribution_content(dict(HEMS))
    _assert_no_fabrication(text, "hems education")
    assert "Elena Reyes" in text
    assert "$12,000.00" in text
    assert "Fall semester tuition at Utah Valley University" in text
    assert "UVU tuition statement, Aug 2026" in text
    # "EDUCATION" (uppercased) was how the operative clause used to restate the
    # recorded prong as a different token — the D1 corollary defect, closed in
    # build packet #14. The recorded fact appearing is the point; the spelling is
    # the prong in title case, exactly as recorded.
    assert "Education" in text


def test_hems_does_not_default_the_prong_to_support():
    """An unrecorded prong used to render as 'support' - a different standard."""
    partial = dict(HEMS)
    partial["hems_category"] = ""
    text = generate_hems_distribution_content(partial)
    assert "Support prong of the HEMS standard generally covers" not in text
    assert "specific prong was not recorded" in text


def test_hems_prong_bullets_are_the_standard_not_findings_about_this_distribution():
    """The old text said 'This distribution qualifies ... as it is for' five items."""
    text = generate_hems_distribution_content(dict(HEMS))
    assert "This distribution qualifies under the" not in text
    assert "The Education prong of the HEMS standard generally covers" in text


def test_hems_does_not_assert_solvency_declaration_unless_recorded():
    text = generate_hems_distribution_content(dict(HEMS))
    assert "Solvency Declaration" not in text

    recorded = dict(HEMS)
    recorded["solvency_declaration"] = "Signed 2026-12-20"
    text2 = generate_hems_distribution_content(recorded)
    assert "Solvency Declaration was recorded" in text2


def test_hems_does_not_invent_a_recurring_frequency():
    recurring_no_freq = dict(HEMS)
    recurring_no_freq["recurring"] = True
    recurring_no_freq["recurring_frequency"] = ""
    text = generate_hems_distribution_content(recurring_no_freq)
    assert "recur monthly" not in text.lower()
    assert "frequency not recorded" in text.lower()


def test_hems_one_time_answer_is_recorded_not_left_ambiguous():
    text = generate_hems_distribution_content(dict(HEMS))
    assert "Recurrence: one-time distribution" in text


def test_hems_states_when_no_documentation_was_reviewed():
    partial = dict(HEMS)
    partial["supporting_documentation"] = []
    text = generate_hems_distribution_content(partial)
    assert "None recorded." in text


def test_hems_does_not_assert_the_distribution_was_made():
    text = generate_hems_distribution_content(dict(HEMS)).lower()
    for claim in ("shall be made within a reasonable time", "has been distributed",
                  "was paid", "has been paid"):
        assert claim not in text, f"asserted an unrecorded transfer: {claim}"


# ── cross-cutting: every generator, every gap ────────────────────────────────

@pytest.mark.parametrize("generator", [
    generate_loan_authorization_content,
    generate_beneficiary_loan_content,
    generate_hems_distribution_content,
])
def test_generator_survives_an_emptied_record_without_inventing(generator):
    """The realistic failure: a trustee opens the template and submits it blank."""
    empty_cases = [
        {},
        {"loan_direction": "making"},
        {"beneficiary_name": "A Person", "hems_category": "education"},
        {"recurring": True},
    ]
    for case in empty_cases:
        text = generator(dict(case))
        assert text.strip(), f"{generator.__name__} produced nothing for {case}"
        _assert_no_fabrication(text, f"empty record {case}")

# ── the vote: stated as absent, not silently dropped ─────────────────────────

@pytest.mark.parametrize("generator,payload", [
    (generate_loan_authorization_content, LOAN_MAKING),
    (generate_beneficiary_loan_content, BENEFICIARY_LOAN),
    (generate_hems_distribution_content, HEMS),
])
def test_unrecorded_vote_is_stated_as_absent(generator, payload):
    """Silence about a vote is ambiguous; the record must say none was recorded."""
    text = generator(dict(payload))
    assert "Unanimous approval" not in text
    assert "Vote: Not recorded." in text


@pytest.mark.parametrize("generator,payload", [
    (generate_loan_authorization_content, LOAN_MAKING),
    (generate_beneficiary_loan_content, BENEFICIARY_LOAN),
    (generate_hems_distribution_content, HEMS),
])
def test_recorded_vote_is_reproduced_not_replaced(generator, payload):
    """When a vote WAS recorded, the record states it instead of the absence."""
    recorded = dict(payload)
    recorded["vote"] = "Approved 2-1, David Chen dissenting"
    text = generator(recorded)
    assert "Approved 2-1, David Chen dissenting" in text
    assert "Vote: Not recorded." not in text


def test_loan_authorization_direction_and_term_are_never_guessed():
    """An unrecorded direction must not render as a lending resolution."""
    text = generate_loan_authorization_content({
        "loan_amount": "5000", "interest_rate": "AFR",
        "term_months": "12", "loan_purpose": "Repairs",
    })
    assert "direction not recorded" in text.lower()
    assert "has requested a loan from this Trust" not in text
