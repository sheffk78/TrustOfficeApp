"""annual_review spec — what the record must state, and the $0.00 defect it closes.

Why this file exists (2026-12-29)
--------------------------------
The defect register named annual_review as one of six generators that
"still coerce absent amounts to zero". Probing the generator showed the
defect is wider than the summary lines (those already use
``_money_or_absent``):

  * ``minutes.py`` reconciliation panel: ``float(q.get('total_income') or 0)``
    printed ``Q1  Income: $0.00`` for a quarter that recorded no figure, summed
    those zeros into ``Annual totals … $0.00``, and subtracted two absent
    figures into ``Variance … $0.00``.
  * ``AnnualMinutesPage.js``: ``parseFloat(totals.total_assets) || 0`` sent a
    blank form total as ``0``, so the backend guard saw a *present* zero and
    rendered a genuine-looking ``$0.00``. The coercion that defeats
    ``_money_or_absent`` happens before the generator runs.
  * Unrecorded governance assertions: the fiscal year defaulted to
    ``now - 1``, the return to ``0%``, the valuation date to today, and the
    document unconditionally asserted year closure, a four-category review
    scope, three compliance affirmations, and (when empty) invented
    accomplishments and priorities.

This file is the spec's executable contract. Tests marked ``FIX PENDING`` fail
today and pass once the parent applies the shared-file edits; they exist so
the fix is red -> green, not vibes.
"""
import filecmp
import json
import os
import re
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
APP_REPO = os.path.dirname(BACKEND)
BRAND_DIR = os.path.dirname(os.path.dirname(APP_REPO))
AUTHORED = os.path.join(BRAND_DIR, "specs", "annual_review.json")
VENDORED = os.path.join(BACKEND, "specs", "annual_review.json")

# Read the authoring copy when it is present (the dev/monorepo layout), else the
# vendored copy that ships in this repo. CI checks out only TrustOfficeApp, so
# BRAND_DIR/"specs" does not exist there and a bare AUTHORED open() raised
# FileNotFoundError during COLLECTION — which aborted the whole unit run with
# exit 2 (2027-01-01). backend/specs/ is the tracked, byte-identical copy for
# exactly this reason; test_authored_and_vendored_copies_are_byte_identical below
# is what keeps the two in sync, and it skips where there is nothing to compare.
SPEC_SOURCE = AUTHORED if os.path.isfile(AUTHORED) else VENDORED

sys.path.insert(0, BACKEND)

from routers.minutes import (  # noqa: E402
    _SPEC_GATES,
    _fact_absent,
    generate_annual_review_content,
    missing_spec_facts,
)
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402

TEMPLATE = "annual_review"
SPEC = json.load(open(SPEC_SOURCE, encoding="utf-8"))
FACTS = {f["field"]: f for f in SPEC["required_facts"]}
MANDATORY = {k for k, v in FACTS.items() if v.get("mandatory")}
BANS = [b for b in SPEC["banned_in_output"] if isinstance(b, str)]


# ── The spec is a real, loadable, non-vacuous contract ─────────────────────────

def test_spec_declares_this_template():
    assert SPEC["template"] == TEMPLATE
    assert TEMPLATE in TEMPLATE_REGISTRY


def test_authored_and_vendored_copies_are_byte_identical():
    if not os.path.isfile(AUTHORED):
        pytest.skip(
            "authoring copy not present (repo-only checkout); the vendored "
            "backend/specs copy is the one in use, and drift is caught in the "
            "monorepo layout where both exist"
        )
    assert os.path.isfile(VENDORED)
    assert filecmp.cmp(AUTHORED, VENDORED, shallow=False)


def test_spec_bans_reach_the_runtime():
    """An authored ban nobody loads enforces nothing (the vendoring failure)."""
    from routers.banned_assertions import spec_bans_for

    assert spec_bans_for(TEMPLATE) == BANS
    assert BANS, "an empty banned_in_output is a silent no-op in production"


def test_every_ban_is_a_sentence_not_a_token():
    """Bans are prose a human wrote; a bare word ('$0.00') matches nothing meaningful."""
    for b in BANS:
        assert len(b) > 20 and " " in b, b


def test_bans_name_every_coercion_the_generator_performs():
    """The register's exact defect class, in the spec's own words."""
    joined = " ".join(BANS).lower()
    assert "$0.00" in joined
    assert "0%" in joined
    assert "blank form total sent as 0" in joined or "sent as 0" in joined
    assert "variance" in joined


