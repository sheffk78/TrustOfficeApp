"""Spec conformance for initial_trustee_meeting.

Spec: Kit/life/brands/TrustOffice/specs/initial_trustee_meeting.json

This is the first meeting at which a trust organises itself, and the record
where fabrication does the most damage: the generator used to default every
organisational act to True, pre-select a fiscal year and a compensation
arrangement, hardcode 'VOTE: Unanimous approval.' on all fourteen
resolutions, and name the first-listed trustee as presiding trustee and
Record Keeper. An empty template_data produced a complete 14-resolution
document asserting all of it.

Each test names the defect it prevents. Tests that depend on a shared-file
edit the parent applies (registry fields, minutes._SPEC_GATES) are marked
``xfail(strict=True)`` naming that edit: they fail as XFAIL until the edit
lands, and turn red (XPASS → failure) the moment it does, so the marker
cannot outlive the fix. Remove the marker in the same commit as the edit.
"""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.banned_assertions import BannedAssertion, spec_bans_for  # noqa: E402
from routers.minutes import (  # noqa: E402
    generate_initial_trustee_meeting_content as gen,
    generate_template_document as gen_full,
    missing_spec_facts,
)

# Same resolution as test_spec_vendoring_sync: tests -> backend -> TrustOfficeApp
# -> projects -> TrustOffice, then /specs.
_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_TESTS_DIR)
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND_SPECS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(_BACKEND))), "specs"
)
_AUTHORED_SPEC = os.path.join(BRAND_SPECS, "initial_trustee_meeting.json")
# CI checks out only TrustOfficeApp, so BRAND_SPECS does not exist there and a
# bare open() here raised FileNotFoundError during COLLECTION — aborting the
# entire unit run with exit 2 (2027-01-01, masked until then because the suite
# was already dying earlier in collection). backend/specs/ is the tracked,
# byte-identical vendored copy that ships with the app; use it when the
# authoring tree is absent.
SPEC_PATH = (
    _AUTHORED_SPEC
    if os.path.isfile(_AUTHORED_SPEC)
    else os.path.join(_BACKEND, "specs", "initial_trustee_meeting.json")
)
with open(SPEC_PATH, encoding="utf-8") as _f:
    SPEC = json.load(_f)
REQUIRED = {f["field"] for f in SPEC["required_facts"]}
MANDATORY = {f["field"] for f in SPEC["required_facts"] if f["mandatory"]}
BANS = SPEC["banned_in_output"]

TRUST = {
    "name": "Smith Family Trust",
    "trustees": ["Alan Smith", "Maria Smith"],
    "jurisdiction": "Oregon",
    "start_date": "2026-11-03",
    "address_line1": "100 Main St",
    "address_city": "Portland",
    "address_state": "OR",
    "address_zip": "97201",
}

# A meeting at which every act WAS recorded. This is the honest best case and
# the baseline for every "does it say what was recorded" test.
FULL = {
    "meeting_date": "2026-12-01",
    "trustees_present": ["Alan Smith", "Maria Smith"],
    "meeting_location": "Portland, Oregon",
    "meeting_time": "10:00",
    "principal_place": "Portland, Oregon",
    "bank_name": "First Bank",
    "initial_deposit": "$10,000",
    "fiscal_year_end": "June 30",
    "compensation_type": "fixed",
    "compensation_amount": "$5,000 annually",
    "accept_trusteeship": True,
    "acknowledge_fiduciary_duties": True,
    "authorize_ein": True,
    "accept_initial_property": True,
    "authorize_insurance": True,
    "designate_record_keeper": True,
    "adopt_governance_standards": True,
    "authorize_professional_services": True,
    "ratify_prior_actions": True,
}


def _doc(**over):
    d = dict(FULL)
    d.update(over)
    return gen(dict(TRUST), d)


def _resolutions(doc: str) -> list[str]:
    return re.findall(r"^RESOLUTION \d+:.*$", doc, re.M)


# ── The spec itself is well-formed and complete ──────────────────────────────

