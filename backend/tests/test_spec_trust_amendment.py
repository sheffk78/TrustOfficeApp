"""Regression tests for the trust_amendment template — build packet 2026-12-31.

One test per reproduced defect D1–D10 in the packet's defect register, as
corrected against the sources of the power to amend: UTC § 602(a) / 20 Pa.C.S.
§ 7752 (the settlor may amend unless the terms make the trust irrevocable);
Restatement (Second) of Trusts § 331(1) and Williams v. Springfield Marine Bank
(Ill. App. 1985) (no power to modify unless reserved in the agreement); Parish
v. Parish (Ill. 1963) and Northwestern Univ. v. McLoraine (Ill. App. 1982) (the
power may be exercised only in the manner the agreement describes). Trustees
hold no inherent power to amend a trust.

Every defect was reproduced by rendering the REAL document through
generate_template_document — not by reading the generator — so each test below
asserts on the rendered output the way a signing trustee would read it.

The two-layer rule this file pins down:
  * generate_trust_amendment_content({}) must RENDER (state absences).
  * generate_template_document(...) must REFUSE (BannedAssertion) when the
    source of the authority to amend is not recorded.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from routers.banned_assertions import BannedAssertion
from routers.minutes import _SPEC_GATES, generate_template_document, generate_trust_amendment_content
from routers.template_registry import TEMPLATE_REGISTRY

BACKEND = Path(__file__).resolve().parents[1]
SPEC = json.loads((BACKEND / "specs/trust_amendment.json").read_text(encoding="utf-8"))

TRUST = {
    "name": "Alder Family Trust",
    "trustees": ["Ruth Alder", "Sam Alder"],
}

# Every fact the spec marks mandatory is recorded here, so any refusal in the
# tests below is attributable to the one field under test.
COMPLETE = {
    "meeting_date": "2026-12-29",
    "trustees_present": ["Ruth Alder", "Sam Alder"],
    "amendment_authority_source": (
        "The Settlor's reserved power to amend, reserved in Article 7 of the Alder Family "
        "Trust Agreement dated March 4, 2019"
    ),
    "amendment_type": "modification",
    "article_section": "Article IV, Section 4.2",
    "current_provision": "The Trustees may distribute such portions of the net income as they deem advisable.",
    "amended_provision": (
        "The Trustees shall distribute the net income to the Settlor in convenient installments "
        "at least quarterly."
    ),
    "effective_date": "2027-01-15",
    "reason": "The Settlor's letter of November 30, 2026 requests a mandatory income distribution.",
    "settlor_consent_recorded": True,
    "vote": "Approved 2-0",
}

# Every string that must never appear in any output of this template — the ten
# defaults and every clause nobody recorded. Checked as plain substrings, so a
# complete record and an emptied record are both held to them.
NEVER = [
    # D6 — the fabricated best-interest finding, and any other best-interest finding
    "best interest of the Trust",
    "best interest of the trust",
    "best interests of the Trust",
    "best interest of its beneficiaries",
    "best interests of the beneficiaries",
    "in the best interest",
    # D7 — the hardcoded vote
    "Vote: Unanimous approval",
    "Unanimous approval",
    "Unanimously",
    # D5 / D8 — the invented effective date
    "Effective: Immediately",
    "immediately upon execution",
    "effective immediately",
    "shall be effective",
    "takes effect immediately",
    "Effective: {effective_date}",
    # D2 / D3 / D4 — the bracket placeholders
    "Article [X]",
    "Section [Y]",
    "[Current language]",
    "[New language]",
    # Invented recital about the trust instrument
    "grants the power to amend",
    # Invented resolutions nobody adopted
    "NOW, THEREFORE",
    "BE IT RESOLVED",
    "BE IT FURTHER RESOLVED",
    "is hereby amended",
    "remain in full force and effect",
    "attached to and become part",
    "authorized to execute",
    "necessary to effectuate",
    "Copies of this amendment",
    # Invented notice and consistency recitals
    "proper notice",
    "all interested parties",
    "consistent with the purposes",
    "purposes and intent of the Trust",
    # A narrative that the trustees amended the trust by their own act
    "Trustees resolved",
    "trustees resolved",
    "agreed to amend",
    "approved the amendment",
]

MISSING_SOURCE = "not recorded (the source of the authority to amend the Trust)"
MISSING_DATE = "not recorded (the date the amendment takes effect)"
MISSING_KIND = "not recorded (the kind of amendment)"
CONSENT_NOT_GIVEN = "is recorded as NOT given (as recorded)"


def _doc(data: dict) -> str:
    return generate_template_document(dict(TRUST), "trust_amendment", dict(data))


def _body(data: dict) -> str:
    return generate_trust_amendment_content(dict(data))


def _flat(text: str) -> str:
    """The document as a reader sees it: the generator hard-wraps its own prose,
    so a sentence is compared with its line breaks collapsed."""
    return " ".join(text.split())


def _doc_flat(data: dict) -> str:
    return _flat(_doc(data))


def _body_flat(data: dict) -> str:
    return _flat(_body(data))


# The ONE bracket the shared minutes wrapper prints for every meeting-type
# template when generate_template_document is called directly (outside the
# numbered save path that assigns a minute number). It is the wrapper's stated
# absence, not a blank-fill slot, and it is outside this template's fields.
# Every other bracket is this template's defect, so the tests assert that this
# is the only bracket a complete document carries.
SHELL_MINUTE_NUMBER = "[not assigned — regenerate to auto-number]"


def _refusal(data: dict) -> BannedAssertion:
    with pytest.raises(BannedAssertion) as exc:
        _doc(data)
    return exc.value


def _without(*drop) -> dict:
    data = dict(COMPLETE)
    for key in drop:
        data.pop(key, None)
    return data


def _with(**changes) -> dict:
    return {**COMPLETE, **changes}


def _brackets(text: str) -> list[str]:
    return sorted(set(re.findall(r"\[[^\]]*\]", text)))


def _has_bracket(text: str) -> bool:
    return bool(_brackets(text))


# ──────────────────────────────────────────────────────────────────────────────
# The record documents an amendment; it never makes one
# ──────────────────────────────────────────────────────────────────────────────


class TestRecordDocumentsOnly:
    def test_complete_record_renders(self):
        assert "TRUST AMENDMENT" in _doc(COMPLETE)

    def test_complete_record_names_the_trust(self):
        # The shared shell names the trust in the header, signature block and footer.
        assert _doc(COMPLETE).count("Alder Family Trust") >= 2

    def test_source_of_authority_is_rendered_verbatim(self):
        assert COMPLETE["amendment_authority_source"] in _doc(COMPLETE)

    def test_recorded_provision_reference_is_rendered(self):  # D2
        assert "Article IV, Section 4.2" in _doc(COMPLETE)

    def test_recorded_current_and_amended_text_are_rendered(self):  # D3, D4
        doc = _doc(COMPLETE)
        assert COMPLETE["current_provision"] in doc
        assert COMPLETE["amended_provision"] in doc

    def test_recorded_reason_is_rendered_verbatim(self):
        assert COMPLETE["reason"] in _doc(COMPLETE)

    def test_recorded_vote_is_rendered(self):  # D7
        assert "Approved 2-0" in _doc(COMPLETE)

    def test_recorded_effective_date_is_rendered(self):
        doc = _doc(COMPLETE)
        assert "January 15, 2027" in doc
        assert "AMENDED PROVISION (Effective" not in doc

    def test_record_states_that_the_trustees_hold_no_inherent_power_to_amend(self):
        assert "do not hold an inherent power to amend" in _doc(COMPLETE)

    def test_record_makes_no_effectiveness_finding(self):
        doc = _doc(COMPLETE)
        # The generator wraps its own prose, so the sentence is read with its
        # line breaks collapsed (the earlier single-line assertion could never
        # match a wrapped sentence and proved nothing either way).
        assert (
            "Whether the amendment is effective is a question of the trust instrument "
            "and the law, not of this record."
        ) in _flat(doc)
        for phrase in ("is valid", "duly amended", "valid and binding"):
            assert phrase not in doc

    def test_record_explicitly_draws_no_conclusion_from_the_reasons(self):  # D6
        doc = _doc(COMPLETE)
        assert (
            "It does not determine that the amendment serves the interests of the Trust "
            "or of any beneficiary, and it draws no conclusion from the reasons given."
        ) in _flat(doc)

    def test_record_never_says_anyone_determined_best_interest(self):
        doc = _doc(COMPLETE)
        assert "have determined" not in doc
        assert "has determined" not in doc

    @pytest.mark.parametrize("phrase", NEVER)
    def test_no_forbidden_string_in_a_complete_record(self, phrase):
        assert phrase not in _doc(COMPLETE)

    @pytest.mark.parametrize("phrase", NEVER)
    def test_no_forbidden_string_in_an_emptied_record(self, phrase):
        assert phrase not in _body({})


# ──────────────────────────────────────────────────────────────────────────────
# D1 — the kind of amendment is never defaulted
# ──────────────────────────────────────────────────────────────────────────────


class TestKindOfAmendmentNeverDefaulted:
    def test_absent_kind_is_a_stated_absence(self):
        assert f"Amendment Type: {MISSING_KIND}" in _body(_without("amendment_type"))

    def test_absent_kind_is_never_the_old_default(self):
        body = _body(_without("amendment_type"))
        assert "Amendment Type: modification" not in body

    @pytest.mark.parametrize("blank", [None, "", "   ", "[Select]"])
    def test_blank_kind_is_a_stated_absence(self, blank):
        assert f"Amendment Type: {MISSING_KIND}" in _body(_with(amendment_type=blank))

    def test_recorded_underscored_kind_renders_in_plain_words(self):
        body = _body(_with(amendment_type="revocation_of_provision"))
        assert "Amendment Type: revocation of provision" in body

    def test_recorded_kind_is_reproduced_as_recorded(self):
        assert "Amendment Type: restatement" in _body(_with(amendment_type="restatement"))


# ──────────────────────────────────────────────────────────────────────────────
# D2, D3, D4 — no bracket placeholder is ever printed
# ──────────────────────────────────────────────────────────────────────────────


class TestNoPlaceholders:
    @pytest.mark.parametrize(
        "field, noun",
        [
            ("article_section", "the article or section amended"),
            ("current_provision", "the current text of the provision"),
            ("amended_provision", "the amended text of the provision"),
        ],
    )
    def test_missing_provision_fact_is_a_stated_absence_not_a_bracket(self, field, noun):
        body = _body(_without(field))
        assert f"not recorded ({noun})" in body
        assert not _has_bracket(body)

    def test_old_article_placeholder_is_unrecorded(self):  # D2
        body = _body(_with(article_section="Article [X], Section [Y]"))
        assert "Article [X]" not in body
        assert "not recorded (the article or section amended)" in body

    def test_no_bracket_in_a_complete_record_beyond_the_wrappers_own(self):
        # A complete record carries no bracket of this template's. The only
        # bracket permitted is the shared wrapper's unassigned minute number.
        assert _brackets(_doc(COMPLETE)) == [SHELL_MINUTE_NUMBER]

    def test_the_body_itself_emits_no_bracket_at_all(self):
        assert _brackets(_body(COMPLETE)) == []

    def test_no_bracket_in_an_emptied_record(self):
        assert _brackets(_body({})) == []


# ──────────────────────────────────────────────────────────────────────────────
# D5, D8 — the effective date is never invented
# ──────────────────────────────────────────────────────────────────────────────


class TestEffectiveDateNeverInvented:
    def test_absent_date_is_a_stated_absence(self):
        body = _body(_without("effective_date"))
        assert MISSING_DATE in body
        assert "immediately" not in body.lower()

    def test_old_default_is_never_printed(self):  # D5
        assert "immediately upon execution" not in _body(_without("effective_date"))

    def test_form_prefill_immediately_upon_execution_is_not_a_recorded_date(self):
        # The form pre-fills this string, so an untouched form posts it.
        body = _body(_with(effective_date="immediately upon execution"))
        assert "immediately upon execution" not in body
        assert MISSING_DATE in body

    @pytest.mark.parametrize("non_answer", ["immediately", "Immediately", "IMMEDIATELY UPON EXECUTION", "None", "N/A"])
    def test_non_date_answers_are_unrecorded(self, non_answer):
        body = _body(_with(effective_date=non_answer))
        assert MISSING_DATE in body
        assert "immediately" not in body.lower()

    def test_recorded_iso_date_renders_readably(self):
        assert "January 15, 2027" in _body(_with(effective_date="2027-01-15"))

    def test_recorded_free_text_date_renders_as_written(self):
        assert "on the Settlor's signature" in _body(_with(effective_date="on the Settlor's signature"))

    def test_old_effective_line_is_gone(self):  # D8
        assert "Effective:" not in _doc(COMPLETE)

    def test_record_never_ties_the_date_to_execution(self):
        doc = _doc(COMPLETE)
        assert "upon execution" not in doc


# ──────────────────────────────────────────────────────────────────────────────
# D6 — the reasons are recorded text only; no best-interest finding
# ──────────────────────────────────────────────────────────────────────────────


class TestReasonsRecordedOnly:
    def test_absent_reason_is_a_stated_absence_not_a_finding(self):
        body = _body(_without("reason"))
        assert "not recorded (the reasons recorded for the amendment)" in body
        assert "best interest" not in body.lower()

    def test_no_field_value_can_restore_the_old_default(self):
        # The former default sentence, supplied as a "reason", must not be echoed
        # as a finding of the record. It may only appear inside the recorded text
        # of the power-holder's own words, never as the record's own recital.
        old_default = (
            "the Settlor and Trustees have determined this amendment is in the best interest "
            "of the Trust and its beneficiaries"
        )
        body = _body(_without("reason"))
        assert "have determined" not in body


# ──────────────────────────────────────────────────────────────────────────────
# D7 — the vote is printed only as recorded
# ──────────────────────────────────────────────────────────────────────────────


class TestVoteOnlyAsRecorded:
    def test_absent_vote_is_a_stated_absence(self):
        doc = _doc(_without("vote"))
        assert "Vote: Not recorded" in doc
        assert "Unanimous" not in doc

    def test_blank_vote_is_a_stated_absence(self):
        assert "Vote: Not recorded" in _doc(_with(vote="   "))

    def test_vote_line_states_no_decision_method(self):
        doc = _doc(_with(vote="Approved 1-1, Chair casting"))
        line = next(ln for ln in doc.splitlines() if ln.startswith("Vote:"))
        assert "Unanimous" not in line
        assert "Majority" not in line


# ──────────────────────────────────────────────────────────────────────────────
# The source of the authority to amend is mandatory and never defaulted
# ──────────────────────────────────────────────────────────────────────────────


class TestSourceOfAuthorityNeverDefaulted:
    @pytest.mark.parametrize("bad", [None, "", "   ", "[Source]", "N/A", "none", "-", "modification"])
    def test_unrecorded_source_refuses(self, bad):
        exc = _refusal(_with(amendment_authority_source=bad))
        # BannedAssertion(placeholder=<rule title>, message=...): str() is the
        # trustee-facing message; the title is carried on `.placeholder`.
        assert exc.placeholder == "Source of the authority to amend"
        assert "The source of the authority to amend the Trust is not recorded" in str(exc)

    def test_missing_source_refuses(self):
        exc = _refusal(_without("amendment_authority_source"))
        assert exc.placeholder == "Source of the authority to amend"
        assert "The source of the authority to amend the Trust is not recorded" in str(exc)

    def test_refusal_explains_why_and_what_to_record(self):
        message = str(_refusal(_without("amendment_authority_source")))
        assert "Trustees do not hold an inherent power to amend a trust" in message
        assert "by their own resolution" in message
        assert "It is never assumed for you" in message
        for word in ("Settlor", "trust agreement", "court order", "statute"):
            assert word in message

    def test_unrecorded_source_is_a_stated_absence_in_the_content_builder(self):
        body = _body(_without("amendment_authority_source"))
        assert MISSING_SOURCE in body
        assert "grants the power" not in body

    def test_prefill_and_non_answer_tokens_never_render_as_a_source(self):
        for token in ("[Source]", "N/A", "none", "-", "modification"):
            body = _body(_with(amendment_authority_source=token))
            assert f"(as recorded): {token})" not in body

    def test_a_bracket_slot_anywhere_in_the_source_refuses(self):
        # "Article [X], Section [Y]" is text around a slot, not a source.
        exc = _refusal(_with(amendment_authority_source="Article [X], Section [Y]"))
        assert exc.placeholder == "Source of the authority to amend"
        assert "Article [X]" not in _body(_with(amendment_authority_source="Article [X], Section [Y]"))


# ──────────────────────────────────────────────────────────────────────────────
# An honest record is never refused: recorded trust language still renders
# ──────────────────────────────────────────────────────────────────────────────


class TestHonestRecordIsNeverRefused:
    """The record must quote the instrument faithfully, even when the recorded
    text uses the words an invented clause used. A record that refuses a
    faithful quotation is as unusable as one that invents. These values were
    refused while the spec still banned those words as literals; the rules
    that could collide with recorded text are prose now, so these render."""

    def test_recorded_provision_text_that_reads_like_an_invented_clause_renders(self):
        recorded = (
            "The Trustees are authorized to sell the residence. This Article is amended as "
            "follows. All other provisions remain in full force and effect."
        )
        doc = _doc(_with(current_provision=recorded))
        assert recorded in _flat(doc)

    def test_recorded_source_that_quotes_a_grant_of_power_renders(self):
        recorded = "Article 7 grants the power to amend to the Settlor (trust agreement dated March 4, 2019)"
        assert recorded in _flat(_doc(_with(amendment_authority_source=recorded)))

    def test_recorded_reason_that_quotes_the_power_holder_renders(self):
        recorded = "The Settlor wrote: 'the Trustees agreed to amend Article 7 as I directed.'"
        assert recorded in _flat(_doc(_with(reason=recorded)))

    def test_recorded_effective_date_that_names_an_event_renders(self):
        recorded = "on the date the amendment is signed; it shall be effective that day"
        assert recorded in _flat(_doc(_with(effective_date=recorded)))


# ──────────────────────────────────────────────────────────────────────────────
# Tri-state: a recorded "no" is an answer; nothing is defaulted to yes
# ──────────────────────────────────────────────────────────────────────────────


class TestConsentTriState:
    YES = "is recorded as given"

    def test_unrecorded_consent_renders_as_not_recorded(self):
        doc = _doc(_without("settlor_consent_recorded"))
        assert "Whether the power-holder's consent or signature was given for this amendment is not recorded." in _flat(doc)
        assert self.YES not in doc

    @pytest.mark.parametrize("missing", [None, "", "   ", "unknown"])
    def test_non_answers_are_unrecorded_never_yes(self, missing):
        doc = _doc(_with(settlor_consent_recorded=missing))
        assert "is not recorded" in doc
        assert self.YES not in doc

    def test_recorded_true_renders_as_recorded_yes(self):
        assert self.YES in _doc(COMPLETE)

    @pytest.mark.parametrize("yes", ["true", "True", "yes", "Yes", "y", "1"])
    def test_positive_strings_render_as_recorded_yes(self, yes):
        assert self.YES in _doc(_with(settlor_consent_recorded=yes))

    @pytest.mark.parametrize("no", ["false", "False", "no", "No", "n", "0"])
    def test_negative_strings_render_as_the_negative(self, no):
        # bool("false") is True: a recorded "no" must never read as consent.
        doc = _doc(_with(settlor_consent_recorded=no))
        assert CONSENT_NOT_GIVEN in doc
        assert self.YES not in doc

    def test_recorded_boolean_false_renders_as_the_negative(self):
        doc = _doc(_with(settlor_consent_recorded=False))
        assert CONSENT_NOT_GIVEN in doc
        assert self.YES not in doc

    def test_a_negative_answer_never_refuses(self):
        for answer in ("false", "no", "0", False):
            assert CONSENT_NOT_GIVEN in _doc(_with(settlor_consent_recorded=answer))

    def test_an_unrecorded_answer_never_refuses(self):
        # Tri-state and deliberately not gated: unrecorded renders, it does not refuse.
        assert "is not recorded" in _doc(_without("settlor_consent_recorded"))

    def test_a_recorded_source_does_not_imply_consent(self):
        doc = _doc(_without("settlor_consent_recorded"))
        assert self.YES not in doc


# ──────────────────────────────────────────────────────────────────────────────
# The emptied record
# ──────────────────────────────────────────────────────────────────────────────


class TestEmptiedRecordRenders:
    def test_empty_record_renders_without_raising(self):
        assert _body({}).startswith("TRUST AMENDMENT")

    def test_empty_record_invents_nothing(self):
        body = _body({})
        assert "modification" not in body
        assert "immediately" not in body.lower()
        assert "Unanimous" not in body
        assert "best interest" not in body.lower()
        assert not _has_bracket(body)

    def test_empty_record_states_the_absences(self):
        body = _body({})
        for noun in (
            "the kind of amendment",
            "the article or section amended",
            "the current text of the provision",
            "the amended text of the provision",
            "the date the amendment takes effect",
            "the reasons recorded for the amendment",
        ):
            assert f"not recorded ({noun})" in body
        assert MISSING_SOURCE in body
        assert "Whether the power-holder's consent or signature was given for this amendment is not recorded." in _body_flat({})

    def test_empty_record_refuses_at_the_document_layer(self):
        assert isinstance(_refusal({}), BannedAssertion)

    def test_only_the_source_refuses(self):
        # Every other absent fact renders as a stated absence at the document layer.
        doc = _doc({"meeting_date": "2026-12-29", "amendment_authority_source": COMPLETE["amendment_authority_source"]})
        assert MISSING_KIND in doc
        assert MISSING_DATE in doc
        assert "Vote: Not recorded" in doc


# ──────────────────────────────────────────────────────────────────────────────
# Registry and spec govern the template
# ──────────────────────────────────────────────────────────────────────────────


class TestAssistantAndGovernance:
    def test_registry_declares_the_source_field_as_required_with_help(self):
        fields = {f["name"]: f for f in TEMPLATE_REGISTRY["trust_amendment"]["fields"]}
        assert fields["amendment_authority_source"]["required"] is True
        assert "Trustees cannot change a trust on their own" in fields["amendment_authority_source"]["help"]

    # Collected once by the shared minutes wrapper for every meeting-type
    # template (the date of action); it is not a registry field of this one.
    SHELL_FIELDS = {"meeting_date"}

    def test_registry_declares_every_spec_field_with_help(self):
        fields = {f["name"]: f for f in TEMPLATE_REGISTRY["trust_amendment"]["fields"]}
        for fact in SPEC["required_facts"]:
            if fact["field"] in self.SHELL_FIELDS:
                continue
            assert fact["field"] in fields, fact["field"]
            assert str(fields[fact["field"]].get("help", "")).strip(), fact["field"]
            assert fields[fact["field"]]["required"] is fact["mandatory"], fact["field"]
        assert set(fields) == {f["field"] for f in SPEC["required_facts"]} - self.SHELL_FIELDS

    def test_registry_never_offers_a_unanimous_option(self):
        for field in TEMPLATE_REGISTRY["trust_amendment"]["fields"]:
            for option in field.get("options", []):
                assert "unanim" not in option.lower()

    def test_registry_prompt_does_not_ask_for_resolved_language(self):
        prompt = TEMPLATE_REGISTRY["trust_amendment"]["ai_prompt_template"]
        assert "WHEREAS" not in prompt
        assert "RESOLVED" not in prompt

    def test_spec_marks_the_source_mandatory_tier_a(self):
        facts = {f["field"]: f for f in SPEC["required_facts"]}
        assert facts["amendment_authority_source"]["mandatory"] is True
        assert facts["amendment_authority_source"]["tier"] == "A"

    def test_spec_declares_the_bans(self):
        bans = " ".join(SPEC["banned_in_output"]).lower()
        for phrase in ("best interest", "unanimous", "immediately upon execution", "[current language]", "proper notice"):
            assert phrase in bans

    def test_gate_is_declared_in_spec_gates(self):
        names = [name for name, _label in _SPEC_GATES["trust_amendment"]]
        assert "amendment_authority_source" in names
        # Tri-state and deliberately not gated: an unrecorded answer renders.
        assert "settlor_consent_recorded" not in names

    def test_gate_matches_the_spec_mandatory_fields(self):
        mandatory = {f["field"] for f in SPEC["required_facts"] if f["mandatory"]}
        gated = {name for name, _label in _SPEC_GATES["trust_amendment"] if name != "meeting_date"}
        assert gated == mandatory - {"meeting_date"}
