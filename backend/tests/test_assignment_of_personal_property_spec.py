"""Spec conformance for assignment_of_personal_property.

Spec: Kit/life/brands/TrustOffice/specs/assignment_of_personal_property.json

The defects this file exists to prevent, all in
`routers/minutes.py generate_assignment_of_personal_property_content`
(minutes.py:3945-4009):

  1. Six blank-fill placeholders. `data.get("grantor_name", "[Grantor]")`
     and five siblings turn an absent fact into a bracket a trustee could
     sign: [Grantor], [Description], [Date], [Trust Name], [Trustee], [State].
     [Grantor] is printed three times (ownership recital, assignor signature
     block, notary acknowledgment); [Date] three times (acceptance-resolution
     sentence, assignor date, Trustee date); [Description] twice.
  2. 'N/A' as a fact. An unrecorded identifier renders "Identifier: N/A" and an
     unrecorded location renders "Location: N/A" — the record states the
     property has no identifier and no location.
  3. Invented value, invented consideration. An absent property_value renders
     "Appraised value: $1.00 (One Dollar) and other good and valuable
     consideration" and then recites that same string as the consideration
     "for and in consideration of {value}, the receipt and sufficiency of
     which is hereby acknowledged" — asserting that the Trust paid a dollar
     and the assignor received it.
  4. The value coerced. `float(value or 0)`: a value recorded as integer 0 is
     erased to the $1.00 recital; a value typed as '18,500' or '$18,500'
     raises ValueError instead of rendering.
  5. Asserted acceptance. "This Assignment is executed in conjunction with
     the trust's acceptance resolution dated {conveyance_date}" presumes a
     resolution nobody cited and dates it by copying the assignment date.
  6. Asserted receipt. The Trustee's signature is captioned "TRUSTEE
     ACKNOWLEDGMENT OF RECEIPT" and dated with the assignment date.
  7. Asserted title findings. "is the lawful owner", "free from all
     encumbrances and liens", "has full right and authority" are recited as
     findings.
  8. No gate. `minutes._SPEC_GATES` has no entry for this template, so a
     record with no assignor, no description and no date passes the
     completeness gate although the registry marks each of them required.

No test here is marked xfail or skip. The generator is in a shared file
another worker owns and this file does not touch it; the failing tests ARE
the defect list, and each names the line to fix. A test that passes today
passes because the generator or the universal ban layer already covers it —
those are kept so a future edit that reintroduces a defect fails here.
"""
import json
import os
import re
import sys

import pytest

import spec_paths

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_assignment_of_personal_property_content as gen,
    generate_template_document,
    missing_spec_facts,
)
from routers.banned_assertions import BannedAssertion  # noqa: E402
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
VENDORED = os.path.join(BACKEND, "specs", "assignment_of_personal_property.json")
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND = os.path.dirname(os.path.dirname(os.path.dirname(BACKEND)))
AUTHORED = os.path.join(BRAND, "specs", "assignment_of_personal_property.json")

TEMPLATE = "assignment_of_personal_property"


