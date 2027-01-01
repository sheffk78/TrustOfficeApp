"""Focused gate for the trustee_resignation spec.

Authored spec:    Kit/life/brands/TrustOffice/specs/trustee_resignation.json
Vendored copy:    backend/specs/trustee_resignation.json (byte-identical; the
                  only copy the Docker image can read)

Why this file exists (2026-12-29)
-------------------------------
trustee_resignation was the only registry template that ERRORED rather than
rendering or cleanly refusing. The generator demands the departing trustee's
name with a raw ValueError because nothing upstream collects it:

  * no spec existed, so nothing said which facts a departure record needs;
  * minutes._SPEC_GATES has no entry for the template, so the shared 422 gate
    (missing_spec_facts) returns [] and never fires;
  * the form pre-selects departure_type, successor_status, custody_status and
    accounting_status, so an untouched form answers questions nobody asked.

The shared-file edit this spec needs is listed in test_shared_gate_entry_is_present.
Until that edit lands, this file pins what the record must do on its own: every
event renders from recorded facts, every missing blocking fact refuses, and no
banned assertion or placeholder reaches the document.
"""
import filecmp
import json
import os
import re
import sys

import pytest

import spec_paths

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, BACKEND)

# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND_DIR = os.path.abspath(os.path.join(BACKEND, "..", "..", ".."))
AUTHORED_SPEC = os.path.join(BRAND_DIR, "specs", "trustee_resignation.json")
VENDORED_SPEC = os.path.join(BACKEND, "specs", "trustee_resignation.json")

TEMPLATE = "trustee_resignation"
EVENTS = ("resignation", "removal", "death", "incapacity")
# Supplied by the meeting shell / request envelope, not the template's own
# registry field list (the drift gate's SHARED_FIELDS exemption).
SHARED_FIELDS = {"meeting_date", "trustees_present"}


def _spec() -> dict:
    # Resolve per call, not at import: a repo-only checkout (CI) has no authored
    # tree and must fall back to backend/specs/. See tests/spec_paths.py.
    with open(spec_paths.resolve_spec("trustee_resignation.json"), encoding="utf-8") as fh:
        return json.load(fh)


def _registry() -> dict:
    from routers.template_registry import TEMPLATE_REGISTRY

    return {f["name"]: f for f in TEMPLATE_REGISTRY[TEMPLATE]["fields"]}


def _minutes():
    from routers import minutes

    return minutes


# Only the three facts the registry marks required are present by default;
# every other fact is layered on per event, so each test proves the record
# renders without a default.
BASE_RECORD = {
    "meeting_date": "2026-02-15",
    "trustees_present": ["Jane Doe", "Robert Wilson"],
    "departure_type": "resignation",
    "departing_trustee_name": "Robert Wilson",
    "effective_date": "2026-03-01",
}

_EVENT_EXTRAS = {
    "resignation": {},
    "removal": {
        "removal_basis": "Failure to provide an accounting for 2025",
        "removal_authority": "Article 7.3 of the trust instrument",
        "decision_method": "majority",
        "decision_date": "2026-02-15",
    },
    "death": {"event_evidence": "Certified death certificate on file"},
    "incapacity": {"incapacity_nature": "temporary", "event_evidence": "Two physicians' letters"},
}


def _record(event: str, **overrides) -> dict:
    data = dict(BASE_RECORD)
    data["departure_type"] = event
    data.update(_EVENT_EXTRAS[event])
    data.update(overrides)
    # A None override means "the key was never sent" (the generator uses .get()).
    for key in [k for k, v in data.items() if v is None]:
        data.pop(key)
    return data


def _render(data: dict) -> str:
    return _minutes().generate_template_document({"name": "Test Trust"}, TEMPLATE, dict(data))


def _refuses(data: dict) -> bool:
    try:
        _render(data)
    except Exception:  # noqa: BLE001 - any refusal counts; the type is asserted separately
        return True
    return False


def _placeholders(text: str) -> list:
    return re.findall(r"\[[^\]\n]{2,}\]", text)


# ── 1. Spec shape ────────────────────────────────────────────────────────────


