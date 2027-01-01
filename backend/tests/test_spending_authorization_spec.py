"""Spec conformance for spending_authorization.

Spec: Kit/life/brands/TrustOffice/specs/spending_authorization.json

The defects this file exists to prevent, all reproduced against
``generate_spending_authorization_content`` (routers/minutes.py) as it
stands on 2026-12-29:

  * Every absent field fell back to a bracket placeholder — ``"[Amount]"``,
    ``"[Date]"``, ``"[Purpose]"``, ``"[Vendor/Payee]"``,
    ``"[Source Account]"`` — and each one was printed TWICE: once in the
    fact block and again inside the resolution. A null amount rendered
    ``"$None"`` and a blank one ``"$   "``.
  * A recorded zero rendered ``"$0"`` (no cents), never ``"$0.00"``.
  * The completeness gate (``minutes._SPEC_GATES``) has no entry for this
    template, so a record with EVERY fact absent passes the gate and
    reaches the generator.
  * The generator hardcodes ``"Vote: Unanimous approval"`` and
    ``"Effective Date: Immediately upon adoption"`` on every record and
    reads neither a recorded vote nor an effective date.
  * It asserts findings and undertakings nobody recorded: that the
    expenditure exceeds the spending threshold, complies with the
    governance policy, is "necessary, reasonable" and in the beneficiaries'
    best interest, "shall be paid from" a named account on a date, shall be
    entered into the Transaction Ledger, and shall be reviewed at the next
    regular meeting.

Doctrine: the record states only what a trustee recorded. For money, an
absent amount is a STATED ABSENCE — never 0, never $0.00, never a guess. A
recorded zero is a real fact and renders as $0.00. Absence and zero are
different states and must never collapse.

Two layers of test:

  * Source-level contracts against the authored spec and the vendored copy
    (enforceable now and must keep holding).
  * Generator and gate behaviour — the required behaviour. These FAIL against
    the current generator and gate by design: they describe what the record
    must do once the orchestrator's shared-file edits land. They are not
    marked xfail: the defects they name are real, and a hidden failure is
    not a test. When the generator and gate are fixed these pass without
    modification.
"""
import json
import os
import re
import sys

import pytest

import spec_paths

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_spending_authorization_content as gen,
    missing_spec_facts,
)
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
VENDORED = os.path.join(BACKEND, "specs", "spending_authorization.json")
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND = os.path.dirname(os.path.dirname(os.path.dirname(BACKEND)))
AUTHORED = os.path.join(BRAND, "specs", "spending_authorization.json")

# Registry field names are authoritative — copied from
# routers/template_registry.py TEMPLATE_REGISTRY["spending_authorization"].
AMOUNT = "expenditure_amount"
DATE = "expenditure_date"
PURPOSE = "expenditure_purpose"
VENDOR = "expenditure_vendor"
SOURCE = "expenditure_source_account"
MANDATORY_FIELDS = (AMOUNT, DATE, PURPOSE)
OPTIONAL_FIELDS = (VENDOR, SOURCE)

# A small local trust fixture: only what this template's payload carries.
TRUST = {
    "trust_name": "Kohler Family Trust",
    "trustees_present": ["Alan Chen", "Maria Chen"],
    "meeting_date": "2026-02-10",
}

# Every placeholder the generator falls back to, by field.
PLACEHOLDERS = {
    AMOUNT: "[Amount]",
    DATE: "[Date]",
    PURPOSE: "[Purpose]",
    VENDOR: "[Vendor/Payee]",
    SOURCE: "[Source Account]",
}

# A complete, honest record: every mandatory fact recorded, every optional
# fact recorded, a vote the trustees actually cast.
FULL = {
    AMOUNT: "12500",
    DATE: "2026-02-15",
    PURPOSE: "Roof replacement on the Elm Street rental",
    VENDOR: "Acme Roofing LLC",
    SOURCE: "Trust operating account ****1234",
    "vote": "Approved 2-0, Maria Chen dissenting",
}