def test_spec_declares_this_template_and_every_fact_carries_a_defect_sentence():
    assert SPEC["template"] == "initial_trustee_meeting"
    for fact in SPEC["required_facts"]:
        assert fact["closes_defect"].strip().endswith("."), fact["field"]
        assert len(fact["closes_defect"]) > 40, fact["field"]
        assert fact["type"] in {"text", "textarea", "date", "boolean", "select", "currency", "list", "trustee_list"}
    assert BANS and all(b.endswith(".") or b.endswith(")") for b in BANS)


def test_spec_bans_every_assertion_the_generator_used_to_make():
    """The register's headline numbers applied to this template too: a
    hardcoded vote, placeholders, defaulted decisions. Each must be banned
    by name so the chokepoint's extra_banned path can enforce the literal."""
    joined = " ".join(BANS)
    for needle in ("Unanimous approval", "[Trustee Name]", "[Bank Name]", "[Date]",
                   "ratified, confirmed, and approved", "shall serve without compensation",
                   "December 31", "quorum", "presiding trustee", "initial deposit"):
        assert needle in joined, needle


def test_every_organisational_act_is_its_own_recorded_decision():
    """Domain rule: an initial meeting has a set of things almost always done.
    The spec must model each as a separate recorded fact and never fold
    them into one 'organise the trust' assertion."""
    acts = {"accept_trusteeship", "acknowledge_fiduciary_duties", "authorize_ein",
            "accept_initial_property", "authorize_insurance", "designate_record_keeper",
            "adopt_governance_standards", "authorize_professional_services", "ratify_prior_actions"}
    assert acts <= MANDATORY
    for f in SPEC["required_facts"]:
        if f["field"] in acts:
            assert f["type"] == "boolean", f["field"]


def test_no_required_fact_is_also_deferred():
    assert not (REQUIRED & {d["field"] for d in SPEC["deferred_facts"]})


def test_spec_gaps_name_the_real_generator_defaults():
    """closes_defect must describe what actually happened, not a generic
    'was missing'. These defaults are in minutes.generate_initial_trustee_meeting_content
    and templateDataBuilders.buildInitialTrusteeMeeting."""
    defects = " ".join(f["closes_defect"] for f in SPEC["required_facts"])
    assert "defaulted" in defects
    assert "Record Keeper" in defects and "list" in defects


# ── Runtime: the authored bans actually reach the chokepoint ─────────────────

def test_loader_returns_this_specs_bans():
    assert spec_bans_for("initial_trustee_meeting") == [b for b in BANS if isinstance(b, str)]


# ── Defect 1: a vote nobody recorded ──────────────────────────────────────────

def test_never_renders_a_hardcoded_vote_when_no_vote_recorded():
    doc = gen_full(dict(TRUST), "initial_trustee_meeting", dict(FULL))
    assert "Unanimous approval" not in doc
    assert "unanimous" not in doc.lower()


def test_every_resolution_states_the_absence_of_a_vote():
    """Load-bearing assertion: the vote line is not deleted, it becomes a
    stated absence, so a reader sees 'not recorded' rather than a gap."""
    doc = gen_full(dict(TRUST), "initial_trustee_meeting", dict(FULL))
    assert doc.count("VOTE: Not recorded.") == len(_resolutions(doc)) == 14


def test_a_recorded_vote_is_rendered_not_replaced():
    """If a trustee did record a vote it must survive; the absence line is
    only for the unrecorded case."""
    doc = gen_full(dict(TRUST), "initial_trustee_meeting", dict(FULL, vote="Unanimous approval"))
    assert "VOTE: Not recorded." not in doc


def test_no_effective_date_is_asserted():
    doc = _doc()
    assert "Effective Date" not in doc
    assert "Immediately upon adoption" not in doc


# ── Defect 2: placeholders in a signable first-meeting record ────────────────

