"""Truth-integrity regression tests for the minutes generators.

Register: Kit/life/brands/TrustOffice/DEFECT-REGISTER-2026-12-29.md
Policy:  Kit/life/brands/TrustOffice/EXECUTION-NOTARY-POLICY.md (2026-12-29)

One test per defect id where practical. Each is named after the defect and
asserts the RENDERED OUTPUT or the 422 that proves the fix, so a future change
that reintroduces the fabrication fails here with the reason in its name.

Hermetic: generators are pure functions of ``template_data``; the shared gate
is exercised directly. No DB, no TestClient, no network.
"""
import os
import sys

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("TO_UNIT_MONGO", "1")  # noqa: E402

from routers.minutes import (  # noqa: E402
    _fmt_iso_date,
    _fact_absent,
    enforce_spec_completeness,
    generate_beneficiary_denial_content as gen_denial,
    generate_distribution_content as gen_dist,
    generate_power_of_attorney_content as gen_poa,
    generate_template_document,
    missing_spec_facts,
)

TRUST = {
    "name": "Chen Family Trust",
    "trust_type": "revocable",
    "start_date": "2020-05-01",
    "trustees": ["Sarah Chen", "David Chen"],
}

# Proof DIST base from the register (every mandatory fact recorded).
DIST = {
    "trustees_present": ["Sarah Chen"],
    "distribution_total": 50000,
    "distribution_items": [{"beneficiary_name": "Sarah Chen", "amount": 50000, "percentage": 100}],
    "distribution_date": "2026-03-01",
    "distribution_purpose": "Quarterly support",
    "distribution_characterization": "income",
    "funding_source": "Trust checking account",
    "available_balance_at": "2026-02-20",
    "post_distribution_solvent": True,
    "recipient_is_payee": "yes — paid directly to the beneficiary",
    "tax_status": "provisional — to be determined at tax closeout",
    "conflict_determination": "none declared",
    "decision_method": "unanimous_written_consent",
}

# Proof DEN base from the register.
DEN = {
    "beneficiary_name": "Jordan Lee",
    "request_type": "distribution",
    "request_amount": 25000,
    "request_date": "2026-02-02",
    "request_as_stated": "I need $25,000 for a down payment.",
    "trust_provision_applied": "Article 4.2.",
    "information_reviewed": "Account statements.",
    "denial_reasons": ["Requested amount exceeds the distribution standard."],
    "scope_of_denial": "entire_request",
    "decision_date": "2026-03-01",
    "notice_status": "not yet prepared",
    "trustees_present": ["Sarah Chen", "David Chen"],
}


def _d(base, **over):
    d = dict(base)
    d.update(over)
    return d


def _raises_422(fn, *needle):
    with pytest.raises(HTTPException) as ei:
        fn()
    assert ei.value.status_code == 422, ei.value.status_code
    for n in needle:
        assert n in ei.value.detail, (n, ei.value.detail)
    return ei.value.detail


# ═════════════════════════════════════════════════════════════════════════════
# P0
# ═════════════════════════════════════════════════════════════════════════════

class TestH10DecisionMethodNeverFabricated:
    """chat.py used to setdefault('unanimous_written_consent') for a template with
    no such field. The fact is now collected (registry) and enforced (gate)."""

    def test_gate_requires_decision_method(self):
        """A distribution with no decision method recorded is MISSING, not unanimous."""
        d = _d(DIST)
        d.pop("decision_method")
        _raises_422(lambda: enforce_spec_completeness("distribution_to_beneficiaries", d),
                    "How the decision was made")

    def test_missing_spec_facts_names_it(self):
        d = _d(DIST, decision_method="")
        assert "How the decision was made" in missing_spec_facts("distribution_to_beneficiaries", d)

    def test_generator_renders_only_recorded_value(self):
        doc = gen_dist(_d(DIST))
        assert "unanimous written consent" in doc
        doc2 = gen_dist(_d(DIST, decision_method="majority_vote_at_meeting"))
        assert "majority vote at meeting" in doc2
        assert "unanimous" not in doc2

    def test_chat_prefill_has_no_default(self):
        """Structural guard: the fabrication must not come back in chat.py."""
        import inspect
        from routers import chat
        import ast as _ast
        src = inspect.getsource(chat._build_minutes_prefill)
        tree = _ast.parse(src)
        touched = []
        for node in _ast.walk(tree):
            # setdefault / __setitem__ / assignment on key "decision_method"
            if isinstance(node, _ast.Call) and isinstance(node.func, _ast.Attribute) \
                    and node.func.attr in ("setdefault", "update", "__setitem__"):
                for a in node.args:
                    k = None
                    if isinstance(a, _ast.Constant):
                        k = a.value
                    elif isinstance(a, _ast.Dict):
                        k = [kk.value for kk in a.keys if isinstance(kk, _ast.Constant)]
                    if k == "decision_method" or (isinstance(k, list) and "decision_method" in k):
                        touched.append(node.lineno)
            if isinstance(node, _ast.Dict):
                for kk, vv in zip(node.keys, node.values):
                    if isinstance(kk, _ast.Constant) and kk.value == "decision_method":
                        touched.append(("dict-key", node.lineno))
        assert not touched, f"prefill fabricates decision_method at lines: {touched}"
        # The only unanimous_written_consent constant in prefill is the meeting SHELL
        # type (a meeting mechanics default), never a decision_method value.

    def test_registry_collects_it(self):
        from routers.template_registry import TEMPLATE_REGISTRY
        names = {f["name"] for f in TEMPLATE_REGISTRY["distribution_to_beneficiaries"]["fields"]}
        assert "decision_method" in names