def test_money_facts_are_never_mandatory():
    """An annual review is a governance record; money is one part, not the gate.

    Making a figure mandatory would force a trustee to enter *something* to
    generate the record — which is how $0.00 gets typed on purpose.
    """
    for f in ("total_assets", "total_income", "total_expenses", "total_distributions", "investment_return"):
        assert FACTS[f]["mandatory"] is False, f


def test_governance_facts_are_mandatory_and_absence_aware():
    """The three facts that turn a financial summary into an annual review."""
    assert {"fiscal_year", "fiscal_year_concluded", "review_scope", "meeting_date", "trustees_present"} <= MANDATORY
    # A deliberate False on the closure question is an answer, never a gap (M2 class).
    assert _fact_absent(False) is False
    assert _fact_absent(True) is False
    assert _fact_absent("") is True
    assert _fact_absent(None) is True


def test_required_elements_cite_real_facts():
    fact_ids = set(FACTS) | {"meeting_date", "trustees_present"}
    non_field = {"computed in code", "generated statement, no field", "trust record"}
    for el in SPEC["required_elements"]:
        src = el["source"]
        if src in non_field:
            continue
        tokens = [re.sub(r"\s*\(.*\)$", "", t).strip() for t in re.split(r"\s*[+,]\s*|\s+and\s+", src)]
        assert any(t in fact_ids for t in tokens if t), (el["element"], src)


def _registry_owned():
    return {fl["name"] for fl in TEMPLATE_REGISTRY[TEMPLATE]["fields"]}


# ── FIX PENDING: the completeness gate must enforce the spec's mandatory facts ──

def test_spec_mandatory_fields_are_gated():
    """Every spec-mandatory, registry-owned fact is in minutes._SPEC_GATES."""
    gates = {f for f, _ in _SPEC_GATES[TEMPLATE]}
    reg_owned = {k for k in MANDATORY if k in _registry_owned()}
    assert reg_owned, "test is vacuous: no spec-mandatory fact is registry-owned"
    assert reg_owned <= gates


def test_empty_payload_is_refused_naming_the_missing_facts():
    missing = missing_spec_facts(TEMPLATE, {})
    expected = {FACTS[k]["label"] for k in MANDATORY if k in _registry_owned()} | {"At least one trustee acting (named)"}
    assert expected, "test is vacuous: no spec-mandatory fact is registry-owned"
    assert expected <= set(missing), (expected - set(missing))


def test_missing_fiscal_year_is_refused_not_defaulted():
    missing = missing_spec_facts(TEMPLATE, {"meeting_date": "2026-01-15", "trustees_present": ["A"]})
    assert any("fiscal year" in m.lower() for m in missing)


# ── The generator today: what it must never say ─────────────────────────────────

def _render(data):
    return generate_annual_review_content(dict(data))


def test_summary_lines_state_absence_rather_than_zero():
    """The four summary lines already do the right thing; lock it in."""
    doc = _render({})
    assert "$0.00" not in doc.split("FINANCIAL SUMMARY")[1].split("════")[0]
    assert "not recorded (total assets)" in doc


def test_a_recorded_zero_still_renders_as_zero():
    """A genuine zero is a fact. Only absence is a gap."""
    doc = _render({"total_income": 0, "total_expenses": "0", "total_distributions": 0.0})
    summary = doc.split("FINANCIAL SUMMARY")[1].split("════")[0]
    assert re.search(r"Total Income Received:\s+\$0\.00", summary)
    assert re.search(r"Total Expenses Paid:\s+\$0\.00", summary)
    assert re.search(r"Total Distributions Made:\s+\$0\.00", summary)


@pytest.mark.xfail(reason="FIX PENDING: minutes.py reconciliation panel coerces absent quarterly figures", strict=True)
def test_quarter_with_no_recorded_figure_does_not_render_zero():
    doc = _render({"annual_review_items": [{"label": "Checking", "status": "included"}],
                   "quarter_totals": [{"quarter": 1}, {"quarter": 2}]})
    panel = doc.split("QUARTERLY RECONCILIATION PANEL")[1].split("════")[0]
    assert "$0.00" not in panel


@pytest.mark.xfail(reason="FIX PENDING: minutes.py sums absent quarterly figures into $0.00 totals", strict=True)
def test_empty_reconciliation_does_not_assert_zero_totals_or_variance():
    doc = _render({"annual_review_items": [{"label": "Checking", "status": "included"}]})
    panel = doc.split("QUARTERLY RECONCILIATION PANEL")[1].split("════")[0]
    assert "$0.00" not in panel