def _spec() -> dict:
    # Resolve per call, not at import: a repo-only checkout (CI) has no authored
    # tree and must fall back to backend/specs/. See tests/spec_paths.py.
    with open(spec_paths.resolve_spec("spending_authorization.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def _fact(field: str) -> dict:
    for fact in _spec()["required_facts"]:
        if fact["field"] == field:
            return fact
    raise AssertionError(f"spec has no required_fact {field!r}")


def _bans_lowered() -> str:
    return "\n".join(_spec()["banned_in_output"]).lower()


def _payload(**over) -> dict:
    """The full record with any field overridden (None and "" included)."""
    data = dict(TRUST, **FULL)
    data.update(over)
    return data


def _without(*fields: str, **over) -> dict:
    """The full record minus the named fact(s) — the absence state."""
    data = dict(TRUST, **FULL)
    data.update(over)
    for field in fields:
        data.pop(field, None)
    return data


def _doc(**over) -> str:
    return gen(_payload(**over))


def _full_doc() -> str:
    return gen(dict(TRUST, **FULL))


# ── the spec itself ──────────────────────────────────────────────────────────


def test_spec_declares_the_template_and_the_model_doctrine():
    spec = _spec()
    assert spec["template"] == "spending_authorization"
    assert spec["spec_version"] == "1.0"
    assert spec["created"] == "2026-12-29"
    assert spec["author"] == "Kit"
    assert spec["document_kind"] == "minutes"
    assert spec["display_name"] == TEMPLATE_REGISTRY["spending_authorization"]["display_name"]
    assert spec["assistant_mode"] == "record_of_action"


def test_spec_requires_the_three_mandatory_registry_facts():
    for field in MANDATORY_FIELDS:
        fact = _fact(field)
        assert fact["mandatory"] is True, f"{field} must be mandatory"
        assert fact["tier"] == "A"


def test_spec_keeps_the_optional_facts_optional():
    for field in OPTIONAL_FIELDS:
        assert _fact(field)["mandatory"] is False, (
            f"{field} is optional in the registry and must stay optional in the spec"
        )


def test_spec_matches_the_registry_field_names_and_required_flags():
    reg = {f["name"]: f for f in TEMPLATE_REGISTRY["spending_authorization"]["fields"]}
    spec_fields = [f["field"] for f in _spec()["required_facts"]]
    for name in reg:
        assert name in spec_fields, f"registry field {name!r} has no spec fact"
        assert _fact(name)["mandatory"] is reg[name]["required"], name


def test_spec_states_that_absence_and_zero_are_different_states():
    lowered = _bans_lowered()
    assert "$0.00" in lowered, "the spec must name the zero-dollars defect"
    assert "never a zero" in lowered
    note = _fact(AMOUNT)["note"]
    assert "must never collapse" in note
    assert "$0.00" in note, "a recorded zero must still render as $0.00"


def test_spec_bans_every_placeholder_the_generator_falls_back_to():
    lowered = _bans_lowered()
    for placeholder in PLACEHOLDERS.values():
        assert placeholder.lower() in lowered, f"spec does not ban {placeholder!r}"
    for nullish in ("$none", "$   "):
        assert nullish in lowered, f"spec does not ban the null rendering {nullish!r}"


def test_spec_bans_every_assertion_the_generator_hardcodes():
    """Each fabricated line the generator emits must be named in the spec."""
    lowered = _bans_lowered()
    for assertion in (
        "vote: unanimous approval",
        "exceeds the trust's spending threshold",
        "governance policy",
        "necessary, reasonable",
        "best interest of the trust",
        "transaction ledger",
        "next regular meeting",
        "effective date: immediately upon adoption",
        "shall be paid",
    ):
        assert assertion in lowered, f"spec does not ban the hardcoded assertion {assertion!r}"


def test_spec_generation_guidance_states_the_money_doctrine():
    guidance = _spec()["generation_guidance"].lower()
    assert "never $0.00" in guidance
    assert "never collapse" in guidance
    assert "renders as $0.00" in guidance


# ── the vendored copy is what production enforces ────────────────────────────


def test_authored_and_vendored_specs_are_byte_identical():
    # Only checkable where both trees exist; skip in a repo-only checkout (CI).
    with open(spec_paths.require_authored("spending_authorization.json"), "rb") as a, open(VENDORED, "rb") as v:
        assert a.read() == v.read(), (
            "backend/specs/spending_authorization.json differs from the authored spec; "
            f"fix: cp {AUTHORED} {VENDORED}"
        )


def test_spec_bans_load_at_runtime():
    from routers.banned_assertions import spec_bans_for

    bans = spec_bans_for("spending_authorization")
    assert bans, "spec_bans_for('spending_authorization') is empty — the ban layer is a no-op"
    assert any("[amount]" in b.lower() for b in bans)


# ── the completeness gate: an absent mandatory fact must be refused ─────────


def test_gate_demands_the_mandatory_facts():
    """A record with every fact absent must not pass the completeness gate."""
    missing = missing_spec_facts("spending_authorization", {})
    for field in MANDATORY_FIELDS:
        label = _fact(field)["label"].lower()
        assert any(label in m.lower() for m in missing), (
            f"gate did not report the absent {field} ({label!r}); it reported {missing!r}"
        )


@pytest.mark.parametrize("field", MANDATORY_FIELDS)
def test_gate_demands_each_mandatory_fact_when_only_it_is_absent(field):
    """Deleting exactly one mandatory fact must produce exactly that gap."""
    missing = missing_spec_facts("spending_authorization", _without(field))
    assert missing, f"gate passed a record with {field} absent"
    label = _fact(field)["label"].lower()
    assert any(label in m.lower() for m in missing), (
        f"{field} absent but the gate did not name it; it reported {missing!r}"
    )


def test_gate_passes_a_record_with_every_mandatory_fact_recorded():
    """The gate must not refuse a complete record, and must not invent a gap.

    NOTE: this PASSES today only because the gate returns [] for every record
    (there is no ``_SPEC_GATES`` entry for this template). It is a vacuous
    pass now and becomes a real requirement once the gate is added: a gate
    that over-reaches and refuses a complete record would fail here.
    """
    missing = missing_spec_facts("spending_authorization", dict(TRUST, **FULL))
    assert not missing, f"a complete record was refused: {missing!r}"


@pytest.mark.parametrize("field", OPTIONAL_FIELDS)
def test_gate_does_not_demand_an_optional_fact(field):
    """Vendor and source account are optional; their absence is not a gap.

    NOTE: like the complete-record test this is a vacuous pass today (the gate
    returns [] for every record). It becomes binding once the gate exists and
    guards against a gate that manufactures a gap for an optional fact.
    """
    missing = missing_spec_facts("spending_authorization", _without(field))
    label = _fact(field)["label"].lower()
    assert not [m for m in missing if label in m.lower()], (
        f"{field} is optional but the gate demanded it: {missing!r}"
    )


# ── the defect itself: an absent amount is never a placeholder or a zero ────


@pytest.mark.parametrize("field", MANDATORY_FIELDS + OPTIONAL_FIELDS)
def test_absent_fact_never_renders_as_a_bracket_placeholder(field):
    """The reported defect: each absent fact printed its placeholder, twice."""
    text = gen(_without(field))
    placeholder = PLACEHOLDERS[field]
    assert placeholder not in text, (
        f"absent {field} rendered the placeholder {placeholder!r}:\n{text}"
    )


def test_absent_amount_never_renders_as_zero_dollars():
    """The money doctrine: an absent amount is a stated absence, never $0.00."""
    text = gen(_without(AMOUNT))
    assert "$0.00" not in text, "an amount nobody recorded rendered as $0.00"
    assert not re.search(r"\$\s*0\b", text), f"absent amount rendered as a zero: {text!r}"


def test_absent_amount_is_stated_as_an_absence():
    """Absence must be stated in words a reader can see, not left blank."""
    text = gen(_without(AMOUNT)).lower()
    assert "not recorded" in text, (
        "an absent amount was not stated as an absence — the record is silent "
        "or prints a slot where the amount should be"
    )


@pytest.mark.parametrize("nullish", [None, "", "   "])
def test_null_or_blank_amount_never_renders_as_text_in_a_money_position(nullish):
    """`data.get(key, "[Amount]")` passes None and blank strings straight through."""
    text = gen(_without(AMOUNT, **{AMOUNT: nullish}))
    assert "$None" not in text
    assert "$   " not in text
    assert "[Amount]" not in text


def test_recorded_zero_renders_as_zero_dollars():
    """A trustee who recorded a zero recorded a fact; it renders as $0.00."""
    text = _doc(**{AMOUNT: 0})
    assert "$0.00" in text, f"a recorded zero did not render as $0.00: {text!r}"


def test_recorded_zero_is_not_confused_with_an_absent_amount():
    """The two states must produce visibly different records."""
    zero = _doc(**{AMOUNT: 0})
    absent = gen(_without(AMOUNT))
    assert "$0.00" in zero, f"a recorded zero did not render as $0.00: {zero!r}"
    assert "$0.00" not in absent, "an absent amount rendered as $0.00"
    assert "not recorded" in absent.lower()
    assert zero != absent


def test_recorded_amount_is_rendered_with_cents():
    """A recorded amount is money and is printed in money form."""
    text = _doc()
    assert "$12,500.00" in text, f"recorded amount not rendered in money form: {text!r}"


def test_recorded_facts_are_stated_verbatim():
    """Every recorded fact appears in the record as it was recorded."""
    text = _full_doc()
    assert "2026-02-15" in text
    assert FULL[PURPOSE] in text
    assert FULL[VENDOR] in text
    assert FULL[SOURCE] in text


@pytest.mark.parametrize("field", OPTIONAL_FIELDS)
def test_absent_optional_fact_is_stated_as_an_absence(field):
    """An optional fact may be blank; the record must say so rather than print a slot."""
    text = gen(_without(field)).lower()
    assert "not recorded" in text, (
        f"absent {field} was not stated as an absence:\n{text}"
    )


def test_absent_purpose_is_not_referenced_as_the_purpose_described_above():
    """The resolution points at 'the purpose described above' even when nothing is."""
    text = gen(_without(PURPOSE))
    assert "the purpose described above" not in text.lower(), (
        "the record refers to a purpose 'described above' although none was recorded"
    )


# ── the invented assertions ─────────────────────────────────────────────────


def test_never_hardcodes_a_unanimous_vote():
    """'Vote: Unanimous approval' was printed on every record, recorded or not."""
    text = _full_doc()
    assert "Unanimous approval" not in text


def test_recorded_vote_is_reproduced_not_replaced():
    """When the trustees recorded a vote, the record states that vote."""
    text = _full_doc()
    assert FULL["vote"] in text, f"recorded vote not reproduced: {text!r}"


def test_unrecorded_vote_is_stated_as_absent():
    """With no vote recorded the record must say so, in words."""
    text = gen(_without("vote"))
    lowered = text.lower()
    assert "unanimous approval" not in lowered
    assert "not recorded" in lowered, f"unrecorded vote was not stated as an absence: {text!r}"


def test_never_asserts_the_expenditure_exceeds_the_spending_threshold():
    """No threshold is collected or cited; the exceedance cannot be asserted."""
    text = _full_doc()
    assert "spending threshold" not in text
    assert "exceeds" not in text.lower()


def test_never_asserts_compliance_with_the_governance_policy():
    text = _full_doc()
    assert "governance policy" not in text
    assert "duly considered and approved" not in text


def test_never_asserts_necessity_reasonableness_or_best_interest():
    """Findings no trustee recorded, printed as findings of the trustees."""
    text = _full_doc()
    lowered = text.lower()
    for finding in ("necessary, reasonable", "best interest of the trust", "has been reviewed and determined"):
        assert finding not in lowered, f"record asserts the unrecorded finding {finding!r}"


def test_never_asserts_payment_or_payment_terms():
    """The record authorizes an expenditure; it does not prove or instruct payment."""
    text = _full_doc()
    assert "shall be paid" not in text.lower(), "record asserts a payment instruction"
    assert not re.search(r"\b(funds|payment) (was|were|has been|have been) (paid|made|sent)\b", text, re.I)


def test_never_asserts_a_ledger_entry_or_a_follow_up_review():
    """Two standing undertakings nobody recorded."""
    text = _full_doc()
    assert "Transaction Ledger" not in text
    assert "next regular meeting" not in text
    assert "funds were used" not in text


def test_never_hardcodes_an_effective_date():
    text = _full_doc()
    assert "Immediately upon adoption" not in text
    assert not re.search(r"^\s*Effective Date:", text, re.I | re.M), (
        "record states an effective date nobody recorded"
    )


# ── an emptied record must not become a signable authorization ───────────────


def test_empty_record_carries_no_placeholder_and_no_invented_fact():
    """The realistic failure: a trustee opens the template and submits it blank."""
    text = gen({})
    for placeholder in PLACEHOLDERS.values():
        assert placeholder not in text, f"empty record rendered {placeholder!r}"
    lowered = text.lower()
    for invented in ("unanimous approval", "spending threshold", "governance policy",
                     "necessary, reasonable", "transaction ledger", "next regular meeting"):
        assert invented not in lowered, f"empty record asserted {invented!r}"


def test_empty_record_states_that_no_amount_was_recorded():
    text = gen({}).lower()
    assert "$0.00" not in text
    assert "not recorded" in text