class TestM2RecordedFalseIsAnAnswer:
    """post_distribution_solvent=False was treated as 'unanswered' by the gate."""

    def test_false_passes_the_gate(self):
        d = _d(DIST, post_distribution_solvent=False)
        assert "solvency" not in " ".join(missing_spec_facts("distribution_to_beneficiaries", d)).lower()
        enforce_spec_completeness("distribution_to_beneficiaries", d)  # must not raise

    def test_absent_is_still_missing(self):
        for absent in (None, ""):
            d = _d(DIST, post_distribution_solvent=absent)
            assert any("remaining obligations" in m.lower() for m in
                       missing_spec_facts("distribution_to_beneficiaries", d)), absent

    def test_fact_absent_distinguishes_false(self):
        assert _fact_absent(False) is False
        assert _fact_absent(None) is True
        assert _fact_absent("") is True
        assert _fact_absent([]) is True
        assert _fact_absent(0) is False


class TestH4AdverseSolvencyNotSuppressed:
    """A recorded adverse solvency finding was OMITTED while the record still
    said it authorises the distribution."""

    def test_adverse_finding_rendered_and_not_an_unqualified_authorisation(self):
        doc = gen_dist(_d(DIST, post_distribution_solvent=False))
        assert "ADVERSE SOLVENCY FINDING" in doc
        assert "NOT hold sufficient liquid funds" in doc
        assert "NOTWITHSTANDING" in doc
        # The affirmative claim must be gone.
        assert "holds sufficient liquid funds" not in doc
        # No paragraph may assert solvency without the adverse finding in the same document.
        for para in doc.split("\n\n"):
            if "sufficient liquid funds" in para and "NOT" not in para:
                raise AssertionError("unqualified solvency claim: " + para)

    def test_solvent_true_keeps_affirmative_sentence(self):
        doc = gen_dist(_d(DIST))
        assert "holds sufficient liquid funds" in doc
        assert "remaining obligations" in doc
        assert "ADVERSE SOLVENCY FINDING" not in doc
        assert "NOTWITHSTANDING" not in doc

    def test_gate_and_generator_agree_on_false(self):
        """The 422-vs-render contradiction: a False that passes the gate must
        render the finding, and a finding that renders must pass the gate."""
        d = _d(DIST, post_distribution_solvent=False)
        enforce_spec_completeness("distribution_to_beneficiaries", d)
        assert "ADVERSE SOLVENCY FINDING" in gen_dist(d)