@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4704-4707 still `float(x or 0)`; variance must not print when either side is absent", strict=True)
def test_variance_is_not_rendered_from_two_absent_figures():
    doc = _render({"annual_review_items": [{"label": "Checking", "status": "included"}],
                   "quarter_totals": [{"quarter": 1, "total_income": 300}]})
    panel = doc.split("QUARTERLY RECONCILIATION PANEL")[1].split("════")[0]
    assert "Variance" not in panel


def test_quarter_with_recorded_zero_from_scanner_is_a_true_zero():
    """annual_scanner computes 0.0 for a quarter with no transactions — a fact, kept."""
    doc = _render({"annual_review_items": [{"label": "Checking", "status": "included"}],
                   "quarter_totals": [{"quarter": 1, "total_income": 300, "total_expenses": 0, "total_distributions": 0}]})
    assert "Q1   Income: $300.00   Expenses: $0.00" in doc


# ── FIX PENDING: unrecorded governance assertions ────────────────────────────────

@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4703 defaults fiscal_year to now-1", strict=True)
def test_fiscal_year_is_not_defaulted_to_last_year():
    """No fiscal year recorded: the record must refuse or omit it, never pick one."""
    from datetime import datetime

    doc = _render({})
    assert str(datetime.now().year - 1) not in doc
    assert not re.search(r"fiscal year \d{4}", doc.lower())


@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4708 defaults investment_return to '0%'", strict=True)
def test_investment_return_is_not_defaulted_to_zero_percent():
    assert "0%" not in _render({})


@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4716 defaults valuation_as_of_date to today", strict=True)
def test_valuation_date_is_not_stamped_as_today():
    from routers.minutes import _today_str

    today = _today_str()
    doc = _render({"annual_review_items": [{"label": "Cabin", "status": "revalued"}]})
    assert f"as of {today}" not in doc


@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4950-4988 invents accomplishments/governance/priorities when empty", strict=True)
def test_no_invented_accomplishments_or_priorities_when_none_recorded():
    doc = _render({}).lower()
    for invented in ("prudently managed", "made timely", "reviewed and is adequate", "beneficiary designations have been reviewed",
                    "continue prudent investment management", "monitor compliance with trust indenture"):
        assert invented not in doc, invented


@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4906-4910 / 4995-4999 affirm compliance unconditionally", strict=True)
def test_compliance_affirmation_is_not_asserted_when_unrecorded():
    doc = _render({}).lower()
    assert "remains in good standing" not in doc
    assert "financial records accurately reflect" not in doc


@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4734/4775/4923 asserts 'the fiscal year has concluded' unconditionally", strict=True)
def test_year_closure_is_not_asserted_when_unrecorded():
    assert "has concluded" not in _render({})


@pytest.mark.xfail(reason="FIX PENDING: minutes.py:4777/4925 asserts a four-category review scope unconditionally", strict=True)
def test_review_scope_is_not_asserted_when_unrecorded():
    assert "have examined the financial statements" not in _render({})


# ── The upstream root: a blank form total must arrive blank ─────────────────────

ANNUAL_PAGE = os.path.join(APP_REPO, "frontend", "src", "pages", "AnnualMinutesPage.js")


@pytest.mark.xfail(reason="FIX PENDING: AnnualMinutesPage.js:387-391 and 576-580 send blank totals as 0", strict=True)
def test_annual_page_does_not_send_blank_totals_as_zero():
    """The coercion that defeats _money_or_absent happens before the generator.

    ``parseFloat('') || 0`` is 0, and 0 is *present*, so the backend guard
    renders a genuine-looking $0.00 for a total nobody entered. The other
    builders already use parseNumberOrBlank (see blankStaysBlank.test.js).
    """
    src = open(ANNUAL_PAGE, encoding="utf-8").read()
    assert not re.search(r"parseFloat\(totals\.[a-z_]+\)\s*\|\|\s*0", src)


@pytest.mark.xfail(reason="FIX PENDING: AnnualMinutesPage.js:391/580 send a blank investment return as 0, which the generator renders as a figure", strict=True)
def test_blank_return_sent_as_zero_is_the_same_defect_at_the_generator():
    """Even with the backend guards, a 0 arriving from the form is indistinguishable from a real 0.

    The generator renders ``investment_return: 0`` as the bare figure ``0`` (and
    the string default as ``0%``). Either way a return nobody measured is shown
    as a measured return. The form must send blank as blank (parseNumberOrBlank),
    as the other builders already do.
    """
    summary = _render({"investment_return": 0}).split("Investment Return:")[1].splitlines()[0]
    assert not re.search(r"\d", summary), summary