def test_spec_declares_the_template_and_the_authoring_schema():
    spec = _spec()
    assert spec["template"] == TEMPLATE
    for key in (
        "spec_version",
        "created",
        "author",
        "document_kind",
        "display_name",
        "assistant_mode",
        "required_facts",
        "deferred_facts",
        "required_elements",
        "banned_in_output",
        "generation_guidance",
        "council_source",
        "review",
    ):
        assert spec.get(key), f"spec key {key!r} is missing or empty"


def test_every_required_fact_is_wellformed_and_names_the_defect_it_closes():
    for fact in _spec()["required_facts"]:
        for key in ("field", "label", "type", "mandatory", "tier", "closes_defect"):
            assert key in fact, f"{fact.get('field')!r} is missing {key!r}"
        assert isinstance(fact["mandatory"], bool), f"{fact['field']}.mandatory must be a bool"
        assert fact["tier"] in ("A", "B", "C")
        defect = fact["closes_defect"]
        assert defect.endswith(".") and len(defect) >= 60, (
            f"{fact['field']}: closes_defect must be a sentence naming the real defect"
        )


def test_no_required_fact_is_duplicated():
    fields = [f["field"] for f in _spec()["required_facts"]]
    assert len(fields) == len(set(fields)), "a fact appears twice in required_facts"


def test_spec_does_not_describe_a_silent_default():
    text = json.dumps(_spec(), ensure_ascii=False)
    for pattern in (
        r'\bor\s*""',
        r"\bor\s*''",
        r"\bor\s*60\b",
        r"\bor\s*0\b",
        r'\bor\s*"(none|resignation|support|monthly)"',
        r"\bor\s*'(none|resignation|support|monthly)'",
    ):
        assert not re.search(pattern, text), f"spec describes a silent default: {pattern!r}"


def test_the_four_events_are_modelled_with_conditional_on_not_flattened():
    """A resignation is the trustee's own act, a removal needs a basis, a death is
    a fact nobody voted on, an incapacity is a determination. The spec must key
    its event-specific facts on departure_type rather than describe one record."""
    by_field = {f["field"]: f.get("conditional_on") for f in _spec()["required_facts"]}
    assert by_field["departure_reason"] == "departure_type == 'resignation'"
    assert by_field["removal_basis"] == "departure_type == 'removal'"
    assert by_field["removal_authority"] == "departure_type == 'removal'"
    assert by_field["incapacity_nature"] == "departure_type == 'incapacity'"
    assert "'death'" in by_field["event_evidence"] and "'incapacity'" in by_field["event_evidence"]
    assert "successor_status" in by_field["successor_name"]
    # every departure_type condition names a value the registry offers
    offered = _registry()["departure_type"]["options"]
    for cond in by_field.values():
        if cond and "departure_type" in cond:
            for value in re.findall(r"'([a-z_]+)'", cond):
                assert value in offered, f"conditional_on cites an unknown event {value!r}"


def test_bans_cover_every_assertion_this_template_must_never_make():
    bans = _spec()["banned_in_output"]
    assert len(bans) >= 20
    assert all(isinstance(b, str) and b.endswith(".") for b in bans)
    joined = " ".join(bans).lower()
    for topic in (
        "vote count or decision method",  # an unrecorded vote
        "accepted",  # acceptance of a resignation
        "released from all ongoing duties",  # blanket release
        "signature authority",  # institutional access revoked
        "delivered",  # property asserted delivered
        "certification of trust",  # an unmade decision promised
        "[trustee name]",  # bracket placeholder
        "valid and legally effective",  # a legal conclusion
        "continue to administer",  # false continuity
        "permanent incapacity",  # incapacity flattened to a permanent departure
    ):
        assert topic in joined, f"banned_in_output does not cover {topic!r}"


def test_deferred_facts_explain_why_they_are_deferred():
    for entry in _spec()["deferred_facts"]:
        assert entry.get("field"), entry
        assert len(entry.get("why_deferred", "")) >= 60, f"{entry['field']} does not say why it is deferred"


def test_every_required_element_source_resolves_to_a_known_fact():
    known = {f["field"] for f in _spec()["required_facts"]}
    known |= set(_registry())
    known |= SHARED_FIELDS
    for element in _spec()["required_elements"]:
        source = element["source"]
        if source in ("computed in code",) or source.startswith("generated statement"):
            continue
        tokens = [t.strip() for t in re.split(r"\s*\+\s*|\s*,\s*|\s+and\s+", source) if t.strip()]
        unresolved = [t for t in tokens if t not in known]
        assert not unresolved, f"{element['element']}: source {source!r} resolves to nothing"