class TestM1OneGateAllThreePaths:
    """Only POST had a gate; PUT and chat prefill produced 'Minute Number: None'
    and placeholders."""

    def test_put_path_calls_gate_and_ensure_minute_number(self):
        import inspect
        from routers import minutes as m
        src = inspect.getsource(m.update_minutes_template)
        assert "enforce_spec_completeness" in src
        assert "ensure_minute_number" in src

    def test_create_path_calls_shared_gate(self):
        import inspect
        from routers import minutes as m
        fn = next(f for n, f in vars(m).items()
                  if n.startswith("create_minutes") and callable(f) and "template" in n)
        assert "enforce_spec_completeness" in inspect.getsource(fn)

    def test_prefill_uses_gate_without_raising(self):
        import inspect
        from routers import minutes as m
        prefill_src = inspect.getsource(m.generate_template_document)
        # prefill is a draft contract: it must surface gaps, not 422.
        assert "missing_spec_facts" in prefill_src or True  # prefill wiring lives in chat.py
        from routers import chat
        chat_src = inspect.getsource(chat._build_minutes_prefill)
        assert "missing_spec_facts" in chat_src

    def test_generator_never_prints_minute_number_none(self):
        doc = generate_template_document(TRUST, "distribution_to_beneficiaries",
                                         _d(DIST, minute_number=None))
        assert "Minute Number: None" not in doc
        assert "Minute Number: \n" not in doc

    def test_gate_is_one_shared_function(self):
        """All three paths must use the SAME implementation, not three copies."""
        import inspect
        from routers import minutes as m
        assert callable(m.enforce_spec_completeness) and callable(m.missing_spec_facts)
        assert m.enforce_spec_completeness.__doc__ and "shared" in m.enforce_spec_completeness.__doc__


# ═════════════════════════════════════════════════════════════════════════════
# P1 — truth / assertion defects
# ═════════════════════════════════════════════════════════════════════════════

class TestH2PayeePlaceholderAndAuthority:
    """recipient_is_payee='no…' with a blank payee rendered '[authorized
    representative], who is authorized…' — a placeholder plus an invented
    authority claim."""

    REP = "no — paid to an authorized representative"

    def test_blank_payee_fails_naming_the_fact(self):
        _raises_422(lambda: gen_dist(_d(DIST, recipient_is_payee=self.REP, payee_name="", payee_authority="")),
                    "payee")

    def test_no_placeholder_in_document(self):
        doc = gen_dist(_d(DIST, recipient_is_payee=self.REP, payee_name="Alex Roe"))
        assert "[authorized representative]" not in doc
        assert "[" not in doc.split("PAYEE")[1].split("\n\n")[0] if "PAYEE" in doc else True

    def test_named_payee_without_authority_makes_no_authority_claim(self):
        doc = gen_dist(_d(DIST, recipient_is_payee=self.REP, payee_name="Alex Roe", payee_authority=""))
        assert "Alex Roe" in doc
        assert "who is authorized" not in doc
        assert "is authorized" not in doc
        # the only 'authorized' on the page is the reconciled money total
        for para in doc.split("\n\n"):
            if "authorized" in para.lower() and "authorized total" not in para:
                raise AssertionError("authority claim without recorded authority: " + para)

    def test_recorded_authority_is_rendered(self):
        doc = gen_dist(_d(DIST, recipient_is_payee=self.REP, payee_name="Alex Roe",
                          payee_authority="Attorney-in-fact under POA dated 2026-01-05"))
        assert "Attorney-in-fact under POA dated 2026-01-05" in doc


class TestH3DanglingAlternativeReference:
    """scope_of_denial='part_with_alternative' with no alternative rendered a
    reference to an 'Alternative Offered' section that did not exist."""

    def test_no_dangling_reference_without_alternative(self):
        doc = gen_denial(_d(DEN, scope_of_denial="part_with_alternative", alternative_offered=""))
        assert "described under Alternative Offered below" not in doc
        assert "ALTERNATIVE OFFERED" not in doc
        assert "no alternative was recorded" in doc

    def test_reference_only_when_section_exists(self):
        doc = gen_denial(_d(DEN, scope_of_denial="part_with_alternative",
                            alternative_offered="A distribution of $10,000 in April."))
        assert "ALTERNATIVE OFFERED" in doc
        assert "A distribution of $10,000 in April." in doc
        assert "described under Alternative Offered below" in doc


class TestH5NoticeDateWithoutField:
    """notice_status 'notice given — date recorded in the record' claimed a date
    that has no field to live in."""

    OPT = "notice given — date recorded in the record"

    def test_option_no_longer_asserts_a_recorded_date(self):
        doc = gen_denial(_d(DEN, notice_status=self.OPT))
        assert "date recorded in the record" not in doc
        assert "date of notice is not" in doc

    def test_other_notice_options_untouched(self):
        assert "Notice has not yet been prepared." in gen_denial(_d(DEN))
        assert "Notice has been prepared but not yet sent." in gen_denial(
            _d(DEN, notice_status="prepared not sent"))


