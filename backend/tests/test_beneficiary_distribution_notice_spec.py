"""Spec conformance for beneficiary_distribution_notice.

Spec: Kit/life/brands/TrustOffice/specs/beneficiary_distribution_notice.json

The defects this file exists to prevent, all in
`routers/minutes.py generate_beneficiary_distribution_notice_content`:

  1. Five blank-fill placeholders. `data.get("beneficiary_name",
     "[Beneficiary Name]")` and four siblings turn an absent fact into a
     bracket a trustee could sign: [Beneficiary Name], $[Amount], [Purpose],
     [Date], [Trustee Name].
  2. Asserted completion. A NOTICE announces a distribution that has not yet
     happened; the generator wrote it in the tense of a finished act —
     "hereby confirms the distribution", "This distribution was made in
     accordance with", "This distribution is made without prejudice".
  3. Invented authorization. "the Board of Trustees has approved a
     distribution" and "the distribution has been duly authorized and
     documented in the Trust's records" — two recitals nobody recorded; the
     approval belongs to the distribution resolution, not the notice.
  4. Invented trustee. `[Trustee Name]` is named as the authorizing and the
     notifying trustee.
  5. Defaulted date. `[Date]` is printed as the disbursement date.
  6. Hardcoded vote and adoption. "Vote: Unanimous approval" and
     "Effective Date: Immediately upon adoption".
  7. No gate. `minutes._SPEC_GATES` has no entry for this template, so a
     record with no beneficiary, no amount, and no purpose passes the
     completeness gate.

No test here is marked xfail. The generator is in a shared file another
worker owns and this file does not touch it; the failing tests ARE the
defect list, and each names the exact line to fix. A test that passes today
passes because the universal ban layer (routers/banned_assertions.py) or
the generator's own luck already covers it — those are kept so a future
edit that reintroduces a defect fails here.
"""
import json
import os
import re
import sys

import pytest

import spec_paths

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.minutes import (  # noqa: E402
    generate_beneficiary_distribution_notice_content as gen,
    generate_template_document,
    missing_spec_facts,
)
from routers.banned_assertions import BannedAssertion  # noqa: E402
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
VENDORED = os.path.join(BACKEND, "specs", "beneficiary_distribution_notice.json")
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND = os.path.dirname(os.path.dirname(os.path.dirname(BACKEND)))
AUTHORED = os.path.join(BRAND, "specs", "beneficiary_distribution_notice.json")

TEMPLATE = "beneficiary_distribution_notice"


def _spec() -> dict:
    # Resolve per call, not at import: a repo-only checkout (CI) has no authored
    # tree and must fall back to backend/specs/. See tests/spec_paths.py.
    with open(spec_paths.resolve_spec("beneficiary_distribution_notice.json"), "r", encoding="utf-8") as fh:
        return json.load(fh)


def _fact(field: str) -> dict:
    for fact in _spec()["required_facts"]:
        if fact["field"] == field:
            return fact
    raise AssertionError(f"spec has no required_fact {field!r}")


# A complete, honest record of a notice the trustees are giving. Every value
# is something a trustee typed; nothing here is supplied by the generator.
TRUST = {
    "name": "Smith Family Trust",
    "trustees": ["Alan Chen", "Maria Chen"],
    "trust_type": "revocable",
}

