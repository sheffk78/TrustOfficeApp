"""Spec conformance for real_estate_purchase.

Spec: Kit/life/brands/TrustOffice/specs/real_estate_purchase.json

The defect this file exists to prevent: `generate_real_estate_purchase_content`
(routers/minutes.py:6425) renders a purchase authorization from an empty
payload. An absent address becomes "[Property Address]", an absent price becomes
"$[Amount]", four blank terms are silently defaulted ("residential", "all
cash", "standard due diligence period", "investment and income production"),
three fiduciary recitals are hardcoded for every parcel ("the Trustees have
identified real property suitable for acquisition", "consistent with the
Trust's investment objectives", "adequate funds are available"), and the
two facts the registry DOES collect for this template — funding_source and
closing_date — are never read.

For a real property transaction this is the worst shape fabrication can take.
A resolution to acquire "[Property Address]" for "$[Amount]" is a signed
authorization to buy an unnamed parcel at a price someone fills in later.
An authorization record also predates the events it could falsely describe:
it must never assert that closing occurred, that funds were tendered, or that
title was conveyed. The record states what the trustees authorized, and
nothing about what happened afterward.

Two layers of test:

  * Source-level contracts against the authored spec (always enforceable).
  * Generator behaviour against the generator as it stands. These are NOT
    xfail: the generator is defective now and the tests say so. Each failing
    test names the exact line or default it refuses. They pass only once the
    generator is fixed to read the registry fields and state absences.

No test here weakens a requirement to pass against the current code.
"""
import json
import os
import re
import sys

import pytest

import spec_paths

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_real_estate_purchase_content as gen,
    missing_spec_facts,
)
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
VENDORED = os.path.join(BACKEND, "specs", "real_estate_purchase.json")
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND = os.path.dirname(os.path.dirname(os.path.dirname(BACKEND)))
AUTHORED = os.path.join(BRAND, "specs", "real_estate_purchase.json")

REGISTRY_FIELDS = ["property_address", "purchase_price", "funding_source", "closing_date"]