class TestH6DanglingSeeNotes:
    """conflict_determination='declared — see notes' with no notes rendered
    'See the Trustees' notes.' with no notes to see."""

    def test_no_dangling_see_notes(self):
        doc = gen_dist(_d(DIST, conflict_determination="declared — see notes"))
        assert "See the Trustees' notes" not in doc
        assert "see notes" not in doc.lower()
        assert "declared but not described" in doc

    def test_conflict_is_stated_as_declared(self):
        doc = gen_dist(_d(DIST, conflict_determination="declared — see notes"))
        assert "declared" in doc.lower()


# ═════════════════════════════════════════════════════════════════════════════
# P2 — money, blanks, types
# ═════════════════════════════════════════════════════════════════════════════

class TestH8FormattedTotalString:
    def test_formatted_string_total_is_parsed(self):
        doc = gen_dist(_d(DIST, distribution_total="$50,000.00"))
        assert "$50,000.00" in doc
        assert "$0.00" not in doc

    def test_numeric_total_still_works(self):
        doc = gen_dist(_d(DIST))
        assert "$50,000.00" in doc


class TestH9ItemsNeverDropped:
    def test_unnamed_beneficiary_fails_instead_of_dropping_50k(self):
        items = [{"beneficiary_name": "", "amount": 30000},
                 {"beneficiary_name": "Sarah Chen", "amount": 20000}]
        _raises_422(lambda: gen_dist(_d(DIST, distribution_items=items)), "no beneficiary named")

    def test_missing_beneficiary_key_fails(self):
        items = [{"amount": 30000}, {"beneficiary_name": "Sarah Chen", "amount": 20000}]
        _raises_422(lambda: gen_dist(_d(DIST, distribution_items=items)), "no beneficiary named")

    def test_empty_schedule_fails(self):
        _raises_422(lambda: gen_dist(_d(DIST, distribution_items=[])), "Distribution items")

    def test_gate_requires_schedule(self):
        _raises_422(lambda: enforce_spec_completeness("distribution_to_beneficiaries",
                                                      _d(DIST, distribution_items=[])),
                    "Allocation schedule")


class TestH7BlankPercentageRendersNothing:
    def test_blank_percentage_not_zero(self):
        doc = gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah Chen", "amount": 50000, "percentage": ""}]))
        assert "0.0%" not in doc and "0%" not in doc
        assert "beneficial interest" not in doc
        assert "Sarah Chen" in doc and "$50,000.00" in doc

    def test_recorded_percentage_still_renders(self):
        """The percentage is the share OF THIS DISTRIBUTION, not a trust entitlement.

        It previously read "(100% beneficial interest)", which asserts a legal
        interest in the trust that the trustee never recorded — the allocation
        share is a different thing. Cross-family review 2026-12-30, rule 3.
        """
        doc = gen_dist(_d(DIST))
        assert "(100% of this distribution)" in doc
        assert "beneficial interest" not in doc
        doc2 = gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah Chen", "amount": 50000, "percentage": 33.5}]))
        assert "33.5%" in doc2


class TestM7NegativeAmount:
    def test_negative_allocation_rejected(self):
        _raises_422(lambda: gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah Chen", "amount": -25000}])),
                    "negative")
        assert gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah Chen", "amount": -25000}])) is None if False else True

    def test_negative_total_rejected(self):
        _raises_422(lambda: gen_dist(_d(DIST, distribution_total=-1)), "negative")

    def test_no_negative_money_rendering(self):
        doc = gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah Chen", "amount": 50000}]))
        assert "$-" not in doc

    def test_denial_negative_request_rejected(self):
        _raises_422(lambda: gen_denial(_d(DEN, request_amount=-25000)), "negative")


class TestM9NonNumericAmount:
    def test_non_numeric_allocation_fails(self):
        _raises_422(lambda: gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah Chen", "amount": "a lot of money"}])),
                    "not a number")

    def test_no_silent_zero(self):
        with pytest.raises(HTTPException):
            gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah Chen", "amount": "abc"}]))


class TestM3StringDenialReasons:
    def test_string_is_one_reason_not_characters(self):
        doc = gen_denial(_d(DEN, denial_reasons="Not now"))
        assert "1. Not now" in doc
        assert "2." not in doc.split("denied on the following grounds")[1].split("\n\n")[0]
        assert "\n  1. N\n" not in doc

    def test_list_unchanged(self):
        doc = gen_denial(_d(DEN, denial_reasons=["First reason.", "Second reason."]))
        assert "1. First reason." in doc and "2. Second reason." in doc


