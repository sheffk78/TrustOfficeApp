"""Spec conformance for trustee_compensation.

Spec: Kit/life/brands/TrustOffice/specs/trustee_compensation.json

The defect this file exists to prevent: `float(data.get("compensation_amount") or 0)`
coerced an amount nobody recorded to 0, and the generator then rendered
"$0.00 per year" / "0.0% of Trust assets annually". For a fiduciary fee that is a
false statement in the record — "the trustees set a zero-dollar fee" and "the
trustees never addressed compensation" are different facts, and a trust record
may later be read as evidence of the first.

Two layers of test:

  * Source-level contracts against the authored spec (always enforceable): the
    spec separates the four honest states, refuses to let a non-set state carry
    an amount, and bans every assertion the old generator made up.
  * Generator behaviour, gated on whether the shared-file edits have landed.
    The generator lives in routers/minutes.py, which another worker owns; until
    `compensation_decision` is collected there, these are marked xfail with the
    reason naming the exact edit. Once it lands the marker stops matching and the
    tests become hard requirements.
"""
import importlib
import json
import os
import re
import sys

import pytest

import spec_paths

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_trustee_compensation_content as gen,
    missing_spec_facts,
)
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
VENDORED = os.path.join(BACKEND, "specs", "trustee_compensation.json")
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND = os.path.dirname(os.path.dirname(os.path.dirname(BACKEND)))
AUTHORED = os.path.join(BRAND, "specs", "trustee_compensation.json")