@pytest.mark.parametrize("missing", ["meeting_date", "meeting_location"])
def test_no_bracket_placeholder_when_fact_blank(missing):
    """'Date: [Date]' and 'Location: [City, State]' rendered into a document
    a trustee could sign. [Date] and [City, State] are NOT in the
    chokepoint's refuse list, so the generator must not emit them either."""
    doc = _doc(**{missing: ""})
    assert "[Date]" not in doc and "[City, State]" not in doc
    assert not re.search(r"\[[A-Z][^\]\n]{1,40}\]", doc)


def test_compensation_amount_blank_is_refused_not_placeholder():
    """fixed/percentage with a blank amount rendered '[Amount]' /
    '[Percentage]'. The chokepoint (which runs in generate_template_document,
    not in the raw generator) refuses rather than emit a blank-fill slot; the
    spec requires the fact so the gate names it before that point."""
    with pytest.raises(BannedAssertion):
        gen_full(dict(TRUST), "initial_trustee_meeting", dict(FULL, compensation_amount=""))


def test_trustees_absent_is_refused_not_placeholder():
    with pytest.raises(BannedAssertion):
        gen_full(dict(TRUST), "initial_trustee_meeting", dict(FULL, trustees_present=[]))


def test_raw_generator_has_no_placeholder_guard_so_the_gate_must_precede_it():
    """Documents why the completeness gate matters here specifically: the raw
    generator has no chokepoint, so '[Trustee Name]' leaves
    generate_initial_trustee_meeting_content and only the wrapper catches it.
    Any path that calls the generator without the wrapper ships it."""
    raw = gen(dict(TRUST), dict(FULL, trustees_present=[]))
    assert "[Trustee Name]" in raw


# ── Defect 3: a resolution header over an empty body ─────────────────────────

@pytest.mark.xfail(strict=True, reason=(
    "SHARED EDIT (minutes.generate_initial_trustee_meeting_content): a compensation_type "
    "outside the registry options renders 'RESOLUTION 8: TRUSTEE COMPENSATION' with an "
    "empty body. The generator must either refuse the unknown value or render a stated "
    "absence ('compensation not recorded'). An unknown option is never a recorded decision."
))
def test_unknown_compensation_type_does_not_leave_a_dangling_header():
    """compensation_type outside the registry options produced
    'RESOLUTION 8: TRUSTEE COMPENSATION' followed by nothing."""
    doc = _doc(compensation_type="hourly", compensation_amount="75")
    body = doc.split("RESOLUTION 8: TRUSTEE COMPENSATION", 1)[1].split("RESOLUTION 9", 1)[0]
    assert re.search(r"[A-Za-z]{4,}", body.replace("═", "")), "dangling RESOLUTION 8 header"


@pytest.mark.xfail(strict=True, reason=(
    "SHARED EDIT (minutes.generate_initial_trustee_meeting_content): fiscal_year_end "
    "blank renders 'the fiscal year ... shall end on .' and None renders 'end on None.' "
    "The generator must state the absence, never a dangling or 'None' assertion."
))
def test_blank_fiscal_year_end_does_not_render_a_dangling_year_end():
    doc = _doc(fiscal_year_end="")
    assert "shall end on ." not in doc and "end on None" not in doc


# ── Structural: a self-contained first-meeting record ────────────────────────

def test_full_document_is_never_wrapped_in_the_generic_meeting_shell():
    out = gen_full(dict(TRUST), "initial_trustee_meeting", dict(FULL))
    assert out.startswith("FIRST ORGANIZATIONAL MEETING MINUTES")
    assert out.count("FIRST ORGANIZATIONAL MEETING MINUTES") == 1
    assert "OPENING STATEMENT" not in out and "CERTIFICATION AND AUTHENTICATION" not in out


def test_recorded_facts_reach_the_document():
    doc = _doc()
    for needle in ("Smith Family Trust", "Alan Smith", "Maria Smith", "Portland, Oregon",
                   "First Bank", "$10,000", "June 30", "$5,000 annually", "December 01, 2026",
                   "Governing Law: Oregon"):
        assert needle in doc, needle


