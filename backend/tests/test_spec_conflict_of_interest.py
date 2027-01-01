"""Regression tests for the conflict_of_interest template — build packet 2026-12-31.

One test per reproduced defect D1–D16 in the packet's defect register, as
corrected against UTC § 802(b), Catherwood Estate (1947) and the
charity-governance standard for trustee conflicts: co-trustee approval does not
cure a breach of the duty of loyalty, and the conflicted trustee must not take
part in the decision or vote and is not counted in the quorum.

Every defect was reproduced by rendering the REAL document through
generate_template_document — not by reading the generator — so each test below
asserts on the rendered output the way a trustee would read it.

The two-layer rule this file pins down:
  * generate_conflict_of_interest_content({}) must RENDER (state absences).
  * generate_template_document(...) must REFUSE (BannedAssertion) for the
    recusal facts that must not be defaulted.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from routers.banned_assertions import BannedAssertion, enforce_banned_assertions, spec_bans_for
from routers.minutes import generate_conflict_of_interest_content, generate_template_document, missing_spec_facts

BACKEND = Path(__file__).resolve().parents[1]
SPEC = json.loads((BACKEND / "specs/conflict_of_interest.json").read_text(encoding="utf-8"))

TRUST = {
    "name": "Whitfield Family Trust",
    "trustees": ["Dana Whitfield", "Ellen Whitfield", "Marcus Whitfield"],
}

# Every fact the spec marks mandatory is recorded here, so any refusal in the
# tests below is attributable to the one field under test.
COMPLETE = {
    "meeting_date": "2026-12-29",
    "trustees_present": ["Dana Whitfield", "Ellen Whitfield", "Marcus Whitfield"],
    "trustee_name": "Dana Whitfield",
    "conflict_type": "financial_interest",
    "description": "Dana Whitfield owns 60% of Whitfield Property Services LLC, the proposed manager.",
    "related_matter": "Renewal of the property-management agreement for 14 Larch Street",
    "disclosure_date": "2026-12-18",
    "disinterested_trustees_determination": "The two Trustees without the interest deferred the renewal to January.",
    "conflicted_trustee_withdrew": True,
    "conflicted_trustee_abstained": True,
    "conflicted_trustee_excluded_from_quorum": True,
    "conditions": "The conflicted Trustee may answer factual questions if asked.",
    "reasoning": "Competing quotes will show whether the fee is at market.",
    "deliberation_note": "Reviewed the fee schedule and the October complaints.",
    "vote": "Approved 2-0",
    "authority_basis": "Article 7.3 of the Declaration of Trust.",
}

# Every string that must never appear in any output of this template.
NEVER = [
    "is hereby WAIVED",
    "The conflict is hereby WAIVED",
    "authorized to participate in deliberations and voting",
    "The conflict is NOT waived",
    "Unanimous approval (excluding conflicted Trustee)",
    "in compliance with the Trustee's fiduciary duties",
    "have considered the disclosure and its implications",
    "shall be documented in the Trust records",
    "shall provide additional disclosures if circumstances change",
    "Future similar conflicts shall require separate disclosure",
    "Effective: Immediately",
]

# Bracket placeholders (D3). The shared shell's own do-not-execute brackets are
# asserted separately; none may appear in this template's body.
_BRACKET = re.compile(r"\[[^\]\n]{1,80}\]")


def _doc(**over) -> str:
    return generate_template_document(TRUST, "conflict_of_interest", dict(COMPLETE, **over))


def _content(**over) -> str:
    return generate_conflict_of_interest_content(dict(COMPLETE, **over))


def _refusal(**over) -> str:
    """Render expecting a refusal and return the refusal text."""
    with pytest.raises(BannedAssertion) as ei:
        _doc(**over)
    return str(ei.value)


# The record's own negative statement: the ONLY lines in a lawful document on
# which the words waived / cured / resolved may appear. They say the record
# makes no such finding. Anything else carrying those words is a finding.
_DISCLAIMER = re.compile(r"does not state that any conflict (has\n\s*been|was|has been)|been waived, cured or resolved\.", re.I)


def _waiver_assertions(doc: str) -> list[str]:
    """Lines that use waived/waiver/cured/resolved OUTSIDE the record's own
    disclaimer. Must be empty for every field combination."""
    guilty = []
    lines = doc.splitlines()
    for i, ln in enumerate(lines):
        if not re.search(r"waiv|cured|resolved", ln, re.I):
            continue
        window = ln if not ln.rstrip().endswith("has") else ln + " " + (lines[i + 1] if i + 1 < len(lines) else "")
        if _DISCLAIMER.search(window) or ln.strip().startswith("been waived, cured or resolved"):
            continue
        guilty.append(ln.strip())
    return guilty


def _brackets(doc: str) -> list[str]:
    """Bracket tokens other than the shell's own minute-number marker, which
    the hems regression suite also treats as accepted shell text."""
    body = doc.replace("[not assigned — regenerate to auto-number]", "")
    return [m.group(0) for m in _BRACKET.finditer(body)]


# ── The house rule: this record documents, it does not waive ──────────────────
class TestRecordDocumentsOnly:
    """A fully-populated record must not contain 'waived' or any authorisation
    for the conflicted trustee to deliberate or vote. The law does not permit
    co-trustees to confer that effect, so no field combination may produce it."""

    def test_complete_record_renders(self):
        assert "CONFLICT OF INTEREST DISCLOSURE" in _doc()

    def test_complete_record_never_says_waived(self):
        """The word 'waived' may appear only inside the record's own statement
        that it makes no such finding."""
        assert not _waiver_assertions(_doc())
        assert "waiver" not in _doc().lower()

    def test_complete_record_never_authorises_the_conflicted_trustee_to_vote(self):
        doc = _doc().lower()
        assert "authorized to participate" not in doc
        assert "authorized to vote" not in doc

    def test_complete_record_never_says_cured_or_resolved_as_a_finding(self):
        assert not _waiver_assertions(_doc())

    @pytest.mark.parametrize("phrase", NEVER)
    def test_no_forbidden_string_in_a_complete_record(self, phrase):
        assert phrase.lower() not in _doc().lower()

    # D1/D2 — even a record that says waiver_granted=True cannot produce a waiver.

    def test_legacy_waiver_true_cannot_produce_a_waiver(self):
        assert not _waiver_assertions(_doc(waiver_granted=True))

    def test_legacy_waiver_false_cannot_produce_recusal_language(self):
        doc = _doc(waiver_granted=False).lower()
        assert "the conflict is not waived" not in doc
        assert "shall recuse" not in doc

    def test_obsolete_disposition_token_renders_no_determination(self):
        """A leftover 'conflict_disposition' value from the earlier binary must
        not render as a determination of any kind."""
        doc = _doc(conflict_disposition="waived")
        assert "is hereby" not in doc.lower()
        assert "Waiver:" not in doc

    def test_complete_record_identifies_the_trust(self):  # D13
        doc = _doc()
        assert "Whitfield Family Trust" in doc
        assert doc.count("Whitfield Family Trust") >= 2  # header and footer

    def test_complete_record_has_an_authority_recital(self):  # D14
        doc = _doc()
        assert "Date of Action: December 29, 2026" in doc
        assert "TRUSTEES ACTING" in doc
        for name in ("Dana Whitfield", "Ellen Whitfield", "Marcus Whitfield"):
            assert name in doc

    def test_recorded_determination_is_rendered_verbatim(self):
        doc = _doc()
        assert ("The disinterested Trustees recorded: The two Trustees without the interest deferred the renewal "
                "to January.") in doc

    def test_absent_determination_is_a_stated_absence_in_the_content_builder(self):
        doc = _content(disinterested_trustees_determination="")
        assert "The disinterested Trustees recorded: not recorded" in doc

    def test_record_neither_certifies_compliance_nor_finds_best_interest(self):  # D7, D9
        doc = _doc()
        assert "does not find that the disclosure" in doc
        assert "in the best interest of the Trust" not in doc

    def test_best_interest_finding_appears_only_as_recorded_reasons(self):  # D9
        doc = _doc(reasoning="The Trustees recorded that deferral is in the best interest of the Trust.")
        assert "in the best interest of the Trust" in doc
        assert "Reasons recorded for the decision:" in doc

    def test_spec_best_interest_ban_is_not_a_literal_string_ban(self):
        """A quoted string in a spec ban is enforced literally by the
        chokepoint, which cannot read the word 'unless'. A trustee's recorded
        reasons may legitimately contain the phrase, so this rule must stay
        prose."""
        rule = [b for b in SPEC["banned_in_output"] if "best interest" in b.lower()]
        assert len(rule) == 1
        assert not re.findall(r'"[^"]{6,}"', rule[0])

    def test_conditions_three_states(self):  # D10
        missing = _doc(conditions="")
        none = _doc(conditions="no conditions")
        recorded = _doc()
        assert "Conditions attached to the decision: not recorded" in missing
        assert "the Trustees recorded that none apply" not in missing
        assert "the Trustees recorded that none apply" in none
        assert "The conflicted Trustee may answer factual questions" in recorded

    def test_form_prefill_none_is_not_an_answer(self):  # D10
        """The form pre-fills the word 'None'. A trustee who never touches the
        box sends "None", which must not be printed as a recorded answer."""
        doc = _doc(conditions="None")
        assert "Conditions attached to the decision: not recorded" in doc
        assert "none apply" not in doc

    @pytest.mark.parametrize("prefill", ["None", "none", "N/A", "n/a", "nil", "-"])
    def test_every_form_prefill_token_is_unrecorded(self, prefill):  # D10
        doc = _doc(conditions=prefill)
        assert "Conditions attached to the decision: not recorded" in doc
        assert "none apply" not in doc

    @pytest.mark.parametrize("answer", ["no conditions", "No Conditions Apply", "none recorded"])
    def test_an_explicit_no_conditions_answer_is_recorded_as_none(self, answer):
        doc = _doc(conditions=answer)
        assert "the Trustees recorded that none apply" in doc

    def test_vote_is_rendered_only_as_recorded(self):  # D5
        assert "Vote: Approved 2-0" in _doc()
        assert "Vote: Not recorded" in _doc(vote="")

    def test_no_unrecorded_vote_count_is_printed(self):  # D5
        doc = generate_conflict_of_interest_content({})
        assert "Unanimous" not in doc
        assert "Vote: Not recorded" in doc

    def test_vote_recorded_but_participation_unrecorded_is_flagged(self):
        """If the conflicted trustee's participation is not recorded and a vote
        is recorded, that gap must be visible, not smoothed over."""
        doc = generate_conflict_of_interest_content({"trustee_name": "Dana Whitfield", "vote": "Approved 2-0"})
        assert "Vote: Approved 2-0" in doc
        notes = [ln for ln in doc.splitlines() if "NOTE" in ln and "took part" in ln]
        assert notes, "a recorded vote with unrecorded participation must be flagged"
        assert "is not recorded" in notes[0]

    def test_vote_with_recorded_participation_carries_no_gap_note(self):
        doc = _doc()
        assert "NOTE: A vote is recorded above" not in doc

    def test_quorum_exclusion_recorded_does_not_hide_an_unrecorded_abstention(self):
        """Being left out of the quorum says nothing about whether the Trustee
        voted, so a recorded quorum exclusion must not suppress the gap note
        when the abstention is unrecorded and a vote is recorded."""
        doc = generate_conflict_of_interest_content(
            dict(COMPLETE, conflicted_trustee_withdrew=True, conflicted_trustee_abstained=None,
                 conflicted_trustee_excluded_from_quorum=True))
        assert "Vote: Approved 2-0" in doc
        assert "NOTE: A vote is recorded above, but whether the conflicted Trustee took part" in doc

    def test_withdrawal_recorded_does_not_hide_an_unrecorded_abstention(self):
        doc = generate_conflict_of_interest_content(
            dict(COMPLETE, conflicted_trustee_withdrew=True, conflicted_trustee_abstained=None,
                 conflicted_trustee_excluded_from_quorum=None))
        assert "NOTE: A vote is recorded above" in doc

    def test_no_gap_note_without_a_recorded_vote(self):
        doc = generate_conflict_of_interest_content(
            dict(COMPLETE, conflicted_trustee_abstained=None, vote=""))
        assert "NOTE: A vote is recorded above" not in doc
        assert "Vote: Not recorded" in doc


# ── D1/D2 · the recusal is never defaulted ─────────────────────────────────────
class TestRecusalNeverDefaulted:
    """Whether the conflicted trustee withdrew and abstained is the fact this
    record exists to establish (UTC § 802(b); Catherwood Estate)."""

    def test_unrecorded_withdrawal_refuses_naming_the_missing_fact(self):
        """The refusal names exactly the fact that is missing. The withdrawal
        is unrecorded; the abstention IS recorded, so it is not named."""
        msg = _refusal(conflicted_trustee_withdrew=None)
        assert "withdrew from deliberation" in msg
        assert "cannot be signed off" in msg
        assert "abstained" not in msg.replace("abstained or did not", "")

    def test_unrecorded_abstention_refuses(self):
        msg = _refusal(conflicted_trustee_abstained=None)
        assert "abstained from the vote" in msg
        assert "withdrew from deliberation" not in msg  # withdrawal WAS recorded

    def test_unrecorded_abstention_refuses_even_with_a_recorded_vote(self):
        msg = _refusal(conflicted_trustee_abstained=None, vote="Unanimous")
        assert "abstained from the vote" in msg

    def test_unrecorded_withdrawal_refuses_even_when_everything_else_is_recorded(self):
        msg = _refusal(conflicted_trustee_withdrew=None)
        assert "withdrew from deliberation" in msg

    def test_unrecorded_withdrawal_and_abstention_refuses_naming_both(self):
        msg = _refusal(conflicted_trustee_withdrew=None, conflicted_trustee_abstained=None)
        assert "withdrew from deliberation" in msg
        assert "abstained from the vote" in msg

    def test_blank_string_recusal_refuses(self):
        with pytest.raises(BannedAssertion):
            _doc(conflicted_trustee_withdrew="", conflicted_trustee_abstained="")

    def test_whitespace_recusal_refuses(self):
        with pytest.raises(BannedAssertion):
            _doc(conflicted_trustee_withdrew="  ", conflicted_trustee_abstained="\t")

    def test_unrecorded_recusal_never_renders_as_a_decision(self):
        doc = _content(conflicted_trustee_withdrew=None)
        assert "is not recorded" in doc
        assert "is hereby" not in doc.lower()

    def test_recorded_yes_renders_as_recorded_yes(self):
        doc = _doc()
        assert ("Dana Whitfield withdrew from the Trustees' deliberation on the related matter "
                "(as recorded).") in doc
        assert "Dana Whitfield abstained from the vote on the related matter (as recorded)." in doc
        assert ("Dana Whitfield was not counted toward the quorum for the related matter "
                "(as recorded).") in doc

    def test_recorded_no_renders_as_recorded_no(self):
        doc = _doc(conflicted_trustee_withdrew=False, conflicted_trustee_abstained=False)
        assert "Dana Whitfield did not withdraw from the Trustees' deliberation" in doc
        assert "Dana Whitfield did not abstain from the vote" in doc
        assert "(as recorded)" in doc

    def test_recorded_no_quorum_exclusion_is_rendered_as_recorded(self):
        doc = _doc(conflicted_trustee_excluded_from_quorum=False)
        assert "Dana Whitfield was counted toward the quorum for the related matter (as recorded)." in doc

    def test_recorded_no_is_not_refused(self):
        """A recorded 'the trustee did not abstain' is an honest record; it is
        never refused and never flipped to yes."""
        doc = _doc(conflicted_trustee_withdrew=False, conflicted_trustee_abstained=False)
        assert "did not abstain" in doc

    def test_tier_b_quorum_fact_unrecorded_renders_as_absence(self):
        doc = _doc(conflicted_trustee_excluded_from_quorum=None)
        assert ("Whether the Trustee who disclosed the conflict was counted toward the quorum for the related "
                "matter is not recorded.") in doc

    def test_legacy_related_transaction_key_is_read(self):
        doc = generate_conflict_of_interest_content({
            "trustee_name": "Dana Whitfield",
            "related_transaction": "Legacy key: the Larch Street contract",
        })
        assert "Legacy key: the Larch Street contract" in doc


# ── D2 · booleans are parsed strictly ───────────────────────────────────────────
class TestBooleansParsedStrictly:
    """The string "false" must render as the negative, never as its opposite."""

    @pytest.mark.parametrize("neg", ["false", "no", "0", "False", "NO"])
    def test_negative_string_renders_as_the_negative(self, neg):
        doc = _doc(conflicted_trustee_withdrew=neg, conflicted_trustee_abstained=neg)
        assert "Dana Whitfield did not withdraw from the Trustees' deliberation" in doc
        assert "Dana Whitfield did not abstain from the vote" in doc
        assert "Dana Whitfield withdrew from the Trustees' deliberation" not in doc
        assert "Dana Whitfield abstained from the vote on the related matter (as recorded)." not in doc

    @pytest.mark.parametrize("yes", ["true", "yes", "1", "True", "YES"])
    def test_positive_string_renders_as_the_affirmative(self, yes):
        doc = _doc(conflicted_trustee_withdrew=yes, conflicted_trustee_abstained=yes)
        assert "Dana Whitfield withdrew from the Trustees' deliberation on the related matter (as recorded)." in doc
        assert "did not withdraw" not in doc

    def test_a_negative_string_is_an_answer_not_a_refusal(self):
        """A recorded 'false' must not be mistaken for an unrecorded fact."""
        out = _doc(conflicted_trustee_withdrew="false", conflicted_trustee_abstained="false")
        assert "did not withdraw" in out

    def test_an_unparseable_string_is_unrecorded_and_refuses(self):
        with pytest.raises(BannedAssertion):
            _doc(conflicted_trustee_withdrew="maybe", conflicted_trustee_abstained="perhaps")

    def test_legacy_waiver_false_string_cannot_read_as_waiver(self):
        assert not _waiver_assertions(_doc(waiver_granted="false"))


# ── D3/D4 · no placeholders, no invented nature ────────────────────────────────
class TestNoPlaceholdersNoInventedNature:
    def test_no_bracket_placeholder_in_a_complete_record(self):
        hits = _brackets(_doc())
        assert not hits, f"bracket placeholders rendered: {hits}"

    def test_no_bracket_placeholder_in_an_emptied_record(self):
        hits = _brackets(generate_conflict_of_interest_content({}))
        assert not hits, f"bracket placeholders rendered: {hits}"

    @pytest.mark.parametrize("bad", [None, "", "   ", "[Trustee Name]"])
    def test_missing_trustee_name_refuses_at_the_document_layer(self, bad):
        with pytest.raises(BannedAssertion):
            generate_template_document(TRUST, "conflict_of_interest",
                                        dict(COMPLETE, trustee_name=bad))

    def test_missing_trustee_name_is_a_stated_absence_in_the_content_builder(self):
        doc = generate_conflict_of_interest_content({"trustee_name": ""})
        assert "not recorded (the Trustee who disclosed the conflict)" in doc
        assert "[" not in doc

    def test_unnamed_trustee_is_not_printed_as_a_name_in_a_sentence(self):
        doc = generate_conflict_of_interest_content({})
        assert "Whether not recorded" not in doc
        assert "the conflicted Trustee" in doc

    def test_nature_of_interest_is_never_invented(self):  # D4
        doc = generate_conflict_of_interest_content({"trustee_name": "Dana Whitfield"})
        assert "financial interest" not in doc
        assert "not recorded (the nature of the interest)" in doc

    def test_recorded_nature_renders(self):
        doc = _doc(conflict_type="family_relationship")
        assert "family relationship" in doc

    def test_unlisted_nature_is_rendered_as_recorded_not_dropped(self):
        doc = _doc(conflict_type="professional duty to the buyer")
        assert "professional duty to the buyer" in doc

    def test_description_absent_is_a_stated_absence(self):
        doc = generate_conflict_of_interest_content({"trustee_name": "Dana Whitfield"})
        # The label already says "The interest as described:", so the absence must
        # not restate it ("... (the interest as the Trustee described it)"). The
        # absence names the missing thing once; it does not repeat the label.
        assert "not recorded (description of the interest)" in doc

    def test_disclosure_date_absent_is_a_stated_absence_not_a_placeholder(self):
        doc = generate_conflict_of_interest_content({})
        assert "not recorded (date of disclosure)" in doc
        assert "[Date]" not in doc

    def test_disclosure_date_is_recited_without_a_compliance_certification(self):  # D7
        """The disclosure and its date are recited. Compliance is never
        certified: the only line carrying those words says the record does not
        find it."""
        doc = _doc()
        assert "Date of disclosure: December 18, 2026" in doc
        guilty = [ln.strip() for ln in doc.splitlines()
                 if re.search(r"compliance|complied", ln, re.I) and not re.search(r"does not (find|certify|state)", ln, re.I)]
        assert not guilty, guilty
        assert "NEVER" not in "".join(guilty)


# ── D6/D8/D11/D12 · removed assertions stay removed ──────────────────────────
class TestRemovedAssertionsStayRemoved:
    def test_no_effective_date(self):  # D6
        assert "Effective:" not in _doc()

    def test_no_assertion_of_deliberation_unless_recorded(self):  # D8
        doc = _doc(deliberation_note="")
        assert "considered the disclosure" not in doc
        assert "What the disinterested Trustees considered: not recorded" in doc

    def test_recorded_deliberation_is_rendered(self):
        assert "What the disinterested Trustees considered: Reviewed the fee schedule" in _doc()

    def test_no_self_referential_filing_instruction(self):  # D11
        assert "shall be documented" not in _doc()

    def test_no_imposed_continuing_duty(self):  # D12
        assert "additional disclosures" not in _doc()

    def test_no_policy_for_future_conflicts(self):  # D12
        assert "Future similar conflicts" not in _doc()

    def test_recorded_deliberation_and_reasons_are_rendered_only_as_recorded(self):
        doc = _doc(reasoning="", deliberation_note="")
        assert "Reasons recorded for the decision: not recorded" in doc
        assert "considered: not recorded" in doc

    def test_authority_basis_renders_only_as_recorded(self):
        assert "Basis of authority under the trust instrument: not recorded" in _doc(authority_basis="")
        assert "Article 7.3" in _doc()

    def test_authority_basis_is_never_inferred(self):
        doc = generate_conflict_of_interest_content({})
        assert "Article" not in doc


# ── the emptied record renders ────────────────────────────────────────────────
class TestEmptiedRecordRenders:
    def test_empty_record_renders_without_raising(self):
        doc = generate_conflict_of_interest_content({})
        assert doc.strip()

    def test_empty_record_invents_nothing(self):
        doc = generate_conflict_of_interest_content({})
        assert not _waiver_assertions(doc)
        low = doc.lower()
        for invented in ("financial interest", "unanimous", "effective: immediately",
                         "hereby", "shall provide additional disclosures"):
            assert invented not in low, invented

    def test_empty_record_states_the_absences(self):
        doc = generate_conflict_of_interest_content({})
        assert "not recorded (the nature of the interest)" in doc
        assert "is not recorded" in doc  # recusal facts

    def test_empty_record_refuses_at_the_document_layer(self):
        with pytest.raises(BannedAssertion):
            generate_template_document(TRUST, "conflict_of_interest", {})

    def test_no_legacy_field_is_required(self):
        assert not _waiver_assertions(generate_conflict_of_interest_content({"waiver_granted": False}))


# ── D15/D16 · the assistant has something to ask; the spec is governed ────────
class TestAssistantAndGovernance:
    def test_registry_declares_the_recusal_fields_with_help(self):
        from routers.template_registry import TEMPLATE_REGISTRY
        fields = {f["name"]: f for f in TEMPLATE_REGISTRY["conflict_of_interest"]["fields"]}
        for name in ("conflicted_trustee_withdrew", "conflicted_trustee_abstained",
                     "disinterested_trustees_determination"):
            assert name in fields, name
            assert fields[name]["required"] is True
            assert len(fields[name]["help"].strip()) >= 40

    def test_registry_declares_no_waived_recused_select(self):
        from routers.template_registry import TEMPLATE_REGISTRY
        entry = TEMPLATE_REGISTRY["conflict_of_interest"]
        names = [f["name"] for f in entry["fields"]]
        assert "conflict_disposition" not in names
        for f in entry["fields"]:
            assert "waived" not in (f.get("options") or [])

    def test_spec_marks_the_recusal_facts_mandatory_tier_a(self):
        facts = {f["field"]: f for f in SPEC["required_facts"]}
        for name in ("conflicted_trustee_withdrew", "conflicted_trustee_abstained",
                     "disinterested_trustees_determination"):
            assert facts[name]["mandatory"] is True
            assert facts[name]["tier"] == "A"

    def test_spec_declares_the_bans_the_packet_requires(self):
        bans = " ".join(SPEC["banned_in_output"]).lower()
        for topic in ("waived", "authorising the conflicted trustee", "hardcoded vote",
                     "fiduciary duties", "best interest", "co-trustee approval"):
            assert topic in bans, topic

    def test_gate_is_declared_in_spec_gates(self):
        import ast
        tree = ast.parse((BACKEND / "routers/minutes.py").read_text(encoding="utf-8"))
        gates: dict[str, list[str]] = {}
        for node in ast.walk(tree):
            if (isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "_SPEC_GATES"
                    and isinstance(node.value, ast.Dict)):
                for k, v in zip(node.value.keys, node.value.values):
                    if isinstance(k, ast.Constant) and isinstance(v, ast.List):
                        gates[k.value] = [e.elts[0].value for e in v.elts
                                         if isinstance(e, ast.Tuple) and isinstance(e.elts[0], ast.Constant)]
        got = gates.get("conflict_of_interest", [])
        for name in ("conflicted_trustee_withdrew", "conflicted_trustee_abstained",
                     "disinterested_trustees_determination", "meeting_date", "trustee_name",
                     "conflict_type", "description", "related_matter", "disclosure_date"):
            assert name in got, name
        # Tier B: deliberately not gated — an unrecorded value renders as an absence.
        for name in ("conflicted_trustee_excluded_from_quorum", "conditions", "vote",
                     "reasoning", "deliberation_note", "authority_basis"):
            assert name not in got, name

    def test_missing_spec_facts_names_the_recusal_facts(self):
        missing = missing_spec_facts("conflict_of_interest", {"trustee_name": "Dana Whitfield"})
        assert any("withdrew" in m for m in missing)
        assert any("abstained" in m for m in missing)

    def test_a_recorded_no_is_not_reported_missing(self):
        d = dict(COMPLETE, conflicted_trustee_withdrew=False, conflicted_trustee_abstained=False)
        missing = missing_spec_facts("conflict_of_interest", d)
        assert not any("withdrew" in m or "abstained" in m for m in missing)

    def test_spec_bans_are_served(self):
        assert spec_bans_for("conflict_of_interest") == SPEC["banned_in_output"]

    def test_quoted_bans_actually_refuse_mid_line(self):
        bans = spec_bans_for("conflict_of_interest")
        for rule in bans:
            for quoted in re.findall(r'"([^"]{6,})"', rule):
                with pytest.raises(BannedAssertion):
                    enforce_banned_assertions("WHEREAS x; and\n\n- The parties agree " + quoted + " today.\n",
                                              "conflict_of_interest", {}, extra_banned=bans)

    def test_bans_are_not_universal(self):
        """A line that trips a conflict_of_interest ban does not trip another
        template's bans: the conflict rules are scoped to this template."""
        line = "- The conflict is hereby waived today.\n"
        with pytest.raises(BannedAssertion):
            enforce_banned_assertions(line, "conflict_of_interest", {},
                                      extra_banned=spec_bans_for("conflict_of_interest"))
        assert enforce_banned_assertions(line, "insurance_authorization", {},
                                         extra_banned=spec_bans_for("insurance_authorization")) is not None