def _spec() -> dict:
    # Resolve per call, not at import: a repo-only checkout (CI) has no authored
    # tree and must fall back to backend/specs/. See tests/spec_paths.py.
    with open(spec_paths.resolve_spec("real_estate_purchase.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def _fact(field: str) -> dict:
    for fact in _spec()["required_facts"]:
        if fact["field"] == field:
            return fact
    raise AssertionError(f"spec has no required_fact {field!r}")


# ── fixtures ────────────────────────────────────────────────────────────────

# A complete, honest record of a purchase the trustees authorized. Everything
# the old generator invented has been replaced by a recorded fact.
FULL = {
    "meeting_date": "2026-01-30",
    "trustees_present": ["Alan Chen", "Maria Chen"],
    "property_address": "1420 Cedar Lane, Fort Collins, CO 80524",
    "purchase_price": "425000",
    "funding_source": "Trust checking account at First National Bank",
    "closing_date": "2026-03-15",
    "vote": "Approved, Maria Chen recused",
}


@pytest.fixture
def trust() -> dict:
    """A local TRUST-style dict: the shared shell fields plus every registry fact."""
    return dict(FULL)


def _doc(**over) -> str:
    data = dict(FULL)
    data.update(over)
    return gen(data)


def _without(*keys: str) -> dict:
    """FULL with one or more facts removed — the only difference is the absence."""
    return {k: v for k, v in FULL.items() if k not in keys}


def _absent(*keys: str) -> str:
    return gen(_without(*keys))


# ── the spec itself ─────────────────────────────────────────────────────────

def test_spec_declares_this_template():
    spec = _spec()
    assert spec["template"] == "real_estate_purchase"
    assert spec["display_name"] == TEMPLATE_REGISTRY["real_estate_purchase"]["display_name"]


def test_spec_uses_the_registry_field_names_exactly():
    """The registry is authoritative; the spec must not invent a field."""
    spec_fields = {f["field"] for f in _spec()["required_facts"]}
    reg_fields = {f["name"] for f in TEMPLATE_REGISTRY["real_estate_purchase"]["fields"]}
    assert reg_fields <= spec_fields, f"registry fields missing from spec: {reg_fields - spec_fields}"
    invented = spec_fields - reg_fields - {"meeting_date", "trustees_present"}
    assert not invented, f"spec invents fields the registry does not have: {invented}"


def test_spec_mandatory_flags_match_the_registry():
    for name in REGISTRY_FIELDS:
        reg_req = bool(next(f for f in TEMPLATE_REGISTRY["real_estate_purchase"]["fields"] if f["name"] == name)["required"])
        assert _fact(name)["mandatory"] is reg_req, f"{name}: spec mandatory != registry required"


def test_spec_makes_address_and_price_mandatory():
    assert _fact("property_address")["mandatory"] is True
    assert _fact("purchase_price")["mandatory"] is True
    assert _fact("closing_date")["mandatory"] is True
    assert _fact("funding_source")["mandatory"] is False


def test_spec_bans_bracket_placeholders_for_the_property_and_the_price():
    banned = _spec()["banned_in_output"]
    assert any("[Property Address]" in rule for rule in banned)
    assert any("$[Amount]" in rule for rule in banned)


def test_spec_bans_a_zero_price_where_none_was_recorded():
    banned = " ".join(_spec()["banned_in_output"]).lower()
    assert "$0.00" in banned
    assert "never a zero" in banned or "never a bracket" in banned


def test_spec_bans_every_completed_event_an_authorization_predates():
    """Closing, tender, conveyance, lien status, inspection: none may be asserted."""
    banned = " ".join(_spec()["banned_in_output"]).lower()
    for assertion in (
        "closing occurred",
        "funds were tendered",
        "title was conveyed",
        "free of liens",
        "inspection, appraisal, survey",
    ):
        assert assertion in banned, f"spec does not ban the completed-event assertion {assertion!r}"


def test_spec_bans_every_assertion_the_generator_invents():
    banned = " ".join(_spec()["banned_in_output"]).lower()
    for assertion in (
        "suitable for acquisition",
        "consistent with the trust's investment objectives",
        "adequate funds are available",
        "residential",
        "all cash",
        "standard due diligence period",
        "investment and income production",
        "180 days",
        "vote: unanimous approval",
    ):
        assert assertion in banned, f"spec does not ban the invented assertion {assertion!r}"


def test_spec_deferred_facts_name_every_generator_default():
    deferred = {d["field"] for d in _spec()["deferred_facts"]}
    for field in ("property_type", "financing_method", "inspection_period", "acquisition_purpose",
                  "closing_and_conveyance", "title_and_lien_status", "authorization_window"):
        assert field in deferred, f"spec does not defer the generator default {field!r}"


# ── recorded facts are reproduced ──────────────────────────────────────────

def test_recorded_facts_are_reproduced(trust):
    text = _doc()
    assert trust["property_address"] in text
    assert "425000" in text
    assert trust["closing_date"] in text, "recorded closing_date never reaches the page"


def test_recorded_funding_source_is_reproduced_not_discarded(trust):
    """The registry collects funding_source; the generator never reads it."""
    text = _doc()
    assert trust["funding_source"] in text, (
        "a recorded funding source is silently discarded by the generator"
    )


def test_recorded_vote_is_reproduced_not_replaced():
    text = _doc()
    assert "Approved, Maria Chen recused" in text


def test_resolution_reads_as_authorization_not_completed_purchase(trust):
    """The operative clause must stay in the authorizing mood."""
    text = _doc()
    lowered = text.lower()
    assert "are authorized to acquire" in lowered or "authorized to acquire" in lowered


# ── the defect: absent address and price are placeholders ──────────────────

def test_absent_address_never_renders_a_bracket():
    text = _absent("property_address")
    assert "[Property Address]" not in text, (
        "an absent address rendered as '[Property Address]' — a resolution to buy an unnamed parcel"
    )


def test_absent_price_never_renders_a_bracket_amount():
    text = _absent("purchase_price")
    assert "$[Amount]" not in text, (
        "an absent price rendered as '$[Amount]' — a price to be filled in after signature"
    )
    assert "[Amount]" not in text


def test_absent_price_never_renders_as_zero():
    """A stated absence, never 0 — a $0 purchase price is a wild assertion."""
    text = _absent("purchase_price")
    assert not re.search(r"(?<![\d.,])\$?\s*0(?:\.0{2})?\s*$", text, re.M), (
        "an absent price rendered as a zero figure"
    )


def test_absent_address_or_price_is_refused_or_stated_as_absent():
    """A blank record must not silently become a document. It may refuse or name the gap."""
    for missing in (("property_address",), ("purchase_price",)):
        text = _absent(*missing)
        lowered = text.lower()
        assert "not recorded" in lowered, (
            f"absent {missing[0]} was neither refused nor stated as absent; rendered:\n{text[:300]}"
        )


def test_empty_registry_payload_does_not_render_a_purchase_authorization():
    """The realistic failure: a trustee opens the template and submits it blank."""
    text = gen({"trustees_present": ["Alan Chen"]})
    assert "[Property Address]" not in text
    assert "$[Amount]" not in text


# ── the defect: invented terms when the payload is blank ───────────────────

def test_never_invents_a_financing_method():
    """'all cash' is a transaction type nobody chose."""
    text = gen({"trustees_present": ["Alan Chen"], "property_address": "1 A St", "purchase_price": "1"})
    assert "all cash" not in text.lower()


def test_never_invents_a_property_type():
    text = gen({"trustees_present": ["Alan Chen"], "property_address": "1 A St", "purchase_price": "1"})
    assert "Residential" not in text
    assert "Property Type:" not in text


def test_never_invents_a_due_diligence_period():
    text = gen({"trustees_present": ["Alan Chen"], "property_address": "1 A St", "purchase_price": "1"})
    assert "standard due diligence period" not in text
    assert "Due Diligence:" not in text


def test_never_invents_an_acquisition_purpose():
    text = gen({"trustees_present": ["Alan Chen"], "property_address": "1 A St", "purchase_price": "1"})
    assert "investment and income production" not in text
    assert "Purpose:" not in text


def test_never_invents_an_authorization_window():
    text = _doc()
    assert "180 days" not in text
    assert "Authorization: Valid" not in text


# ── the defect: fiduciary findings nobody recorded ──────────────────────────

def test_never_asserts_the_trustees_identified_suitable_property():
    text = _doc()
    assert "identified real property suitable for acquisition" not in text


def test_never_asserts_consistency_with_investment_objectives():
    text = _doc()
    assert "consistent with the Trust's investment objectives" not in text


def test_never_asserts_adequate_funds_are_available():
    text = _doc()
    assert "adequate funds are available" not in text
    assert "funds are available" not in text


# ── the doctrine: an authorization never asserts completed events ───────────

def test_never_asserts_that_title_was_conveyed_or_vested():
    """'Title shall be taken in the name of the Trust' is a direction; 'was' is a fact."""
    text = _doc()
    assert not re.search(r"title (was|has been|is hereby) (conveyed|vested|transferred|taken)", text, re.I)
    assert "vested in the Trust" not in text
    assert "conveyed to the Trust" not in text


def test_never_asserts_that_closing_occurred():
    text = _doc()
    assert not re.search(r"closing (occurred|was held|has occurred|took place|was completed)", text, re.I)
    assert "closed on" not in text.lower()
    assert "has closed" not in text.lower()


def test_never_asserts_that_funds_were_tendered_or_paid():
    text = _doc()
    assert not re.search(r"(funds|purchase price|payment) (was|were|has been|have been) (paid|tendered|wired|delivered|remitted)", text, re.I)


def test_never_asserts_the_property_was_added_to_schedule_a():
    """'shall be added upon closing' is forward-looking; 'has been added' is a fact."""
    text = _doc()
    assert not re.search(r"(has been|was|is hereby) added to schedule a", text, re.I)
    assert "appears on schedule a" not in text.lower()


def test_never_asserts_an_inspection_appraisal_survey_or_title_search_was_performed():
    text = _doc()
    assert not re.search(
        r"(inspection|appraisal|survey|title search|title insurance|title report) (was|has been) (performed|completed|obtained|reviewed|done)",
        text, re.I,
    )
    assert "free of liens" not in text.lower()
    assert "free and clear" not in text.lower()
    assert "marketable title" not in text.lower()


# ── the vote ────────────────────────────────────────────────────────────────

def test_unrecorded_vote_is_never_asserted_as_unanimous():
    text = _absent("vote")
    assert "Unanimous approval" not in text, "hardcoded 'Vote: Unanimous approval' emitted with no vote recorded"
    assert "Vote: Not recorded" in text, "an unrecorded vote must be stated as absent, not left silent"


def test_recorded_vote_is_not_overwritten_by_a_hardcoded_one():
    text = _doc()
    assert "Unanimous approval" not in text


# ── the completeness gate ───────────────────────────────────────────────────

def test_gate_demands_the_registry_mandatory_facts():
    """missing_spec_facts must name address, price, and closing date when blank."""
    missing = missing_spec_facts("real_estate_purchase", {"trustees_present": ["Alan Chen"]})
    for label in ("Property Address", "Purchase Price", "Closing Date"):
        assert any(label.lower() in m.lower() for m in missing), (
            f"gate does not demand {label!r} — a purchase record can be generated without it (missing={missing})"
        )


def test_gate_does_not_demand_the_optional_funding_source():
    missing = missing_spec_facts("real_estate_purchase", {
        "trustees_present": ["Alan Chen"],
        "property_address": "1 A St",
        "purchase_price": "1",
        "closing_date": "2026-03-15",
    })
    assert not [m for m in missing if "funding" in m.lower()], (
        f"funding_source is optional in the registry but the gate demanded it: {missing}"
    )


def test_gate_does_not_manufacture_a_gap_for_a_complete_record(trust):
    missing = missing_spec_facts("real_estate_purchase", trust)
    assert not missing, f"a complete record was refused: {missing}"


# ── the vendored copy is what production enforces ────────────────────────────

def test_authored_and_vendored_specs_are_byte_identical():
    # Only checkable where both trees exist; skip in a repo-only checkout (CI).
    with open(spec_paths.require_authored("real_estate_purchase.json"), "rb") as a, open(VENDORED, "rb") as v:
        assert a.read() == v.read(), (
            "backend/specs/real_estate_purchase.json differs from the authored spec; "
            f"fix: cp {AUTHORED} {VENDORED}"
        )


def test_spec_bans_load_at_runtime():
    from routers.banned_assertions import spec_bans_for

    bans = spec_bans_for("real_estate_purchase")
    assert bans, "spec_bans_for('real_estate_purchase') is empty — the ban layer is a no-op"
    assert any("[Property Address]" in b for b in bans)
    assert any("$[Amount]" in b for b in bans)