def test_no_deposit_or_ein_is_asserted_when_not_recorded():
    """The deposit SENTENCE is 'shall deposit the initial trust corpus of …' —
    distinct from Resolution 6's WHEREAS, which the trustees may or may not have
    adopted. No deposit, no sentence; no EIN on record, no 'obtained'."""
    doc = _doc(initial_deposit="")
    assert "shall deposit the initial trust corpus" not in doc
    assert "EIN:" not in doc and "have obtained an Employer" not in doc


def test_deposit_sentence_appears_only_when_an_amount_is_recorded():
    assert "shall deposit the initial trust corpus of $10,000" in _doc()


# ── Shared-file gates the parent applies (strict xfail until landed) ────────

@pytest.mark.xfail(strict=True, reason=(
    "SHARED EDIT: add the spec's registry fields to TEMPLATE_REGISTRY['initial_trustee_meeting']['fields'] "
    "and the mandatory ones to minutes._SPEC_GATES. Until then missing_spec_facts has no gate for "
    "this template and an empty record renders all fourteen resolutions."
))
def test_empty_record_is_refused_naming_the_unrecorded_acts():
    """The defect: gen(trust, {}) returned a 13k-character, 14-resolution
    document. With the gate, the completeness check must name every
    mandatory act the trustee has not recorded."""
    missing = missing_spec_facts("initial_trustee_meeting", {})
    assert missing, "no gate for initial_trustee_meeting"
    assert "Trustees acting" in missing or "trustee" in " ".join(missing).lower()


@pytest.mark.xfail(strict=True, reason=(
    "SHARED EDIT: minutes._SPEC_GATES must treat a deliberate False as a recorded "
    "answer (it already does via _fact_absent) AND the generator must stop defaulting "
    "the act flags to True. Until the generator change lands a False still renders "
    "the act as adopted-or-omitted with no stated absence."
))
def test_an_act_recorded_false_is_stated_as_not_adopted_not_defaulted():
    """A deliberate False is an answer: 'not adopted at this meeting'. It
    must never be read as absence and never flipped to True."""
    doc = _doc(ratify_prior_actions=False)
    assert "RATIFICATION OF PRIOR ACTIONS" not in doc
    assert re.search(r"ratif\w+[^.]*not (adopted|recorded)", doc, re.I)


@pytest.mark.xfail(strict=True, reason=(
    "SHARED EDIT: gate fiscal_year_end in minutes._SPEC_GATES. The generator's "
    "data.get('fiscal_year_end', 'December 31') fires on an ABSENT key and elects the "
    "calendar year; the gate is what turns that absence into a named missing fact. "
    "(A blank string is already a different defect — see "
    "test_blank_fiscal_year_end_does_not_render_a_dangling_year_end.)"
))
def test_absent_fiscal_year_end_is_refused_not_defaulted_to_calendar_year():
    missing = missing_spec_facts("initial_trustee_meeting", {"trustees_present": ["Alan Smith"]})
    assert any("Fiscal year" in m for m in missing), missing


@pytest.mark.xfail(strict=True, reason=(
    "SHARED EDIT: gate compensation_type in minutes._SPEC_GATES. The generator's "
    "data.get('compensation_type', 'none') fires on an ABSENT key and resolves that the "
    "trustees serve without compensation — a waiver nobody made. The gate is what turns "
    "that absence into a named missing fact."
))
def test_absent_compensation_type_is_refused_not_defaulted_to_none():
    missing = missing_spec_facts("initial_trustee_meeting", {"trustees_present": ["Alan Smith"]})
    assert any("compensation" in m.lower() for m in missing), missing


def test_generator_defaults_are_the_defect_the_gate_must_close():
    """Pin the generator behaviour that motivates the two xfails above, so
    the reason strings cannot drift from the code they describe.

    The defaults fire on an ABSENT key (dict.get default), which is exactly
    the absence _SPEC_GATES names. A None or blank value is a different,
    already-asserted defect (dangling text / empty section), not this one.
    """
    absent = {k: v for k, v in FULL.items() if k not in ("fiscal_year_end", "compensation_type")}
    assert "be the calendar year" in gen(dict(TRUST), dict(absent))
    assert "without compensation" in gen(dict(TRUST), dict(absent))