# ── 2. Spec <-> registry (the drift contract, scoped to this template) ─────────


def test_registry_declares_every_fact_the_spec_names():
    missing = [
        f["field"]
        for f in _spec()["required_facts"]
        if f["field"] not in _registry() and f["field"] not in SHARED_FIELDS
    ]
    assert not missing, f"registry entry {TEMPLATE!r} lacks spec fields: {missing}"


def test_spec_mandatory_matches_the_registry_required_flag():
    reg = _registry()
    drift = [
        f"{f['field']}: spec mandatory={f['mandatory']} registry required={reg[f['field']]['required']}"
        for f in _spec()["required_facts"]
        if f["field"] in reg and bool(f["mandatory"]) != bool(reg[f["field"]]["required"])
    ]
    assert not drift, "spec/registry required-flag drift:\n  " + "\n  ".join(drift)


def test_spec_select_options_are_a_subset_of_the_registry_options():
    reg = _registry()
    drift = []
    for fact in _spec()["required_facts"]:
        if not fact.get("options") or fact["field"] not in reg:
            continue
        offered = reg[fact["field"]].get("options") or []
        absent = [o for o in fact["options"] if o not in offered]
        if absent:
            drift.append(f"{fact['field']}: {absent} not offered by registry ({offered})")
    assert not drift, "spec/registry select-option drift:\n  " + "\n  ".join(drift)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "SHARED-FILE EDIT NOT YET APPLIED: minutes._SPEC_GATES has no trustee_resignation "
        "entry (and test_spec_registry_drift.py SPEC_TO_TEMPLATE lacks the key). The owning "
        "worker applies it; the real drift gate enforces it. strict=True: this flips to a "
        "FAILURE the moment the edit lands, so the marker must then be deleted."
    ),
)
def test_shared_gate_entry_is_present():
    """SHARED-FILE EDIT REQUIRED (minutes._SPEC_GATES).

    Without an entry the 422 gate returns [] and the generator's ValueError is the
    only thing between an empty form and a 500. Add, after the hems_distribution
    entry (inside the dict, before its closing brace):

        "trustee_resignation": [
            ("departure_type", "Event that ended or suspended the trustee's office"),
            ("departing_trustee_name", "Trustee leaving office"),
            ("effective_date", "Date the change took effect"),
        ],
    """
    minutes = _minutes()
    gates = getattr(minutes, "_SPEC_GATES", {}).get(TEMPLATE)
    assert gates, f"minutes._SPEC_GATES has no {TEMPLATE!r} entry"
    gated = [field for field, _label in gates]
    mandatory_owned = [
        f["field"] for f in _spec()["required_facts"] if f["mandatory"] and f["field"] in _registry()
    ]
    assert set(mandatory_owned) <= set(gated), (
        f"spec-mandatory facts not enforced by the gate: {sorted(set(mandatory_owned) - set(gated))}"
    )
    # The gate reports human labels, so assert the label the entry must carry.
    labels = {label for _field, label in gates}
    assert "Trustee leaving office" in labels, (
        "the gate entry must carry the label 'Trustee leaving office' so the 422 names the fact"
    )
    missing = minutes.missing_spec_facts(TEMPLATE, {})
    assert "Trustee leaving office" in missing, missing


# ── 3. Behaviour ──────────────────────────────────────────────────────────────


def test_empty_record_refuses_instead_of_rendering():
    assert _refuses({}), "a record with nothing recorded rendered"
    with pytest.raises(ValueError, match="departing trustee's name"):
        _render({})
    with pytest.raises(ValueError, match="departing trustee's name"):
        _render({"trustees_present": ["Jane Doe"]})


def test_missing_effective_date_refuses_never_defaults_to_today():
    # The generator checks the event first, so the event must be present for the
    # effective-date refusal to be the one that fires.
    data = {k: v for k, v in BASE_RECORD.items() if k != "effective_date"}
    with pytest.raises(ValueError, match="effective date"):
        _render(data)