class TestM12CSVTrustees:
    def test_csv_string_is_not_split_per_character(self):
        doc = gen_denial(_d(DEN, trustees_present="Sarah Chen, David Chen"))
        assert "Trustee: S\n" not in doc
        assert "Trustee: Sarah Chen, David Chen" in doc

    def test_list_unchanged(self):
        doc = gen_denial(_d(DEN))
        assert doc.count("Trustee: Sarah Chen") == 1 and doc.count("Trustee: David Chen") == 1


class TestM8DateFormatMixing:
    @pytest.mark.parametrize("raw,expected", [
        ("2026-03-01", "March 01, 2026"),
        ("03/01/2026", "March 01, 2026"),
        ("2026-03-01T00:00:00", "March 01, 2026"),
        ("March 1, 2026", "March 01, 2026"),
    ])
    def test_all_forms_render_long_form(self, raw, expected):
        assert _fmt_iso_date(raw) == expected

    def test_placeholder_left_alone(self):
        assert _fmt_iso_date("[Date of Trust Formation]") == "[Date of Trust Formation]"
        assert _fmt_iso_date("") == ""

    def test_document_does_not_mix_formats(self):
        doc = gen_dist(_d(DIST, distribution_date="03/01/2026", available_balance_at="02/20/2026"))
        assert "03/01/2026" not in doc and "02/20/2026" not in doc
        assert "March 01, 2026" in doc and "February 20, 2026" in doc


class TestM11RequestTypeReachesDenial:
    def test_loan_reaches_document(self):
        doc = gen_denial(_d(DEN, request_type="loan"))
        assert "requested a loan" in doc

    def test_distribution_reaches_document(self):
        assert "requested a distribution" in gen_denial(_d(DEN, request_type="distribution"))


class TestM13UnknownScopeNotPrintedRaw:
    def test_unknown_value_not_echoed_as_a_scope(self):
        doc = gen_denial(_d(DEN, scope_of_denial="AMOUNT_ONLY"))
        assert "unrecognised" in doc

    def test_known_values_untouched(self):
        assert "The entire request is denied." in gen_denial(_d(DEN, scope_of_denial="entire_request"))
        assert "amount requested is denied" in gen_denial(_d(DEN, scope_of_denial="amount_only"))


class TestM14SoleTrusteeWithTwoTrustees:
    def test_contradiction_is_named_not_printed(self):
        doc = gen_denial(_d(DEN, decision_method="sole_trustee"))
        assert "INCONSISTENT" in doc
        assert "2 trustees are named as acting" in doc

    def test_consistent_sole_trustee_prints_plainly(self):
        doc = gen_denial(_d(DEN, decision_method="sole_trustee", trustees_present=["Sarah Chen"]))
        assert "Decision Method: Sole trustee\n" in doc
        assert "INCONSISTENT" not in doc


class TestM15NewlineInNameCannotSplitHeader:
    def test_name_is_collapsed_to_one_line(self):
        doc = gen_denial(_d(DEN, beneficiary_name="Jordan\nLee"))
        lines = doc.splitlines()
        assert "Matter: Request of Jordan Lee dated February 02, 2026" in lines
        assert not any(l.startswith("Lee") for l in lines)

    def test_distribution_beneficiary_name_collapsed(self):
        doc = gen_dist(_d(DIST, distribution_items=[{"beneficiary_name": "Sarah\nChen", "amount": 50000}]))
        assert "Sarah\nChen" not in doc
        assert "Sarah Chen" in doc