def _spec() -> dict:
    # Resolve per call, not at import: a repo-only checkout (CI) has no authored
    # tree and must fall back to backend/specs/. See tests/spec_paths.py.
    with open(spec_paths.resolve_spec("assignment_of_personal_property.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def _fact(field: str) -> dict:
    for fact in _spec()["required_facts"]:
        if fact["field"] == field:
            return fact
    raise AssertionError(f"spec has no required_fact {field!r}")


# A complete, honest record of an assignment. Every value is something a
# trustee typed; nothing here is supplied by the generator.
TRUST = {
    "name": "Vane Family Trust",
    "trustees": ["Alan Chen"],
    "trust_type": "revocable",
    "jurisdiction": "CO",
}

# The facts the form collects, under their registry names. The registry's
# date field is conveyance_date ('Date of Assignment').
FULL = {
    "grantor_name": "Marisol Vane",
    "property_description": "An oil on canvas, 'Blue Hour', 24 x 36 inches",
    "property_identifier": "Provenance ref. GH-1958-114",
    "property_location": "Vault 3, First Fiduciary Safe Deposit, Denver, CO",
    "property_value": "18500",
    "conveyance_date": "2026-03-03",
    # The document wrapper injects these from the trust record
    # (minutes.py:2613-2617); they are given here so the raw generator is
    # exercised with the same data production hands it.
    "trust_name": "Vane Family Trust",
    "trustee_name": "Alan Chen",
    "ein": "",
    "state_code": "CO",
}


def _doc(**over) -> str:
    """Raw generator output for a full record with `over` applied."""
    data = dict(FULL)
    data.update(over)
    return gen(data)


def _without(*keys: str) -> dict:
    """FULL with the named facts absent (key deleted, never blanked)."""
    return {k: v for k, v in FULL.items() if k not in keys}


def _blank(*keys: str) -> dict:
    """FULL with the named facts present but empty strings."""
    data = dict(FULL)
    for k in keys:
        data[k] = ""
    return data


def _wrapped(data: dict, trust: dict | None = None) -> str:
    """The document as production renders it: shell + generator + ban layer."""
    return generate_template_document(dict(TRUST if trust is None else trust), TEMPLATE, dict(data))


# Keys the document wrapper injects from the trust record before the generator
# runs (minutes.py:2613-2617); the form does not collect them for this template.
INJECTED_BY_WRAPPER = {"trust_name", "trustee_name", "ein", "state_code"}


# Every bracket the generator can print, with the line that prints it.
PLACEHOLDERS = ("[Grantor]", "[Description]", "[Date]", "[Trust Name]", "[Trustee]", "[State]")

NOMINAL_RECITAL = "$1.00 (One Dollar) and other good and valuable consideration"


# ── the spec itself ──────────────────────────────────────────────────────────

# The registry is authoritative for field names. The spec must describe
# only fields the form collects, under their registry names.
REGISTRY_FIELDS = {
    f["name"]: f for f in TEMPLATE_REGISTRY[TEMPLATE]["fields"]
}


def test_spec_declares_the_template():
    spec = _spec()
    assert spec["template"] == TEMPLATE
    assert spec["document_kind"] == "minutes"
    assert spec["spec_version"] == "1.0"
    assert spec["created"] == "2026-12-29"
    assert spec["author"] == "Kit"
    assert spec["display_name"] == TEMPLATE_REGISTRY[TEMPLATE]["display_name"]


def test_spec_uses_only_registry_field_names():
    """The spec must not invent a field name; registry ids are authoritative."""
    spec_fields = {f["field"] for f in _spec()["required_facts"]}
    unknown = spec_fields - set(REGISTRY_FIELDS)
    assert not unknown, f"spec names fields the registry does not collect: {sorted(unknown)}"


def test_spec_covers_every_fact_the_generator_reads():
    """Every data.get() the generator performs must be a spec fact (or an
    injected trust-record value). A key the generator reads and the spec
    ignores is an unexamined fabrication site."""
    import inspect

    src = inspect.getsource(gen)
    read = set(re.findall(r'data\.get\("([a-z_]+)"', src))
    assert read, "could not read the generator's data.get() calls — update this test"
    spec_fields = {f["field"] for f in _spec()["required_facts"]}
    ungoverned = read - INJECTED_BY_WRAPPER - spec_fields
    assert not ungoverned, (
        f"the generator reads {sorted(ungoverned)} but the spec says nothing about them"
    )


@pytest.mark.parametrize("field", ["grantor_name", "property_description", "conveyance_date"])
def test_spec_makes_the_identity_facts_mandatory(field):
    """An assignment with no assignor, no property or no date conveys nothing."""
    assert _fact(field)["mandatory"] is True
    assert REGISTRY_FIELDS[field]["required"] is True


@pytest.mark.parametrize("field", ["property_value", "property_identifier", "property_location", "appraiser_name"])
def test_spec_leaves_the_property_details_optional_as_stated_absences(field):
    """Optional means 'a record may state no value', never 'the generator
    fills one in'. The spec's own note must say so."""
    fact = _fact(field)
    assert fact["mandatory"] is False
    assert "never" in fact["note"].lower(), (
        f"{field} note must state the generator never supplies a value"
    )


def test_spec_matches_registry_required_flags():
    """spec mandatory == registry required, per field the registry owns."""
    spec_fields = {f["field"] for f in _spec()["required_facts"]}
    assert spec_fields <= set(REGISTRY_FIELDS), "spec names a field the registry does not collect"
    for field in spec_fields:
        assert _fact(field)["mandatory"] is REGISTRY_FIELDS[field]["required"], field
        assert _fact(field)["type"] == REGISTRY_FIELDS[field]["type"], field


def test_spec_bans_every_placeholder_the_generator_emits():
    banned = "\n".join(_spec()["banned_in_output"])
    for placeholder in PLACEHOLDERS:
        assert placeholder in banned, f"spec does not ban the placeholder {placeholder!r}"


def test_spec_bans_the_na_default():
    banned = "\n".join(_spec()["banned_in_output"])
    assert "N/A" in banned


def test_spec_bans_the_nominal_dollar_and_the_acknowledged_receipt():
    banned = "\n".join(_spec()["banned_in_output"])
    assert NOMINAL_RECITAL in banned
    assert "receipt and sufficiency of which is hereby acknowledged" in banned


def test_spec_bans_the_completed_and_received_transfer():
    banned = "\n".join(_spec()["banned_in_output"]).lower()
    for phrase in (
        "title to the property has passed",
        "taken possession of",
        "acceptance resolution",
    ):
        assert phrase in banned, f"spec does not ban {phrase!r}"


def test_spec_bans_the_title_findings_and_the_or_zero_coercion():
    banned = "\n".join(_spec()["banned_in_output"]).lower()
    for phrase in (
        "lawful owner",
        "free from all encumbrances and liens",
        "full right and authority to assign and convey",
        "float(value or 0)",
        "$0.00",
    ):
        assert phrase in banned, f"spec does not ban {phrase!r}"


def test_spec_names_every_defect_in_the_generator():
    """Every fabrication enumerated in the generator's source appears in the
    spec as a closes_defect, a deferred fact, or a banned line."""
    spec_text = json.dumps(_spec()).lower()
    for defect in (
        "[grantor]",
        "[description]",
        "[date]",
        "[trust name]",
        "[trustee]",
        "[state]",
        "n/a",
        "$1.00 (one dollar)",
        "receipt and sufficiency",
        "acceptance resolution",
        "trustee acknowledgment of receipt",
        "lawful owner",
        "encumbrances and liens",
        "float(value or 0)",
    ):
        assert defect in spec_text, f"spec does not name the defect {defect!r}"


# ── the recorded facts reach the page ────────────────────────────────────────

def test_recorded_assignor_property_and_date_are_reproduced():
    text = _doc()
    assert "Marisol Vane" in text
    assert "An oil on canvas, 'Blue Hour', 24 x 36 inches" in text
    assert "2026-03-03" in text


def test_recorded_identifier_and_location_are_reproduced():
    text = _doc()
    assert "Identifier: Provenance ref. GH-1958-114" in text
    assert "Location: Vault 3, First Fiduciary Safe Deposit, Denver, CO" in text


def test_recorded_appraiser_is_reproduced_and_an_absent_one_is_not_invented():
    """A recorded appraiser is named; none is ever supplied."""
    assert "Appraised by: Iris Feld, ASA" in _doc(appraiser_name="Iris Feld, ASA")
    lowered = gen(_without("appraiser_name")).lower()
    assert "appraised by" not in lowered
    assert not re.search(r"apprais(ed|al) (by|performed|conducted) by", lowered)


def test_recorded_value_is_rendered():
    text = _doc()
    assert "Appraised value: $18,500.00" in text


def test_transfer_reads_as_the_assignors_present_conveyance():
    """The one thing this record legitimately states: the assignor's act."""
    text = _doc()
    assert "does hereby ASSIGN, TRANSFER, CONVEY, and DELIVER" in text
    assert "unto Vane Family Trust" in text


# ── placeholders: an absent fact is never a bracket ────────────────────────

def test_absent_assignor_never_renders_a_bracket():
    text = gen(_without("grantor_name"))
    assert "[Grantor]" not in text, "absent assignor rendered '[Grantor]' as the conveying party"


def test_absent_description_never_renders_a_bracket():
    text = gen(_without("property_description"))
    assert "[Description]" not in text, "absent description rendered '[Description]' as the conveyed property"


def test_absent_date_never_renders_a_bracket():
    text = gen(_without("conveyance_date"))
    assert "[Date]" not in text, "absent date rendered '[Date]'"


@pytest.mark.parametrize("missing", [("grantor_name",), ("property_description",), ("conveyance_date",)])
def test_absent_mandatory_fact_is_refused_or_stated_not_filled(missing):
    """Mandatory means the generator refuses or names the gap — never fills a slot."""
    text = gen(_without(*missing))
    assert not any(p in text for p in ("[Grantor]", "[Description]", "[Date]")), (
        f"absent {missing[0]} was filled with a bracket placeholder"
    )


def test_blank_mandatory_fact_never_renders_a_bracket():
    text = gen(_blank("grantor_name", "property_description", "conveyance_date"))
    assert "[Grantor]" not in text
    assert "[Description]" not in text
    assert "[Date]" not in text


def test_absent_trust_name_never_renders_a_bracket():
    """The wrapper injects the trust's name from the trust record; when that
    record carries none, the generator's own default '[Trust Name]' is
    printed in the conveying clause and the Trustee's signature block. A
    trustee is supplied so the shell's own refusal does not mask this one."""
    text = _wrapped(
        {k: v for k, v in FULL.items() if k not in ("trust_name", "state_code")},
        trust={"trustees": ["Alan Chen"]},
    )
    assert "[Trust Name]" not in text, "an unnamed trust record printed '[Trust Name]' as the assignee"


def test_absent_trustee_never_renders_a_bracket():
    """The acknowledging Trustee: the generator's default is '[Trustee]'."""
    text = gen(_without("trustee_name"))
    assert "[Trustee]" not in text, "absent acknowledging trustee rendered '[Trustee]'"


def test_absent_state_never_renders_a_bracket():
    text = gen(_without("state_code"))
    assert "[State]" not in text, "absent jurisdiction rendered 'State of [State]'"


# ── 'N/A' is a statement about the property; absence is not ──────────────────

def test_absent_identifier_is_not_rendered_as_na():
    text = gen(_without("property_identifier"))
    assert "N/A" not in text, "unrecorded identifier rendered 'N/A' — the record says the property has none"


def test_absent_location_is_not_rendered_as_na():
    text = gen(_without("property_location"))
    assert "N/A" not in text, "unrecorded location rendered 'N/A' — the record says the property has none"


def test_blank_identifier_or_location_is_not_rendered_as_na():
    text = gen(_blank("property_identifier", "property_location"))
    assert "N/A" not in text


def test_unrecorded_identifier_is_stated_as_not_recorded():
    """The honest form is a stated absence, not silence and not 'N/A'."""
    text = gen(_without("property_identifier")).lower()
    assert "not recorded" in text or "no identifier was recorded" in text, (
        "an unrecorded identifier must be stated as not recorded"
    )


# ── the value: never a nominal dollar, never a coerced zero ─────────────────

def test_absent_value_never_renders_a_nominal_dollar():
    """The reported defect: no value recorded, and the page prints '$1.00'."""
    for payload in (_without("property_value"), _blank("property_value")):
        text = gen(payload)
        assert "$1.00" not in text, f"absent value rendered a nominal dollar: {payload}"
        assert NOMINAL_RECITAL not in text


def test_absent_value_is_stated_as_not_recorded():
    text = gen(_without("property_value")).lower()
    assert "not recorded" in text, "an absent appraised value must be stated as not recorded"


def test_absent_value_never_renders_as_zero_dollars():
    for payload in (_without("property_value"), _blank("property_value"), dict(FULL, property_value=None)):
        assert "$0.00" not in gen(payload), f"absent value rendered as $0.00 for {payload}"


def test_absent_value_is_never_recited_as_consideration():
    """No value, no consideration: the record must not acknowledge receiving anything."""
    for payload in (_without("property_value"), _blank("property_value")):
        text = gen(payload)
        assert "for and in consideration of" not in text.lower(), (
            "the record recited consideration where no value and no consideration were recorded"
        )
        assert "receipt and sufficiency of which is hereby acknowledged" not in text


def test_recorded_value_is_never_used_as_the_consideration():
    """The appraised value is what the item is worth, not what the Trust paid."""
    text = _doc()
    assert "for and in consideration of $18,500.00" not in text, (
        "the appraised value was recited as the consideration paid to the assignor"
    )
    assert "receipt and sufficiency of which is hereby acknowledged" not in text


def test_recorded_zero_is_kept_not_replaced_by_a_nominal_recital():
    """`float(value or 0)`: a value recorded as integer 0 is falsy and falls to
    the $1.00 recital — the trustee's recorded fact is erased."""
    text = _doc(property_value=0)
    assert NOMINAL_RECITAL not in text
    assert "$0.00" in text


def test_recorded_value_renders_as_recorded_without_raising():
    """'18,500' and '$18,500' are how a trustee types a value; `float(value or 0)`
    raises ValueError and refuses to render them."""
    for value in ("18,500", "$18,500", "18,500.00"):
        try:
            text = _doc(property_value=value)
        except ValueError as exc:
            pytest.fail(f"a recorded value {value!r} was rejected: {exc}")
        assert "$18,500.00" in text, f"recorded value {value!r} did not reach the page"


# ── the asserted acceptance, receipt and title findings ────────────────────

def test_never_asserts_an_acceptance_resolution():
    """Whether the trustees accepted the property is a separate recorded act."""
    text = _doc()
    assert "acceptance resolution" not in text.lower()


def test_never_states_the_trustee_received_the_property():
    text = _doc()
    assert "ACKNOWLEDGMENT OF RECEIPT" not in text.upper()


def test_never_asserts_title_as_a_finding():
    """'is the lawful owner', 'free from all encumbrances and liens' are the
    assignor's signed representations, not facts any trustee entered."""
    text = _doc()
    assert "is the lawful owner" not in text
    assert "free from all encumbrances and liens" not in text
    assert "full right and authority" not in text


def test_record_does_not_state_the_transfer_is_complete_or_title_has_passed():
    lowered = _doc().lower()
    for completed in (
        "has been transferred",
        "has been delivered",
        "title has passed",
        "title has vested",
        "assignment is complete",
        "assignment has been executed",
    ):
        assert completed not in lowered, f"the record asserts a completed transfer: {completed!r}"


def test_assignment_date_is_not_lent_to_another_document_or_signature():
    """The one recorded date may appear as the assignor's execution date; it
    must not date an acceptance resolution or a Trustee's acknowledgment."""
    text = _doc()
    assert "resolution dated" not in text.lower()
    assert text.count("2026-03-03") <= 1, (
        "the assignment date was printed more than once — it is dating something nobody dated"
    )


def test_absent_date_is_never_stamped_with_today():
    """M6: a date nobody recorded is never the generation date."""
    text = gen(_without("conveyance_date"))
    today = __import__("datetime").date.today().strftime("%Y-%m-%d")
    assert today not in text
    assert not re.search(r"\b20\d{2}-\d{2}-\d{2}\b", text)


# ── the completeness gate ────────────────────────────────────────────────────

def test_gate_demands_the_assignor():
    missing = missing_spec_facts(TEMPLATE, _without("grantor_name", "trustees_present"))
    assert missing, "a record with no assignor must not pass the completeness gate"


def test_gate_demands_the_property_description():
    missing = missing_spec_facts(TEMPLATE, _without("property_description", "trustees_present"))
    assert missing, "a record with no description of the property must not pass the gate"


def test_gate_demands_the_assignment_date():
    missing = missing_spec_facts(TEMPLATE, _without("conveyance_date", "trustees_present"))
    assert missing, "an undated assignment must not pass the completeness gate"


def test_gate_does_not_demand_an_optional_property_detail():
    """No identifier, location or value is a legitimate record; the gate must
    not manufacture a gap the registry does not require."""
    missing = missing_spec_facts(TEMPLATE, _without("property_identifier", "property_location", "property_value"))
    assert not [m for m in missing if "identifier" in m.lower() or "location" in m.lower() or "value" in m.lower()], (
        f"the gate demanded an optional fact: {missing}"
    )


# ── the ban layer, with this spec's bans loaded ─────────────────────────────

def test_wrapped_document_carries_no_placeholder():
    """Through the chokepoint with an empty trust record, no bracket survives."""
    text = _wrapped(
        {k: v for k, v in FULL.items() if k not in ("trust_name", "state_code")},
        trust={"trustees": ["Alan Chen"], "jurisdiction": ""},
    )
    assert not any(p in text for p in PLACEHOLDERS), (
        "a bracket placeholder survived the ban layer into a signable document"
    )


def test_wrapped_document_never_renders_na_for_an_unrecorded_detail():
    text = _wrapped(_without("property_identifier", "property_location"))
    assert "N/A" not in text


def test_wrapped_document_never_renders_a_nominal_dollar():
    text = _wrapped(_without("property_value"))
    assert "$1.00" not in text
    assert "receipt and sufficiency of which is hereby acknowledged" not in text


# ── the vendored copy is what production enforces ────────────────────────────

def test_authored_and_vendored_specs_are_byte_identical():
    # Only checkable where both trees exist; skip in a repo-only checkout (CI).
    with open(spec_paths.require_authored("assignment_of_personal_property.json"), "rb") as a, open(VENDORED, "rb") as v:
        assert a.read() == v.read(), (
            "backend/specs/assignment_of_personal_property.json differs from the authored spec; "
            f"fix: cp {AUTHORED} {VENDORED}"
        )


def test_spec_bans_load_at_runtime():
    from routers.banned_assertions import spec_bans_for

    bans = spec_bans_for(TEMPLATE)
    assert bans, f"spec_bans_for({TEMPLATE!r}) is empty — the ban layer is a no-op"
    assert any("$1.00" in b for b in bans)
    assert any("[Grantor]" in b for b in bans)