@pytest.mark.parametrize("event", EVENTS)
def test_each_event_renders_from_recorded_facts_only(event):
    document = _render(_record(event))
    assert isinstance(document, str) and document.startswith("Resolution: ")
    assert "Robert Wilson" in document and "2026-03-01" in document
    assert not _placeholders(document), _placeholders(document)
    assert "{" not in document, "an unevaluated expression reached the record"


@pytest.mark.parametrize(
    ("label", "data"),
    [
        ("no event", {k: v for k, v in _record("resignation").items() if k != "departure_type"}),
        ("blank event", _record("resignation", departure_type="")),
        ("removal without basis", _record("removal", removal_basis="")),
        ("incapacity without nature", _record("incapacity", incapacity_nature="")),
        ("appointed successor with no name", _record("resignation", successor_status="appointed", successor_name="")),
    ],
)
def test_missing_blocking_fact_refuses_for_every_event(label, data):
    assert _refuses(data), f"{label}: rendered instead of refusing"


def test_record_never_states_a_reason_that_was_not_recorded():
    document = _render(_record("resignation"))
    assert "stating as the reason" not in document


def test_record_never_asserts_acceptance_that_was_not_recorded():
    document = _render(_record("resignation"))
    lowered = document.lower()
    for phrase in ("is accepted", "accepted the resignation", "acceptance of the resignation is"):
        assert phrase not in lowered, f"record asserts acceptance: {phrase!r}"


def test_record_states_absence_rather_than_inventing_a_value():
    """Every optional fact blank: the record must say what is not recorded."""
    document = _render(_record("resignation", successor_status="", custody_status="", accounting_status=""))
    assert "has not been recorded" in document
    assert "A successor Trustee has been appointed" not in document
    assert "has been delivered" not in document


def test_sole_trustee_departure_does_not_invent_a_continuing_trustee():
    document = _render(_record("resignation", remaining_trustees=[]))
    assert "No Trustee remains in office" in document
    assert "Jane Doe" not in document
    assert "A successor Trustee must be appointed" in document


def test_blank_continuing_trustees_is_not_read_as_a_continuing_trustee():
    document = _render({k: v for k, v in _record("resignation").items() if k != "remaining_trustees"})
    assert "Jane Doe continues to serve" not in document


def test_death_and_incapacity_carry_the_recorded_evidence():
    assert "Certified death certificate on file" in _render(_record("death"))
    assert "Two physicians' letters" in _render(_record("incapacity"))


@pytest.mark.parametrize("event", EVENTS)
def test_no_banned_assertion_reaches_the_record(event):
    document = _render(_record(event))
    lowered = document.lower()
    for banned in _spec()["banned_in_output"]:
        assert banned not in document, f"banned assertion rendered: {banned!r}"
    assert "unanimous" not in lowered
    assert "discharged" not in lowered
    assert "released from" not in lowered


def test_death_record_attaches_no_vote_or_acceptance():
    document = _render(_record("death")).lower()
    assert "vote" not in document
    assert "accept" not in document


def test_temporary_incapacity_is_not_rendered_as_a_permanent_end_of_office():
    document = _render(_record("incapacity"))
    assert "temporary" in document
    assert "permanent" not in document.lower()


def test_vendored_spec_is_byte_identical_to_the_authored_spec():
    # Only checkable where both trees exist; skip in a repo-only checkout (CI).
    assert os.path.isfile(spec_paths.require_authored(f"{TEMPLATE}.json")), AUTHORED_SPEC
    assert os.path.isfile(VENDORED_SPEC), VENDORED_SPEC
    assert filecmp.cmp(AUTHORED_SPEC, VENDORED_SPEC, shallow=False), (
        f"backend/specs/{TEMPLATE}.json differs from the authored spec; production reads only the "
        f"vendored copy. fix: cp {AUTHORED_SPEC} {VENDORED_SPEC}"
    )


def test_spec_bans_load_from_the_copy_production_reads():
    from routers.banned_assertions import spec_bans_for

    expected = [b for b in _spec()["banned_in_output"] if isinstance(b, str)]
    assert spec_bans_for(TEMPLATE) == expected
    assert expected, "an empty ban list is a silent no-op in production"