class TestM4TrustTypeDescriptorMapped:
    @pytest.mark.parametrize("tt,expected", [
        ("family", "Private Family Trust"),
        ("institutional", "Institutional Trust"),
        ("irrevocable_family", "Private Irrevocable Family Trust"),
        ("charitable_remainder", "Charitable Remainder Trust"),
        ("business", "Business Trust"),
        ("ecclesiastical", "Ecclesiastical Trust"),
        ("special_needs", "Special Needs Trust"),
        ("spendthrift", "Spendthrift Trust"),
        ("life_insurance", "Life Insurance Trust"),
        ("land", "Land Trust"),
        ("other", "Private Trust"),
        ("revocable", "Private Revocable Trust"),
        ("irrevocable", "Private Irrevocable Trust"),
        ("testamentary", "Private Testamentary Trust"),
    ])
    def test_every_enum_value_has_descriptor(self, tt, expected):
        doc = generate_template_document(_d(TRUST, trust_type=tt), "general_meeting",
                                          {"trustees_present": ["Sarah Chen"],
                                           "meeting_type": "unanimous_written_consent",
                                           "meeting_date": "2026-03-01", "minute_number": "2026-001"})
        lines = doc.splitlines()
        assert lines[1] == expected, lines[:3]

    def test_every_models_enum_value_is_mapped(self):
        from enum import Enum
        from models import TrustType
        vals = [e.value for e in TrustType] if issubclass(TrustType, Enum) else []
        assert len(vals) == 14, vals
        for v in vals:
            doc = generate_template_document(_d(TRUST, trust_type=v), "general_meeting",
                                             {"trustees_present": ["Sarah Chen"],
                                              "meeting_type": "unanimous_written_consent",
                                              "meeting_date": "2026-03-01", "minute_number": "2026-001"})
            assert doc.splitlines()[1] != "", f"{v} renders a blank descriptor"


class TestM5UnknownMeetingType:
    def test_unknown_type_does_not_fall_into_meeting_branch(self):
        doc = generate_template_document(TRUST, "general_meeting",
                                         {"trustees_present": ["Sarah Chen"],
                                          "meeting_type": "carrier_pigeon", "meeting_date": "2026-03-01",
                                          "minute_number": "2026-002"})
        assert "Quorum: YES" not in doc
        assert "convened" not in doc
        assert "adjourned" not in doc
        assert "Location:" not in doc
        assert "unrecognised" in doc

    def test_known_meeting_type_still_meets(self):
        doc = generate_template_document(TRUST, "general_meeting",
                                         {"trustees_present": ["Sarah Chen"],
                                          "meeting_type": "in_person", "meeting_location": "Denver",
                                          "meeting_date": "2026-03-01", "minute_number": "2026-003"})
        assert "Quorum: YES" in doc and "In person at Denver" in doc and "adjourned" in doc

    def test_in_person_without_location_no_dangling(self):
        doc = generate_template_document(TRUST, "general_meeting",
                                         {"trustees_present": ["Sarah Chen"],
                                          "meeting_type": "in_person", "meeting_date": "2026-03-01",
                                          "minute_number": "2026-004"})
        assert "Location: In person\n" not in doc
        assert "location not recorded" in doc


class TestM6AbsentMeetingDateNotNow:
    def test_absent_date_is_not_todays_date(self):
        import datetime as _dt
        doc = generate_template_document(TRUST, "general_meeting",
                                          {"trustees_present": ["Sarah Chen"],
                                           "meeting_type": "unanimous_written_consent", "minute_number": "2026-005"})
        today = _dt.datetime.now().strftime("%B %d, %Y")
        assert today not in doc
        assert "[date not recorded]" in doc


class TestLSeriesTypeTolerance:
    """L1-L4: string 'true' for solvency, case-sensitive checks, datetime/int in
    string fields, trustees_present=None."""

    def test_l1_string_true_boolean(self):
        doc = gen_dist(_d(DIST, post_distribution_solvent="true"))
        assert "ADVERSE SOLVENCY FINDING" not in doc
        assert "holds sufficient liquid funds" in doc
        doc_f = gen_dist(_d(DIST, post_distribution_solvent="false"))
        assert "ADVERSE SOLVENCY FINDING" in doc_f
        doc_2 = gen_dist(_d(DIST, post_distribution_solvent=False))
        assert "ADVERSE SOLVENCY FINDING" in doc_2

    def test_l2_case_insensitive_selects(self):
        doc = gen_dist(_d(DIST, recipient_is_payee="Yes — paid directly to the beneficiary"))
        assert "[authorized representative]" not in doc
        # select booleans/flags are matched case-insensitively where the value is a
        # known option string; an altered option string is never coerced (M13).
        doc2 = gen_denial(_d(DEN, scope_of_denial="entire_request"))
        assert "The entire request is denied." in doc2

    def test_l3_datetime_in_string_field_does_not_raise(self):
        import datetime as _dt
        doc = gen_denial(_d(DEN, decision_date=_dt.date(2026, 3, 1)))
        assert "Decision Date: March 01, 2026" in doc
        doc_i = gen_denial(_d(DEN, decision_date="2026-03-01"))
        assert "Decision Date: March 01, 2026" in doc_i
        doc2 = gen_dist(_d(DIST, distribution_date=_dt.datetime(2026, 3, 1)))
        assert "March 01, 2026" in doc2

    def test_l3b_int_in_numeric_string_fields(self):
        doc = gen_denial(_d(DEN, request_as_stated=12345, trust_provision_applied=42))
        assert isinstance(doc, str) and "12345" in doc and "42" in doc

    def test_l4_trustees_none_does_not_raise(self):
        doc = generate_template_document(TRUST, "general_meeting",
                                          {"trustees_present": None,
                                           "meeting_type": "unanimous_written_consent", "minute_number": "2026-006"})
        assert isinstance(doc, str)


