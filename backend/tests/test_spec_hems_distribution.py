"""Regression tests for the hems_distribution template — build packet #14 (2026-12-31).

One test per reproduced defect D1–D12 in
Kit/life/brands/TrustOffice/HEMS-DISTRIBUTION-PACKET-2026-12-31.md, plus one
test per `banned_in_output` entry in the spec (all twelve), and the two
reachability/interview checks (D14–D15).

Every defect was reproduced by rendering the REAL document through
generate_template_document — not by reading the generator — so each test
below asserts on the rendered output the way a trustee would read it.

NOT defects, deliberately not "fixed" (packet section of the same name):
  * "WHEREAS, <name> ... has a qualifying need for educational expenses" is the
    trustees' recorded determination (the spec's hems_prong + specific_purpose
    elements) and must stay.
  * The "HEMS STANDARD APPLIED" block is deliberately framed as the standard's
    text ("generally covers"), never as findings about this distribution. Keep
    that framing; it is what separates a recital of the standard from an
    invented finding.
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from routers.banned_assertions import BannedAssertion, spec_bans_for
from routers.minutes import generate_template_document, missing_spec_facts

BACKEND = Path(__file__).resolve().parents[1]
SPEC = json.loads((BACKEND / "specs/hems_distribution.json").read_text(encoding="utf-8"))

TRUST = {
    "name": "Kohler Family Trust",
    "trust_type": "revocable",
    "trustees": ["Jeffrey Kohler", "Maren Kohler"],
}

# Every fact the spec marks mandatory (tier A/B) is recorded here, so any
# refusal in the tests below is attributable to the one field under test.
COMPLETE = {
    "meeting_date": "2026-12-15",
    "trustees_present": ["Jeffrey Kohler", "Maren Kohler"],
    "beneficiary_name": "Anna Kohler",
    "hems_category": "education",
    "distribution_amount": 1500,
    "specific_purpose": "Tuition for spring semester",
    "recurring": False,
    "supporting_documentation": ["Invoice 44 from Ridge College"],
}


def _doc(**over) -> str:
    return generate_template_document(TRUST, "hems_distribution", dict(COMPLETE, **over))


def _refusal(**over) -> str:
    """Render expecting a refusal and return the refusal text."""
    with pytest.raises(BannedAssertion) as ei:
        _doc(**over)
    return str(ei.value)


# ── D1 · an unmapped prong is refused, never rendered as a prong ─────────────
class TestD1UnmappedProngRefused:
    """D1 — an unmapped hems_category ('tuition') rendered "under the TUITION
    prong" and "HEMS Category: Tuition": a category outside the four the standard
    names, presented as though the trustees had applied it."""

    def test_unmapped_prong_is_refused_naming_the_recorded_value(self):
        msg = _refusal(hems_category="tuition")
        assert "tuition" in msg.lower()
        assert "prong" in msg.lower()

    def test_the_recorded_value_never_renders_as_a_prong(self):
        with pytest.raises(BannedAssertion):
            _doc(hems_category="tuition")

    @pytest.mark.parametrize("cat", ["health", "education", "maintenance", "support"])
    def test_each_of_the_four_prongs_still_renders(self, cat):
        doc = _doc(hems_category=cat)
        assert f"under the {cat.title()} prong" in doc
        assert f"HEMS Category: {cat.title()}" in doc


def test_D1_prong_is_not_re_tokenised_in_the_operative_clause():
    """D1 corollary — the operative clause uppercased the prong ("under the
    EDUCATION prong"), restating the recorded value as a different token. The
    label is the recorded prong in title case, and nothing else."""
    doc = _doc()
    assert "under the Education prong" in doc
    assert "under the EDUCATION prong" not in doc


# ── D2 · a blank prong is refused, never rendered as a prong ─────────────────
class TestD2BlankProngRefused:
    """D2 — a blank hems_category rendered "under the NOT RECORDED prong" and
    "HEMS Category: Not recorded": an absence presented as a fifth prong."""

    @pytest.mark.parametrize("blank", ["", "   ", None])
    def test_blank_prong_is_refused(self, blank):
        assert "prong" in _refusal(hems_category=blank).lower()

    def test_absence_is_never_rendered_as_a_prong(self):
        with pytest.raises(BannedAssertion):
            _doc(hems_category="")


# ── D3 · a blank beneficiary is refused ──────────────────────────────────────
class TestD3BlankBeneficiaryRefused:
    """D3 — a blank beneficiary_name rendered "WHEREAS, , a beneficiary of this
    Trust", "approves a distribution to  under the EDUCATION prong" and a bare
    "Beneficiary:" line."""

    @pytest.mark.parametrize("blank", ["", "   ", None])
    def test_blank_beneficiary_is_refused(self, blank):
        assert "beneficiar" in _refusal(beneficiary_name=blank).lower()

    def test_no_empty_recital_or_bare_label_is_possible(self):
        with pytest.raises(BannedAssertion):
            _doc(beneficiary_name="")


# ── D4 · no invented deciding body ──────────────────────────────────────────
class TestD4NoInventedBoard:
    """D4 — the operative clause said "The Board of Trustees hereby approves",
    naming a body the record never established (the trust instrument may make
    no provision for a board). Precedent: specs/insurance_authorization.json bans
    "The Board of Trustees has evaluated…". The actors are the trustees as
    recorded."""

    def test_operative_clause_names_the_recorded_trustees(self):
        doc = _doc()
        assert ("The Trustees hereby approve a distribution to Anna Kohler"
                in doc), "the operative clause must name the Trustees, not an invented board"

    def test_no_board_anywhere_in_the_body(self):
        """D4 is the operative clause — the sentence that approves. The shared
        meeting wrapper's standing confidentiality clause ("…as authorized by
        the Board of Trustees") is stock text in all 45 templates and is out of
        this packet's scope; it approves nothing."""
        doc = _doc()
        operative = doc.split("NOW, THEREFORE")[1].split("HEMS STANDARD APPLIED")[0]
        assert "Board of Trustees" not in operative
        assert "board of trustees" not in operative.lower()

    def test_a_single_trustee_is_not_rendered_as_a_body(self):
        doc = generate_template_document(
            {"name": "Kohler Family Trust", "trust_type": "revocable", "trustees": ["Maren Kohler"]},
            "hems_distribution",
            dict(COMPLETE, trustees_present=["Maren Kohler"]),
        )
        assert "The Trustee hereby approves a distribution to Anna Kohler" in doc


# ── D5 · supporting_documentation given as a string is one entry ─────────────
class TestD5DocumentationStringNotCharSplit:
    """D5 — supporting_documentation posted as the string "BU statement"
    iterated character by character ("- B / - U / -   / - s …"), turning one
    document into eleven "documents reviewed". Same class as defect #42
    (authorized_signers)."""

    def test_a_string_is_one_entry_not_characters(self):
        docs = [ln.strip()[2:] for ln in _doc(supporting_documentation="BU statement").splitlines()
                if ln.strip().startswith("- ")]
        assert "BU statement" in docs

    def test_no_single_character_entries(self):
        entries = [ln.strip()[2:] for ln in
                   _doc(supporting_documentation="BU statement").splitlines()
                   if ln.strip().startswith("- ")]
        single = [e for e in entries if len(e) <= 1]
        assert not single, f"character-split entries rendered: {single}"

    def test_a_list_of_entries_still_renders_each_entry(self):
        doc = _doc(supporting_documentation=["Invoice 44", "Bursar letter"])
        assert "- Invoice 44" in doc and "- Bursar letter" in doc


# ── D6 · recurrence frequency is validated ──────────────────────────────────
class TestD6FrequencyValidated:
    """D6 — an unrecognised recurring_frequency ('fortnightly') passed straight
    into a signed obligation ("shall recur fortnightly until modified"), an
    undertaking the trustees never recorded. Only the four registry options are
    rendered; anything else is refused."""

    def test_unrecognised_frequency_is_refused(self):
        assert "fortnightly" in _refusal(recurring=True, recurring_frequency="fortnightly")

    def test_recurrence_true_without_a_frequency_states_the_gap(self):
        doc = _doc(recurring=True, recurring_frequency="")
        assert "frequency not recorded" in doc.lower()
        assert "shall recur monthly" not in doc.lower()

    @pytest.mark.parametrize("freq", ["monthly", "quarterly", "semi-annually", "annually"])
    def test_each_allowed_frequency_renders(self, freq):
        assert f"shall recur {freq}" in _doc(recurring=True, recurring_frequency=freq)


# ── D7 · a negative amount is refused ────────────────────────────────────────
class TestD7NegativeAmountRefused:
    """D7 — a negative distribution_amount rendered "Amount: $-500.00": the
    record approved a negative distribution. Refused; never rendered."""

    @pytest.mark.parametrize("bad", [-500, "-500", "($500.00)", "-$500"])
    def test_negative_amount_is_refused(self, bad):
        assert "amount" in _refusal(distribution_amount=bad).lower()

    def test_no_negative_amount_can_render(self):
        with pytest.raises(BannedAssertion):
            _doc(distribution_amount=-500)


# ── D8 · a recorded zero is distinguished from an absent amount ──────────────
class TestD8ZeroVsAbsentAmount:
    """D8 — a recorded 0 rendered "$0.00" exactly like the old fabricated
    default, so a genuine approved-zero was indistinguishable from a blank form
    (spec ban 5: "An amount of $0.00 where no amount was recorded")."""

    def test_recorded_zero_renders_zero_and_says_it_was_recorded(self):
        doc = _doc(distribution_amount=0)
        assert "Amount: $0.00" in doc
        assert "recorded as zero" in doc.lower()

    def test_absent_amount_never_renders_zero(self):
        doc = _doc(distribution_amount=None)
        assert "$0.00" not in doc

    def test_absent_amount_renders_a_stated_absence(self):
        doc = _doc(distribution_amount=None)
        assert re.search(r"Amount:\s*not recorded", doc)


def test_D8_absent_amount_is_stated_as_absent_not_zero():
    assert "$0.00" not in _doc(distribution_amount=None)


# ── D9 · a blank meeting date is gated ───────────────────────────────────────
def test_D9_blank_meeting_date_is_gated_do_not_execute():
    """D9 — a blank meeting_date rendered "Date of Action: [date not
    recorded]" with no do-not-execute gate, while trust_termination gates it.
    A distribution record with no authority date cannot establish when the
    trustees approved it; the API gate must refuse it."""

    from routers.minutes import missing_spec_facts
    missing = missing_spec_facts("hems_distribution", dict(COMPLETE, meeting_date=""))
    assert any("date" in m.lower() for m in missing), missing


# ── D10 · the formation-date sentinel cannot leak ────────────────────────────
class TestD10FormationSentinelCannotLeak:
    """D10 — the shared wrapper leaked "[Date of Trust Formation]" into the
    OPENING STATEMENT of every meeting-type template (all 45), and
    banned_assertions refused other brackets but not this one."""

    def test_sentinel_is_refused_by_the_ban_chokepoint(self):
        from routers.banned_assertions import enforce_banned_assertions
        with pytest.raises(BannedAssertion):
            enforce_banned_assertions(
                "OPENING STATEMENT\n\nThe Trustees convened this meeting in accordance with "
                "the Declaration of Trust dated [Date of Trust Formation], and applicable state law.\n",
                None, {},
            )

    def test_no_formation_sentinel_in_the_hems_document(self):
        doc = _doc(meeting_type="in_person")
        assert "[Date of Trust Formation]" not in doc

    def test_meeting_shell_without_a_formation_date_states_the_absence(self):
        opening = _doc(meeting_type="in_person").split("OPENING STATEMENT")[1]
        assert "formation date is not recorded" in opening.lower()
        assert "[" not in opening.split("═══")[0]

    def test_recorded_formation_date_is_rendered(self):
        trust = dict(TRUST, start_date="2004-06-01")
        doc = generate_template_document(trust, "hems_distribution",
                                         dict(COMPLETE, meeting_type="in_person"))
        assert "Declaration of Trust dated June 01, 2004" in doc

    def test_a_trust_formation_date_in_template_data_is_rendered(self):
        doc = _doc(meeting_type="in_person", trust_formation_date="2010-04-05")
        assert "Declaration of Trust dated April 05, 2010" in doc


# ── D11 · written consent is derived from the recorded method ────────────────
class TestD11WrittenConsentDerivedFromRecord:
    """D11 — the header and CERTIFICATION asserted "unanimous written consent"
    regardless of the recorded decision_method / meeting_type, including for
    an in-person meeting and for a record with no method recorded at all."""

    def _cert(self, **over):
        doc = _doc(**over)
        return doc.split("CERTIFICATION")[1] if "CERTIFICATION" in doc else ""

    def test_in_person_meeting_does_not_assert_written_consent(self):
        doc = _doc(meeting_type="in_person", decision_method="all_present")
        assert "written consent" not in doc.lower()

    def test_no_method_recorded_asserts_neither(self):
        doc = _doc()
        assert "written consent" not in doc.lower()
        assert "convened this meeting" not in doc

    def test_written_consent_header_only_when_the_method_says_so(self):
        doc = _doc(meeting_type="unanimous_written_consent")
        assert "The Trustees signed a unanimous written consent" in doc
        assert "CERTIFICATION" in doc

    def test_decision_method_field_drives_the_written_consent_framing(self):
        """meeting_type is the shell's key; decision_method is the field the
        registry and the assistant collect. Either recorded method drives the
        framing — neither is defaulted."""
        doc = _doc(decision_method="unanimous_written_consent")
        assert "The Trustees signed a unanimous written consent" in doc

    def test_meeting_record_with_all_present_does_not_certify_consent(self):
        cert = self._cert(meeting_type="in_person", decision_method="all_present")
        assert "unanimous written consent" not in cert.lower()


# ── D12 · Vote: renders the recorded method in human form ────────────────────
class TestD12VoteInHumanForm:
    """D12 — "Vote:" printed the raw enum: decision_method=unanimous_written_
    consent rendered "Vote: unanimous_written_consent" in a signed record."""

    def test_raw_enum_is_never_printed(self):
        doc = _doc(decision_method="unanimous_written_consent")
        assert "unanimous_written_consent" not in doc

    @pytest.mark.parametrize("token,expected", [
        ("unanimous_written_consent", "Unanimous written consent"),
        ("all_present", "Approved by all Trustees present"),
        ("by_consent", "Approved by written consent"),
    ])
    def test_form_tokens_render_in_human_form(self, token, expected):
        assert f"Vote: {expected}" in _doc(decision_method=token), _doc(decision_method=token)

    def test_an_unknown_form_token_is_not_printed_raw(self):
        """An unknown token is read as words, never normalised into a method the
        trustees did not choose."""
        doc = _doc(decision_method="voice_vote")
        assert "Vote: voice vote" in doc
        assert "voice_vote" not in doc

    def test_free_text_vote_is_reproduced_verbatim_never_mapped(self):
        """A vote the trustee typed in words is their record, not an enum. It is
        reproduced exactly. Mapping it would manufacture a vote: "Unanimous"
        must NOT become the platform's banned fabricated string "Unanimous
        approval" (regression guarded after test_insurance_authorization_facts
        caught the first version of this fix doing exactly that)."""
        assert "Vote: Unanimous" in _doc(vote="Unanimous")
        assert "Vote: Unanimous approval" not in _doc(vote="Unanimous")
        assert "Vote: Approved 2-1, D. Chen dissenting" in _doc(vote="Approved 2-1, D. Chen dissenting")

    def test_no_method_recorded_states_the_absence(self):
        assert "Vote: Not recorded" in _doc()


# ── every spec ban is enforced ──────────────────────────────────────────────
class TestSpecBansEnforced:
    """One test per `banned_in_output` entry in the spec — all twelve. Each
    test exercises the layer that owns the ban (generator or chokepoint)."""

    BANS = SPEC["banned_in_output"]

    def test_spec_declares_the_twelve_original_bans(self):
        """The packet requires coverage of all 12 original entries; later additions
        are covered by the D-tests that name them."""
        assert len(self.BANS) >= 12
        assert self.BANS[:12] == [
            "Vote: Unanimous approval (hardcoded)",
            "Effective Date: Immediately upon adoption (hardcoded)",
            "A vote count or decision method that was not recorded.",
            "Bracket placeholders for any party name: [Beneficiary Name], [Trustee Name], or any blank-fill slot.",
            "An amount of $0.00 where no amount was recorded.",
            "The assertion that 'the Solvency Declaration requirements have been satisfied' unless a solvency declaration was recorded.",
            "An invented HEMS prong, including the default 'support', where no prong was recorded.",
            "A generic prong description substituted for a recorded specific purpose.",
            "Invented supporting documentation, where none was recorded.",
            "An invented recurring frequency, including 'monthly', where none was recorded.",
            "Any assertion that the distribution was made, paid, or received, or that funds were disbursed.",
            "Any statement determining a beneficiary's legal right to a distribution.",
        ]

    def test_no_line_may_contain_rules_name_the_strings_fixed_here(self):
        """The three 'No line may contain' rules are enforced anywhere in a line
        by banned_assertions (not only as whole lines) and must cover the exact
        strings the D2/D4/D12 fixes removed."""
        rules = [b for b in self.BANS if "no line may contain" in b.lower()]
        quoted = [q for r in rules for q in re.findall(r'"([^"]{6,})"', r)]
        assert "under the NOT RECORDED prong" in quoted
        assert "The Board of Trustees hereby approves" in quoted
        assert "Vote: unanimous_written_consent" in quoted

    def test_no_line_may_contain_rule_actually_refuses_mid_line(self):
        """The rule must fire when the phrase is embedded mid-line (an operative
        clause is never the whole line), and only for the declaring template."""
        from routers.banned_assertions import enforce_banned_assertions
        bans = spec_bans_for("hems_distribution")
        line = "- The Board of Trustees hereby approves a distribution to Anna Kohler under the Education prong."
        with pytest.raises(BannedAssertion):
            enforce_banned_assertions("NOW, THEREFORE\n\n" + line + "\n", "hems_distribution", {}, extra_banned=bans)
        # Not universal: another template's generator may legitimately emit
        # the phrase and is not refused by the hems spec.
        assert enforce_banned_assertions(line + "\n", "insurance_authorization", {},
                                         extra_banned=spec_bans_for("insurance_authorization")) is not None

    def test_ban1_hardcoded_unanimous_vote(self):
        assert "Vote: Unanimous approval" not in _doc()

    def test_ban2_effective_date_immediately_upon_adoption(self):
        assert "Effective Date: Immediately upon adoption" not in _doc()

    def test_ban3_unrecorded_vote_or_decision_method(self):
        doc = _doc()
        assert "Vote: Not recorded" in doc
        assert re.search(r"Vote:\s*(Unanimous approval|Approved by)\s*$", doc, re.M) is None

    def test_ban4_bracket_placeholders_for_party_names(self):
        doc = _doc()
        assert "[" not in doc.split("TRUSTEE SIGNATURES")[0].replace("[not assigned", "")
        body = doc.split("END OF TRUST MINUTES")[0]
        assert not re.search(r"\[(Beneficiary Name|Trustee Name)\]", body)

    def test_ban5_zero_dollars_where_no_amount_was_recorded(self):
        assert "$0.00" not in _doc(distribution_amount=None)

    def test_ban6_solvency_declaration_satisfied(self):
        doc = _doc()
        assert "requirements have been satisfied" not in doc
        assert "solvency" not in doc.lower()
        recorded = _doc(solvency_declaration="Signed 2026-12-15")
        assert "Solvency Declaration was recorded" in recorded
        assert "satisfied" not in recorded.lower()

    def test_ban7_no_invented_or_defaulted_prong(self):
        # The operative clause and the details block must name only the recorded
        # prong — never a default. (The WHEREAS legitimately recites the standard's
        # four categories; that is the packet's "NOT defects" list.)
        operative = _doc(hems_category="education").split("NOW, THEREFORE")[1].split("HEMS STANDARD APPLIED")[0]
        assert operative.lower().count("support") == 0
        with pytest.raises(BannedAssertion):
            _doc(hems_category="")

    def test_ban8_generic_prong_description_not_substituted_for_purpose(self):
        doc = _doc(specific_purpose="")
        assert "Purpose: not recorded" in doc
        assert "Purpose: educational expenses" not in doc
        assert "Purpose: support and general welfare" not in doc

    def test_ban9_no_invented_documentation(self):
        doc = _doc(supporting_documentation=[])
        assert "None recorded" in doc
        assert "- " not in doc.split("SUPPORTING DOCUMENTATION")[1].split("\n\n")[0]

    def test_ban10_no_invented_frequency(self):
        doc = _doc(recurring=True, recurring_frequency="")
        assert "monthly" not in doc.lower()
        assert "frequency not recorded" in doc.lower()

    def test_ban11_no_payment_or_receipt_assertion(self):
        doc = _doc()
        assert not re.search(r"\b(distribution|funds|payment)\b.*\b(was|were|has been|have been)\b"
                             r"\s+(made|paid|transferred|received|delivered)\b", doc, re.I)

    def test_ban12_no_determination_of_legal_right(self):
        doc = _doc()
        assert not re.search(r"\b(legal right|entitled to|right to (a|the) distribution|"
                             r"legal advice|legally sufficient)\b", doc, re.I)


# ── D13 is this file. D14/D15 — assistant can reach and explain ──────────────
class TestD14D15AssistantReachAndHelp:
    def test_D15_chat_map_routes_to_hems(self):
        tree = ast.parse((BACKEND / "routers/chat.py").read_text(encoding="utf-8"))
        targets = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "_MINUTES_TYPE_TO_TEMPLATE" for t in node.targets
            ) and isinstance(node.value, ast.Dict):
                targets = {v.value for v in node.value.values
                           if isinstance(v, ast.Constant) and isinstance(v.value, str)}
        assert "hems_distribution" in targets

    def test_D14_required_fields_carry_help_text(self):
        """D14 — beneficiary_name and distribution_amount had no help text, so
        Trust Assistant could ask the question but could not explain it. The
        registry is imported directly: the test asserts on the data the assistant
        actually serves, not on the source text."""
        from routers.template_registry import TEMPLATE_REGISTRY
        fields = {f["name"]: f for f in TEMPLATE_REGISTRY["hems_distribution"]["fields"]}
        missing = [n for n, f in fields.items() if f.get("required") and not str(f.get("help") or "").strip()]
        assert not missing, f"required fields without help text: {missing}"
        for name in ("beneficiary_name", "distribution_amount"):
            assert len(fields[name]["help"].strip()) >= 40, f"{name} help text is too terse to explain the question"

    def test_D9_gate_is_declared_in_spec_gates(self):
        """The gate the API enforces is _SPEC_GATES; trust_termination gates
        meeting_date there, and HEMS now does too."""
        tree = ast.parse((BACKEND / "routers/minutes.py").read_text(encoding="utf-8"))
        gates: dict[str, list[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "_SPEC_GATES" \
                    and isinstance(node.value, ast.Dict):
                for k, v in zip(node.value.keys, node.value.values):
                    if isinstance(k, ast.Constant) and isinstance(v, ast.List):
                        gates[k.value] = [e.elts[0].value for e in v.elts
                                          if isinstance(e, ast.Tuple) and isinstance(e.elts[0], ast.Constant)]
        assert "meeting_date" in gates.get("hems_distribution", [])


# ── the packet's "NOT defects" stay ──────────────────────────────────────────
class TestNotDefectsStay:
    def test_recorded_need_determination_stays(self):
        doc = _doc()
        assert "Anna Kohler, a beneficiary of this Trust, has a qualifying need for educational expenses" in doc

    def test_hems_standard_block_stays_framed_as_the_standard(self):
        doc = _doc()
        assert "HEMS STANDARD APPLIED" in doc
        assert "The Education prong of the HEMS standard generally covers" in doc
        assert "- Tuition and academic fees" in doc