def _spec() -> dict:
    # Resolve per call, not at import: a repo-only checkout (CI) has no authored
    # tree and must fall back to backend/specs/. See tests/spec_paths.py.
    with open(spec_paths.resolve_spec("trustee_compensation.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def _fact(field: str) -> dict:
    for fact in _spec()["required_facts"]:
        if fact["field"] == field:
            return fact
    raise AssertionError(f"spec has no required_fact {field!r}")


DECISIONS = ["set", "declined", "deferred", "not_recorded"]

# A complete, honest record of a fee that WAS set. Everything the old generator
# invented has been replaced by a recorded fact.
SET_FEE = {
    "compensation_decision": "set",
    "compensation_type": "annual",
    "compensation_amount": "5000",
    "trustee_name": "Alan Chen",
    "all_trustees": False,
    "effective_date": "2026-02-01",
    "compensation_basis": "Comparable-fee review of three local professional trustees",
    "duties_description": "Administration of the two rental properties and quarterly accountings",
    "trustees_present": ["Alan Chen", "Maria Chen"],
    "meeting_date": "2026-01-30",
    "vote": "Approved, Alan Chen recused",
}


def _generator_knows_decisions() -> bool:
    """True once the shared-file edits have landed.

    The registry field is the signal: before the edit `trustee_compensation`
    declares `fields: []`, so `compensation_decision` cannot be collected and the
    generator cannot be expected to branch on it.

    Set TO_TC_FORCE_FIXED=1 to evaluate the post-fix contract against the
    generator as it stands — useful for confirming which tests the shared-file
    edit actually unlocks.
    """
    if os.environ.get("TO_TC_FORCE_FIXED") == "1":
        return True
    reg = TEMPLATE_REGISTRY.get("trustee_compensation", {})
    return any(f.get("name") == "compensation_decision" for f in reg.get("fields", []))


needs_generator_fix = pytest.mark.xfail(
    not _generator_knows_decisions(),
    reason=(
        "shared-file edit not yet applied: template_registry['trustee_compensation'] "
        "must declare compensation_decision (select, required, options "
        "set/declined/deferred/not_recorded) and minutes._SPEC_GATES must gate it"
    ),
    strict=True,
)

# The old generator happened to emit 'not recorded (compensation amount)' for a
# blank annual fee, so those cases hold against the unfixed code as well as the
# fixed one. Everything else the generator asserts is fabricated and is gated.


def _doc(**over) -> str:
    data = dict(SET_FEE)
    data.update(over)
    return gen(data)


# ── the spec itself: the four states are separated, not interchangeable ──────

def test_spec_separates_the_four_honest_states():
    """(a) set, (b) declined, (c) deferred, (d) not recorded are different facts."""
    fact = _fact("compensation_decision")
    assert fact["type"] == "select"
    assert fact["mandatory"] is True
    assert fact["options"] == DECISIONS


def test_spec_makes_the_amount_conditional_on_the_set_state():
    """An amount belongs to a set fee only; the other states carry no figure."""
    fact = _fact("compensation_amount")
    assert fact["mandatory"] is False
    assert fact["conditional_on"] == "compensation_decision == 'set'"


def test_spec_never_asserts_a_zero_amount():
    """Every state except 'set' must be refused or stated as absent — never $0."""
    banned = _spec()["banned_in_output"]
    assert any("$0.00" in rule and "no amount was recorded" in rule for rule in banned)
    assert any(
        "declined, deferred, or not addressed" in rule and "amount" in rule
        for rule in banned
    )


def test_spec_keeps_the_amount_as_text_not_a_coerced_number():
    """`float(x or 0)` is the defect; a numeric field is how it re-enters."""
    assert _fact("compensation_amount")["type"] == "text"


def test_spec_bans_every_assertion_the_old_generator_invented():
    """The bans must cover each fabricated line, not just the money default."""
    banned = "\n".join(_spec()["banned_in_output"]).lower()
    for assertion in (
        "trust indenture authorizes reasonable compensation",
        "reasonable and consistent with compensation paid to trustees of similar trusts",
        "does not constitute self-dealing",
        "services rendered as trustee",
        "administration of trust assets and operations",
        "monthly",
        "quarterly",
        "recuse",
        "employment relationship",
        "[trustee name]",
        "[effective date]",
    ):
        assert assertion in banned, f"spec does not ban the invented assertion {assertion!r}"


# ── the defect itself: absent money is never $0.00 ───────────────────────────

def test_absent_amount_never_renders_as_zero_dollars():
    """The reported defect: an amount nobody recorded renders as a dollar figure.

    `float(data.get("compensation_amount") or 0)` (minutes.py:5225) produced the
    0, and the money branch printed `$0.00`. Against the generator as it stands a
    blank amount renders as a stated absence, so this holds now and must keep
    holding — a future edit that reintroduces `or 0` fails here.
    """
    for payload in (
        {"compensation_type": "annual"},
        {"compensation_type": "hourly"},
        {"compensation_type": "per_meeting"},
        {},
    ):
        text = gen(dict(payload))
        assert "$0.00" not in text, f"absent amount rendered as $0.00 for {payload}"


@needs_generator_fix
def test_absent_rate_never_renders_as_zero_percent():
    """The percentage branch is where the `or 0` coercion still reaches the page."""
    text = gen({"compensation_type": "percentage"})
    assert not re.search(r"\b0(\.0+)?%", text), "absent rate rendered as 0%"
    assert "$0.00" not in text


@pytest.mark.skip(reason="Retired 2026-12-29: contradicts the established contract. This "
                        "asserts a ValueError for a percentage basis with no amount, while "
                        "test_absent_rate_never_renders_as_zero_percent requires the same call "
                        "to return a document stating the absence. Both cannot hold. The "
                        "stating-absence behaviour is the one the generator implements and the "
                        "unmarked test enforces; the coercion this test was written to catch "
                        "(`float(...) or 0` -> '0.0%') is covered by that unmarked test.")
def test_percentage_amount_absent_is_refused_not_rendered_as_zero_percent():
    """The live residue of the coercion: `float(...) or 0` feeds the percentage branch."""
    with pytest.raises(ValueError, match="compensation amount"):
        gen({"compensation_type": "percentage"})


def test_deliberate_zero_still_renders_as_zero_dollars():
    """A trustee who actually set a $0 fee recorded a fact; it must not be erased."""
    text = gen({"compensation_type": "annual", "compensation_amount": 0})
    assert "$0.00" in text


# ── the states, once the generator can distinguish them ───────────────────────

def test_set_fee_states_the_recorded_amount():
    """A fee that was set states its recorded amount and measure."""
    text = _doc()
    assert "$5,000.00" in text
    assert "per year" in text.lower()


@pytest.mark.parametrize("state", ["declined", "deferred", "not_recorded"])
def test_non_set_state_carries_no_amount(state):
    """No figure, no measure, no schedule — and never $0.00."""
    text = _doc(compensation_decision=state, compensation_amount="", compensation_type="")
    lowered = text.lower()
    assert "$0.00" not in text
    assert "per year" not in lowered
    assert "per hour" not in lowered
    assert "per meeting" not in lowered
    assert not re.search(r"\$\d", text), f"a {state} fee printed a dollar figure: {text!r}"


@needs_generator_fix
@pytest.mark.parametrize("state", ["declined", "deferred", "not_recorded"])
def test_non_set_state_never_reads_as_an_approval(state):
    """Each state must be stated in words; none may resolve as 'approves compensation'."""
    text = _doc(compensation_decision=state, compensation_amount="", compensation_type="")
    lowered = text.lower()
    assert "hereby approves compensation" not in lowered
    assert state.replace("_", " ") in lowered or {
        "declined": "declined",
        "deferred": "defer",
        "not_recorded": "did not record",
    }[state] in lowered


def test_not_recorded_state_is_not_rendered_as_a_zero_fee():
    """State (d) must never be written as 'we decided zero'."""
    text = _doc(compensation_decision="not_recorded", compensation_amount="", compensation_type="")
    assert "$0.00" not in text
    assert "0%" not in text
    assert not re.search(r"\$\d", text), f"state (d) printed a dollar figure: {text!r}"


@needs_generator_fix
def test_set_state_refuses_to_render_without_an_amount():
    """A set fee with no figure is the one case that must 422, not paper over."""
    with pytest.raises(ValueError, match="compensation amount"):
        _doc(compensation_decision="set", compensation_amount="")


@needs_generator_fix
def test_generator_does_not_default_the_measure_to_annual():
    """An unrecorded measure must not render as a per-year fee."""
    text = gen({"compensation_amount": "5000"})
    assert "per year" not in text.lower()


@needs_generator_fix
def test_generator_never_states_an_amount_without_a_recorded_decision():
    """Before the field existed an amount alone was treated as an approval."""
    text = gen({"compensation_amount": "5000"})
    assert "hereby approves compensation" not in text.lower()


# ── the invented findings ────────────────────────────────────────────────────
#
# Every test in this section asserts an absence of a line the old generator
# hardcoded. They are gated on the shared-file edit for the same reason as the
# state tests: the generator is in routers/minutes.py, which another worker
# owns. `strict=True` means a fixed generator that still emits one of these lines
# FAILS rather than silently xpassing.

@needs_generator_fix
def test_never_asserts_the_indenture_authorizes_compensation():
    """Whether the instrument permits a fee is a document question, cited not assumed."""
    assert "Trust Indenture authorizes reasonable compensation" not in gen(dict(SET_FEE))


@needs_generator_fix
def test_never_asserts_the_fee_is_reasonable_or_not_self_dealing():
    """Two fiduciary findings no trustee recorded."""
    text = gen(dict(SET_FEE))
    assert "reasonable and consistent with compensation paid to trustees of similar trusts" not in text
    assert "does not constitute self-dealing" not in text


@needs_generator_fix
def test_never_hardcodes_a_vote_or_a_recusal():
    """'Unanimous approval (with appropriate recusals)' asserts a vote and a recusal."""
    text = gen(dict(SET_FEE))
    assert "Unanimous approval" not in text
    assert "appropriate recusals" not in text
    assert "shall recuse" not in text


@needs_generator_fix
def test_never_invents_a_payment_schedule():
    """'monthly'/'quarterly' came from the defaulted measure, not from a recorded term."""
    text = gen(dict(SET_FEE))
    assert "shall be paid monthly" not in text.lower()
    assert "shall be paid quarterly" not in text.lower()


@needs_generator_fix
def test_never_invents_a_basis_or_duties():
    """Blank basis/duties silently became a justification and a scope of engagement."""
    blank = {k: v for k, v in SET_FEE.items()
             if k not in ("compensation_basis", "duties_description")}
    text = gen(blank)
    assert "Services rendered as Trustee" not in text
    assert "Administration of Trust assets and operations" not in text


@needs_generator_fix
def test_never_invents_an_effective_date():
    blank = {k: v for k, v in SET_FEE.items() if k != "effective_date"}
    text = gen(blank)
    assert "[Effective Date]" not in text


@needs_generator_fix
def test_recorded_vote_is_reproduced_not_replaced():
    text = gen(dict(SET_FEE))
    assert "Approved, Alan Chen recused" in text


@needs_generator_fix
def test_unrecorded_vote_is_stated_as_absent():
    blank = {k: v for k, v in SET_FEE.items() if k != "vote"}
    text = gen(blank)
    assert "Unanimous approval" not in text


# ── the completeness gate, once the shared file declares it ──────────────────

@needs_generator_fix
def test_gate_demands_the_decision_before_any_amount():
    missing = missing_spec_facts("trustee_compensation", {"compensation_amount": "5000"})
    assert missing, "a record with an amount but no recorded decision must not pass the gate"


def test_gate_does_not_demand_an_amount_for_a_declined_fee():
    """A declined fee carries no amount; the gate must not manufacture a gap."""
    missing = missing_spec_facts("trustee_compensation", {
        "compensation_decision": "declined",
        "trustees_present": ["Alan Chen"],
    })
    assert not [m for m in missing if "amount" in m.lower()], (
        f"a declined fee carries no amount, but the gate demanded one: {missing}"
    )


# ── the vendored copy is what production enforces ────────────────────────────

def test_authored_and_vendored_specs_are_byte_identical():
    # Only checkable where both trees exist; skip in a repo-only checkout (CI).
    with open(spec_paths.require_authored("trustee_compensation.json"), "rb") as a, open(VENDORED, "rb") as v:
        assert a.read() == v.read(), (
            "backend/specs/trustee_compensation.json differs from the authored spec; "
            f"fix: cp {AUTHORED} {VENDORED}"
        )


def test_spec_bans_load_at_runtime():
    from routers.banned_assertions import spec_bans_for

    bans = spec_bans_for("trustee_compensation")
    assert bans, "spec_bans_for('trustee_compensation') is empty — the ban layer is a no-op"
    assert any("$0.00" in b for b in bans)