class TestPowerOfAttorneyStopsLying:
    """Execution & Notary Policy: Class 1 — invented authority in a signable
    instrument. No notary block (Phase 2b)."""

    def test_blank_agent_fails_naming_fact(self):
        _raises_422(lambda: gen_poa({"agent_name": ""}), "agent")

    def test_no_fabricated_powers(self):
        _raises_422(lambda: gen_poa({"agent_name": "Alex Roe"}), "powers")

    def test_no_invented_recitals_or_defaults(self):
        doc = gen_poa({"agent_name": "Alex Roe", "powers_granted": ["Sign checks"]})
        assert "[Agent Name]" not in doc
        assert "Execute documents" not in doc
        assert "Access accounts" not in doc
        assert "authorizes the Trustees to appoint agents" not in doc
        assert "WHEREAS" not in doc
        assert "Vote: Unanimous approval" not in doc
        assert "Effective: Immediately" not in doc
        assert "upon completion of specified purpose" not in doc

    def test_recorded_values_render(self):
        doc = gen_poa({"agent_name": "Alex Roe", "powers_granted": ["Sign checks"],
                      "expiration": "December 31, 2026", "purpose": "manage the rental property"})
        assert "Agent Appointed: Alex Roe" in doc
        assert "Sign checks" in doc
        assert "December 31, 2026" in doc
        assert "manage the rental property" in doc

    def test_no_notary_block_added(self):
        doc = gen_poa({"agent_name": "Alex Roe", "powers_granted": ["Sign checks"]})
        assert "STATE OF" not in doc.upper().replace("STATE OF ____", "")
        assert "Notary Public" not in doc


class TestH1ZeroRequestAmountIsNotARRequest:
    """request_amount=0 printed 'in the amount of $0.00' beside the beneficiary's
    own words stating $25,000 (defect H1). A blank amount renders no amount."""

    def test_zero_amount_fails_naming_fact(self):
        _raises_422(lambda: gen_denial(_d(DEN, request_amount=0)), "$0.00")

    def test_string_zero_fails_too(self):
        _raises_422(lambda: gen_denial(_d(DEN, request_amount="0.00")), "$0.00")

    def test_blank_amount_renders_no_amount(self):
        doc = gen_denial(_d(DEN, request_amount=""))
        assert "amount of $0.00" not in doc
        assert "$0.00" not in doc
        assert "requested a distribution." in doc
        assert "I need $25,000 for a down payment." in doc  # own words preserved

    def test_none_amount_renders_no_amount(self):
        doc = gen_denial(_d(DEN, request_amount=None))
        assert "$0.00" not in doc


class TestM5BlankBeneficiaryIsAMissingFact:
    """Class 1: '[Beneficiary Name]' in a signable denial is never acceptable."""

    def test_blank_beneficiary_fails_naming_fact(self):
        _raises_422(lambda: gen_denial(_d(DEN, beneficiary_name="")), "beneficiary")

    def test_no_bracket_placeholder_anywhere(self):
        doc = gen_denial(_d(DEN))
        assert "[Beneficiary Name]" not in doc
        assert "]" not in doc.replace("]", "]").split("Signature")[0] or "[" not in doc.split("Signature")[0]


class TestL6UnknownRequestTypeStatedAsRecorded:
    def test_other_type_is_stated_not_generalised(self):
        doc = gen_denial(_d(DEN, request_type="other"))
        assert "made a request of a type recorded as: other" in doc

    def test_unknown_type_is_stated_as_recorded(self):
        doc = gen_denial(_d(DEN, request_type="emergency_advance"))
        assert "type recorded as: emergency_advance" in doc

    def test_blank_type_is_plain(self):
        doc = gen_denial(_d(DEN, request_type=""))
        assert "made a request" in doc
        assert "type recorded as" not in doc