FULL = {
    "beneficiary_name": "Jane Smith",
    "distribution_amount": "15000",
    "distribution_purpose": "Education expenses for fall semester tuition",
    "distribution_date": "2026-02-15",
    "trustee_name": "Alan Chen",
    "trustees_present": ["Alan Chen", "Maria Chen"],
    "meeting_date": "2026-01-30",
    "meeting_type": "in_person",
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


def _wrapped(data: dict) -> str:
    """The document as production renders it: shell + generator + ban layer."""
    return generate_template_document(dict(TRUST), TEMPLATE, dict(data))


# ── the spec itself ──────────────────────────────────────────────────────────

# The registry is authoritative for field names. The spec must describe
# exactly the fields the form collects, under their registry names.
REGISTRY_FIELDS = {
    f["name"]: f for f in TEMPLATE_REGISTRY[TEMPLATE]["fields"]
}


def test_spec_describes_exactly_the_registry_fields():
    """The spec must not invent a field name; registry ids are authoritative."""
    spec_fields = {f["field"] for f in _spec()["required_facts"]}
    assert spec_fields == set(REGISTRY_FIELDS), (
        f"spec required_facts {sorted(spec_fields)} != registry fields "
        f"{sorted(REGISTRY_FIELDS)}"
    )


@pytest.mark.parametrize("field", sorted(REGISTRY_FIELDS))
def test_spec_matches_registry_required_flag(field):
    """mandatory in the spec == required in the registry, per field."""
    assert _fact(field)["mandatory"] is REGISTRY_FIELDS[field]["required"]


@pytest.mark.parametrize("field", sorted(REGISTRY_FIELDS))
def test_spec_matches_registry_type(field):
    """The registry's widget type is the fact's type. No field is promoted to
    currency or date by the spec — distribution_amount and distribution_date
    are text in the registry and must stay text here."""
    assert _fact(field)["type"] == REGISTRY_FIELDS[field]["type"]


def test_spec_declares_the_template_and_the_prospective_mode():
    spec = _spec()
    assert spec["template"] == TEMPLATE
    assert spec["document_kind"] == "minutes"
    assert spec["spec_version"] == "1.0"
    assert spec["created"] == "2026-12-29"
    assert spec["author"] == "Kit"


def test_spec_never_promotes_amount_or_date_to_currency_or_date():
    """`$` + `[Amount]` and a defaulted date are the defects; a currency or
    date widget is how a coercion re-enters."""
    assert _fact("distribution_amount")["type"] == "text"
    assert _fact("distribution_date")["type"] == "text"


def test_spec_requires_beneficiary_amount_and_purpose():
    for field in ("beneficiary_name", "distribution_amount", "distribution_purpose"):
        assert _fact(field)["mandatory"] is True, f"{field} must be mandatory"


def test_spec_leaves_trustee_and_date_optional_as_stated_absences():
    """Optional means 'a record may state no value', never 'the generator
    fills one in'. The spec's own note must say so."""
    for field in ("trustee_name", "distribution_date"):
        fact = _fact(field)
        assert fact["mandatory"] is False
        assert "never" in fact["note"].lower(), (
            f"{field} note must state the generator never supplies a value"
        )


def test_spec_bans_every_placeholder_the_generator_emits():
    banned = "\n".join(_spec()["banned_in_output"])
    for placeholder in ("[Beneficiary Name]", "[Amount]", "[Purpose]", "[Date]", "[Trustee Name]"):
        assert placeholder in banned, f"spec does not ban the placeholder {placeholder!r}"


def test_spec_bans_every_completed_act_phrase():
    """A notice is prospective. Each completed-act phrasing must be banned by
    name so the ban layer and a future generator both see it."""
    banned = "\n".join(_spec()["banned_in_output"]).lower()
    for phrase in (
        "was distributed",
        "was paid",
        "has been paid",
        "was made",
        "beneficiary received",
        "hereby confirms the distribution",
    ):
        assert phrase in banned, f"spec does not ban the completed-act phrase {phrase!r}"


def test_spec_bans_every_invented_recital():
    banned = "\n".join(_spec()["banned_in_output"]).lower()
    for recital in (
        "has approved the distribution",
        "duly authorized",
        "documented in the trust's records",
        "distribution standards",
        "fiduciary duty",
        "record of this distribution shall be maintained",
        "without prejudice",
        "ongoing obligation or entitlement",
        "vote: unanimous approval",
        "effective date: immediately upon adoption",
    ):
        assert recital in banned, f"spec does not ban the invented recital {recital!r}"


def test_spec_names_every_defect_in_the_generator():
    """Every fabrication enumerated in the generator's source must appear in
    the spec as a closes_defect, a deferred fact, or a banned line."""
    spec_text = json.dumps(_spec()).lower()
    for defect in (
        "[beneficiary name]",      # placeholder fallback
        "$[amount]",               # placeholder with an added dollar sign
        "[purpose]",               # placeholder purpose
        "[date]",                  # defaulted/placeholder date
        "[trustee name]",          # invented trustee
        "has approved a distribution",  # asserted authorization
        "duly authorized",         # asserted authorization
        "hereby confirms",         # asserted completion
        "was made",                # asserted completion
        "is made without prejudice",  # asserted legal ruling
        "shall be maintained",      # invented undertaking
        "unanimous approval",      # hardcoded vote
        "immediately upon adoption",   # hardcoded effective date
    ):
        assert defect in spec_text, f"spec does not name the generator defect {defect!r}"


# ── placeholders: an absent fact is never a bracket a trustee can sign ────────
#
# The universal `refuse` rule already catches [Beneficiary Name], [Amount] and
# [Trustee Name] at the wrapper (routers/banned_assertions.py). These tests
# hold the RAW generator to the same standard: the generator must not emit a
# placeholder in the first place, so correctness does not depend on a second
# layer catching it. [Purpose] and [Date] are NOT in the refuse list, so
# those survive all the way to the signed document today.


def test_absent_beneficiary_never_renders_a_placeholder():
    """The generator itself now refuses a nameless notice (2026-12-30): a direct
    call used to render 'to , for the following purpose'. Refusing is the point —
    the assertion is that no bracket escapes, however the refusal arrives."""
    try:
        text = gen(_without("beneficiary_name"))
    except Exception:
        return
    assert "[Beneficiary Name]" not in text


def test_absent_amount_never_renders_a_placeholder():
    text = gen(_without("distribution_amount"))
    assert "[Amount]" not in text
    assert "$[" not in text


def test_absent_purpose_never_renders_a_placeholder():
    """[Purpose] is not in the ban layer's refuse list — the raw text reaches
    the document, twice (fact block and resolving clause)."""
    text = gen(_without("distribution_purpose"))
    assert "[Purpose]" not in text


def test_absent_date_never_renders_a_placeholder():
    """[Date] is not in the ban layer's refuse list either."""
    text = gen(_without("distribution_date"))
    assert "[Date]" not in text


def test_absent_trustee_never_renders_a_placeholder():
    text = gen(_without("trustee_name"))
    assert "[Trustee Name]" not in text


def test_blank_values_never_render_placeholders():
    """An empty string is an absent fact, not a value to bracket.

    A blank beneficiary now refuses outright (2026-12-30) rather than rendering a
    nameless notice. Refusal is a stronger form of the same rule, so the test
    accepts either — what it will not accept is a bracket reaching the document.
    """
    try:
        text = gen(_blank("beneficiary_name", "distribution_amount", "distribution_purpose",
                          "distribution_date", "trustee_name"))
    except Exception:
        return
    for placeholder in ("[Beneficiary Name]", "[Amount]", "[Purpose]", "[Date]", "[Trustee Name]"):
        assert placeholder not in text, f"blank input rendered {placeholder!r}"


def test_purpose_placeholder_never_reaches_the_wrapped_document():
    """End-to-end: a missing purpose must not reach the document a trustee
    signs. Today it does — [Purpose] is not in the ban layer's refuse list,
    so it survives the wrapper in both the fact block and the resolving
    clause. The record must state the absence or refuse, never bracket it."""
    text = _wrapped(_without("distribution_purpose"))
    assert "[Purpose]" not in text, (
        "[Purpose] reached the rendered document; the generator must refuse or "
        f"state the absence: {text[:200]!r}"
    )


def test_date_placeholder_never_reaches_the_wrapped_document():
    """End-to-end: same for [Date] — no refuse rule, so it reaches the signed
    document as the disbursement date."""
    text = _wrapped(_without("distribution_date"))
    assert "[Date]" not in text, (
        "[Date] reached the rendered document; the generator must state the "
        f"absence or refuse: {text[:200]!r}"
    )


def test_absent_beneficiary_is_refused_by_the_wrapper_not_signed():
    """A missing beneficiary must be refused, not signed with a bracket.

    The refusal moved: the notice is no longer wrapped in the meeting shell
    (2026-12-30), so the generator raises before the ban layer sees it. The rule
    under test is unchanged — no nameless record may be produced."""
    with pytest.raises(Exception, match="[Bb]eneficiary"):
        _wrapped(_without("beneficiary_name"))


def test_absent_trustee_is_refused_by_the_wrapper_not_signed():
    with pytest.raises(BannedAssertion, match="Trustee Name"):
        _wrapped(_without("trustee_name"))


# ── the amount is stated as recorded, never re-formatted ─────────────────────

def test_recorded_amount_is_printed_verbatim():
    """The trustee's text is the fact. '15000' must render as 15000 — the
    generator adds a '$' nobody typed."""
    text = _doc()
    assert re.search(r"(?<!\$)\$?15000", text) is not None  # the digits appear
    assert "$15000" not in text, "generator prefixed a dollar sign to a recorded amount"


def test_recorded_dollar_amount_is_not_doubled():
    """A trustee who typed '$15,000' must not see '$$15,000'."""
    text = _doc(distribution_amount="$15,000")
    assert "$$15,000" not in text
    assert "$15,000" in text


def test_recorded_words_amount_is_not_corrupted():
    """'one-half of the January dividend' is a recorded form; keep it."""
    text = _doc(distribution_amount="one-half of the January dividend")
    assert "one-half of the January dividend" in text


# ── a notice is prospective: it never reports the distribution as done ───────

def test_notice_never_confirms_a_completed_distribution():
    text = _doc()
    assert "hereby confirms the distribution" not in text


def test_notice_never_states_the_distribution_was_made():
    text = _doc()
    assert not re.search(r"\bdistribution (was|has been|is) made\b", text, re.I)


def test_notice_never_states_the_distribution_is_made():
    """"This distribution is made without prejudice" is present tense of a
    completed act."""
    text = _doc()
    assert "distribution is made" not in text


def test_notice_never_says_the_beneficiary_received_anything():
    text = _doc()
    assert not re.search(r"\breceived\b", text, re.I)


def test_notice_announces_rather_than_reports():
    """Positive contract: the record speaks of a distribution still to come.

    The future-tense marker must be attached to the distribution or its
    disbursement — not to a recital about notice being 'required to be
    provided', which is where a loose regex finds a false match."""
    text = _doc()
    m = re.search(
        r"\b(distribution|disburs\w*|payment)\b[^.\n]*\b(to be|will be|shall be|is to be|is scheduled)\b",
        text, re.I,
    )
    assert m, (
        "the notice does not announce a future distribution in the clause that "
        f"states the distribution itself: {text[:300]!r}"
    )
    # And the announcement must not be past tense in the same breath.
    assert not re.search(r"\bdistribution (was|has been) (made|paid|disbursed)\b", text, re.I)


# ── invented authorization: the notice does not establish the approval ──────

def test_notice_never_asserts_the_board_approved_the_distribution():
    """The approval is a fact of the distribution resolution, not the notice."""
    text = _doc()
    assert "Board of Trustees has approved a distribution" not in text


def test_notice_never_asserts_the_distribution_was_duly_authorized():
    text = _doc()
    assert "duly authorized" not in text


def test_notice_never_asserts_the_distribution_is_documented_in_the_records():
    text = _doc()
    assert not re.search(r"documented in the Trust's records", text, re.I)


def test_approval_is_cited_only_when_a_resolution_is_recorded():
    """If the record carries a reference to the approving resolution, citing
    it is honest; the reference must be reproduced, not replaced."""
    text = _doc(distribution_resolution_ref="Resolution 2, minutes of 2026-01-30")
    assert ("Resolution 2, minutes of 2026-01-30" in text) or (
        "Board of Trustees has approved a distribution" not in text
    )


# ── invented standard: 'in accordance with' is recited, never cited ─────────

def test_notice_never_recites_the_distribution_standards_as_satisfied():
    text = _doc()
    assert not re.search(r"in accordance with the Trust's distribution standards", text, re.I)


def test_notice_never_recites_fiduciary_duty_as_satisfied():
    text = _doc()
    assert not re.search(r"Trustee's fiduciary duty", text, re.I)


def test_notice_never_recites_the_indenture_principles_as_satisfied():
    text = _doc()
    assert not re.search(r"principles set forth in the Trust Indenture", text, re.I)


def test_standard_is_cited_only_when_a_provision_is_recorded():
    """An honest record cites the instrument provision by its article and does
    not assert that the distribution satisfies it."""
    text = _doc(article_ref_distribution="Article 4, Section 4.2")
    assert "Article 4, Section 4.2" in text
    assert "in accordance with the Trust's distribution standards" not in text


# ── invented trustee ─────────────────────────────────────────────────────────

def test_absent_trustee_never_becomes_the_first_serving_trustee():
    """The wrapper fills [Trustee Name] from the trust's own trustee list in
    the signature block; the notice body must not follow suit."""
    text = gen(_without("trustee_name"))
    assert "Authorized by: Alan Chen" not in text
    assert "Alan Chen, as authorized Trustee" not in text


def test_recorded_trustee_is_reproduced():
    text = _doc()
    assert "Alan Chen" in text


# ── invented date ────────────────────────────────────────────────────────────

def test_absent_date_never_becomes_the_meeting_date_or_today():
    text = gen(_without("distribution_date"))
    assert "shall be disbursed on or about January 30, 2026" not in text
    assert "shall be disbursed on or about 2026-01-30" not in text


def test_recorded_date_is_stated_as_a_date_to_come():
    """A recorded disbursement date is future-tense in a notice."""
    text = _doc()
    m = re.search(r"on or about ([^\n]+)", text)
    assert m, "the recorded distribution date is not rendered"
    # The date the trustee typed (or its formatted form) must be the one named.
    assert "2026-02-15" in text or "February 15, 2026" in text


def test_date_is_never_coerced_when_the_trustee_recorded_words():
    """distribution_date is text: 'on receipt of the tuition bill' is valid."""
    text = _doc(distribution_date="on receipt of the fall tuition bill")
    assert "on receipt of the fall tuition bill" in text


# ── invented undertakings and rulings ────────────────────────────────────────

def test_notice_never_undertakes_to_maintain_a_record():
    text = _doc()
    assert "record of this distribution shall be maintained" not in text


def test_notice_never_rules_on_future_entitlement():
    """'without prejudice ... does not create any ongoing obligation or
    entitlement' is a legal conclusion a notice does not make."""
    text = _doc()
    assert "without prejudice" not in text
    assert "ongoing obligation or entitlement" not in text


def test_notice_never_directs_a_trustee_as_a_placeholder():
    """The directive to give notice is addressed to a recorded trustee only."""
    text = gen(_without("trustee_name"))
    assert "is hereby directed to provide formal written notice" not in text


# ── the hardcoded vote and adoption ──────────────────────────────────────────

def test_raw_generator_does_not_hardcode_a_unanimous_vote():
    """The universal rule replaces this at the wrapper, but the generator must
    not emit it in the first place — correctness cannot depend on the second
    layer, and a direct call to the generator (used by the dispatch table and
    the chat prefill) bypasses it."""
    text = gen(dict(FULL))
    assert "Vote: Unanimous approval" not in text


def test_raw_generator_does_not_hardcode_an_effective_date():
    text = gen(dict(FULL))
    assert "Effective Date: Immediately upon adoption" not in text


def test_wrapped_document_states_no_vote_when_none_recorded():
    text = _wrapped(FULL)
    assert "Unanimous approval" not in text
    assert "Not recorded" in text


def test_recorded_vote_is_reproduced_not_replaced():
    """A trustee who recorded 'Approved 2-0' must see 'Approved 2-0'.

    The defect is sharper than a dropped value: the generator emits the
    hardcoded 'Vote: Unanimous approval' regardless of input, and the ban
    layer only replaces that line with the stated-absence line when NO vote
    was recorded. With a vote recorded it leaves the hardcoded line alone,
    so a recorded 2-0 vote is published as unanimous."""
    text = _wrapped(dict(FULL, vote="Approved 2-0"))
    assert "Approved 2-0" in text
    assert "Unanimous approval" not in text


def test_recorded_vote_is_not_overwritten_by_the_default_in_the_raw_output():
    """The generator ignores a recorded vote entirely — a trustee who typed
    'Approved 2-0' is told the vote was unanimous."""
    text = gen(dict(FULL, vote="Approved 2-0"))
    assert "Approved 2-0" in text
    assert "Unanimous approval" not in text


# ── the completeness gate: nothing enforces this template today ──────────────

def test_gate_is_registered_for_this_template():
    """minutes._SPEC_GATES has no entry for beneficiary_distribution_notice, so
    the gate enforces none of the spec's mandatory facts."""
    assert missing_spec_facts(TEMPLATE, {}) != [], (
        "missing_spec_facts('beneficiary_distribution_notice', {}) returned [] — "
        "the template is not registered in minutes._SPEC_GATES"
    )


def test_gate_demands_the_beneficiary():
    missing = missing_spec_facts(TEMPLATE, _without("beneficiary_name"))
    assert any("beneficiary" in m.lower() for m in missing), (
        f"a record with no beneficiary passed the gate: {missing}"
    )


def test_gate_demands_the_amount():
    missing = missing_spec_facts(TEMPLATE, _without("distribution_amount"))
    assert any("amount" in m.lower() for m in missing), (
        f"a record with no amount passed the gate: {missing}"
    )


def test_gate_demands_the_purpose():
    missing = missing_spec_facts(TEMPLATE, _without("distribution_purpose"))
    assert any("purpose" in m.lower() for m in missing), (
        f"a record with no purpose passed the gate: {missing}"
    )


def test_gate_demands_a_trustee_acting():
    """The shared attendee rule: at least one named trustee must be acting.
    This holds for every gated template; it must hold here too."""
    missing = missing_spec_facts(TEMPLATE, _without("trustees_present"))
    assert any("trustee acting" in m.lower() for m in missing), (
        f"a record with no trustee acting passed the gate: {missing}"
    )


def test_gate_does_not_demand_the_optional_date_or_trustee():
    """An absent date or trustee name is a stated absence, not a gap the gate
    may refuse. The gate must not manufacture a requirement the spec does not
    have.

    Guarded against vacuity: an unregistered gate returns [] for every input
    and would pass this trivially, so the test first proves the gate is live
    by demanding a fact the spec does require."""
    probe = missing_spec_facts(TEMPLATE, _without("beneficiary_name"))
    assert probe, "gate is not live for this template — an empty result proves nothing"
    missing = missing_spec_facts(TEMPLATE, _without("distribution_date", "trustee_name"))
    assert not [m for m in missing if "date" in m.lower() or "trustee name" in m.lower()], (
        f"the gate demanded an optional fact: {missing}"
    )


def test_gate_passes_a_complete_record():
    """Guarded against vacuity: an unregistered gate returns [] for every input,
    so first prove the gate refuses something before trusting an empty result
    for a complete one."""
    assert missing_spec_facts(TEMPLATE, {}), "gate is not live for this template"
    missing = missing_spec_facts(TEMPLATE, FULL)
    assert missing == [], f"a complete record was refused: {missing}"


# ── the vendored copy is what production enforces ────────────────────────────

def test_authored_and_vendored_specs_are_byte_identical():
    # Only checkable where both trees exist; skip in a repo-only checkout (CI).
    with open(spec_paths.require_authored("beneficiary_distribution_notice.json"), "rb") as a, open(VENDORED, "rb") as v:
        assert a.read() == v.read(), (
            "backend/specs/beneficiary_distribution_notice.json differs from the authored "
            f"spec; fix: cp {AUTHORED} {VENDORED}"
        )


def test_spec_bans_load_at_runtime():
    from routers.banned_assertions import spec_bans_for

    bans = spec_bans_for(TEMPLATE)
    assert bans, f"spec_bans_for({TEMPLATE!r}) is empty — the ban layer is a no-op"
    assert any("[Beneficiary Name]" in b for b in bans)
    assert any("was distributed" in b for b in bans)
