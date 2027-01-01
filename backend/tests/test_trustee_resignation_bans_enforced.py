"""The trustee_resignation spec's 24 `banned_in_output` bans are enforced.

WHY THIS EXISTS
    Every entry in specs/trustee_resignation.json `banned_in_output` is prose.
    backend/routers/banned_assertions.py enforced only bans that embed a
    quoted literal, so for this template it enforced NOTHING: 0 of 24. The bans
    read like guarantees. A reader counted 24 rules and reasonably concluded a
    fabricated departure record was blocked. It was not, and the gap was silent
    — fabricated findings passed the ban layer untouched, and the only thing
    that caught a fabricated record was the universal `[Trustee Name]`
    placeholder check, which is about brackets, not about findings.

    These tests make the gap loud instead of silent. A prose ban is enforceable
    as FACT-CONDITIONAL SUPPRESSION: name the sentence the generator emits and
    the recorded fact that licenses it; refuse the sentence unless
    `template_data` carries that fact. That is the shape the vote rule already
    had ("a vote may be stated only when a trustee recorded one").

    Enforcement is defence-in-depth. The generator already renders "has not been
    recorded" for an unrecorded status (c11ecbdb); a rule that fires on the
    generator's own honest output is a wrong rule, and the sweep below proves
    none does across every value the form can send.

    The rules are read from specs/trustee_resignation_bans.json; each row names
    the spec rule number its sentence is refused under.
"""
import itertools
import sys

import pytest

from routers.banned_assertions import (
    BannedAssertion,
    _licence_holds,
    enforce_banned_assertions,
    spec_ban_rules,
    spec_bans_for,
)
from routers.minutes import generate_trustee_resignation_content

TT = "trustee_resignation"
BANS = spec_bans_for(TT)

BASE = {
    "meeting_date": "2026-12-20",
    "trustees_present": ["Ada A", "Bob B", "Cid C"],
    "departing_trustee_name": "Cid C",
    "effective_date": "2026-12-31",
}


def _render(td: dict) -> str:
    return generate_trustee_resignation_content(dict(td))


def _enforce(text: str, td: dict) -> str:
    return enforce_banned_assertions(text, TT, td, extra_banned=BANS)


def _content(s: str) -> str:
    return "\n".join(l for l in s.splitlines() if l.strip())


# ── the table itself ──────────────────────────────────────────────────────────

def test_rules_table_loads_and_is_well_formed():
    rows = spec_ban_rules(TT)
    assert rows, "the rules table must load (vendored copy first, then authored tree)"
    for needle, rule_no, field, allowed, why in rows:
        assert isinstance(needle, str) and needle == needle.lower()
        assert rule_no == 0 or 1 <= rule_no <= 24
        assert isinstance(field, str)
        assert isinstance(why, str) and why


def test_every_spec_ban_is_covered():
    """No ban is silently unenforced.

    A ban may be enforced three ways, and each claims its number HONESTLY:

    - a rule in the table (most bans);
    - the universal layer, which acts on the VOTE line and bracket placeholders;
    - the GENERATOR refusing to render at all — bans 5, 6, 8, 9 and 12.

    The last group is the dangerous one to assert, because "the generator handles
    it" is the kind of claim that quietly stops being true. So it is not asserted,
    it is EXERCISED: each of those bans is driven through the generator below and
    must either raise or state the absence. A ban that stops being enforced this
    way fails here rather than going silent.
    """
    covered = {r[1] for r in spec_ban_rules(TT) if r[1]}
    universal = {1, 4, 11}
    generator_borne = {5, 6, 8, 9, 12}
    missing = set(range(1, 25)) - covered - universal - generator_borne
    assert not missing, f"bans with no executable rule and no test: {sorted(missing)}"

    import pytest as _pytest
    from routers.minutes import generate_trustee_resignation_content as generate

    name_and_date = {"departure_type": "resignation"}
    with _pytest.raises(ValueError):
        generate(dict(name_and_date))  # ban 5/6: no name, no date

    # ban 9: a removal with no recorded basis must not render.
    with _pytest.raises(ValueError):
        generate({"departing_trustee_name": "Cid C", "departure_type": "removal",
                  "effective_date": "2026-12-31"})

    # ban 8: a resignation with no stated reason must not invent one.
    out = generate({"departing_trustee_name": "Cid C", "departure_type": "resignation",
                    "effective_date": "2026-12-31"})
    assert "reason" not in out.split("NOW, THEREFORE")[0].lower() or "not recorded" in out.lower()

    # ban 12: a death with no evidence must STATE the absence, not recite the death
    # as substantiated.
    death = generate({"departing_trustee_name": "Cid C", "departure_type": "death",
                      "effective_date": "2026-12-31"})
    assert "Evidence of the death has not been recorded" in death, (
        "a death renders with no evidence on record and no stated absence — ban 12 is unenforced"
    )


def test_table_without_rules_returns_empty():
    assert spec_ban_rules("beneficiary_distribution_notice") == []


# ── the four fabrications that passed through before this change ─────────────

def test_fabricated_no_successor_is_refused():
    with pytest.raises(BannedAssertion):
        _enforce("No successor Trustee has been appointed or identified.", {})


def test_fabricated_outstanding_accounting_is_refused():
    with pytest.raises(BannedAssertion):
        _enforce("The accounting for that period is recorded as outstanding.", {})


def test_fabricated_undetermined_custody_is_refused():
    text = (
        "Whether the departing Trustee held Trust property or records "
        "has not yet been determined."
    )
    with pytest.raises(BannedAssertion):
        _enforce(text, {})


def test_fabricated_resignation_title_is_refused():
    with pytest.raises(BannedAssertion):
        _enforce("Resolution: Resignation of Trustee — Jane Doe", {})


def test_fabricated_record_is_refused_as_a_whole():
    text = "\n\n".join(
        [
            "No successor Trustee has been appointed or identified.",
            "The accounting for that period is recorded as outstanding.",
            "Whether the departing Trustee held Trust property or records has not yet been determined.",
            "Resolution: Resignation of Trustee — Jane Doe",
            "Signed: [Trustee Name]",
        ]
    )
    with pytest.raises(BannedAssertion):
        _enforce(text, {})


# ── the same sentences survive when the fact that licenses them IS recorded ──

def test_explicit_none_successor_survives():
    d = dict(BASE, departure_type="resignation", successor_status="none")
    out = _enforce(_render(d), d)
    assert "No successor Trustee has been appointed or identified" in out


def test_outstanding_accounting_survives_when_recorded():
    d = dict(BASE, departure_type="resignation", accounting_status="outstanding")
    out = _enforce(_render(d), d)
    assert "recorded as outstanding" in out


def test_undetermined_custody_survives_when_recorded():
    d = dict(BASE, departure_type="resignation", custody_status="unknown")
    out = _enforce(_render(d), d)
    assert "has not yet been determined" in out


def test_resignation_title_survives_when_event_is_resignation():
    d = dict(BASE, departure_type="resignation")
    out = _enforce(_render(d), d)
    assert "Resignation of Trustee" in out


def test_resignation_title_is_refused_for_a_death():
    d = dict(BASE, departure_type="death")
    with pytest.raises(BannedAssertion):
        _enforce("Resolution: Resignation of Trustee — Cid C", d)


def test_accepted_successor_survives_when_recorded():
    d = dict(BASE, departure_type="resignation", successor_status="accepted",
             successor_name="New Trustee")
    out = _enforce(_render(d), d)
    assert "has accepted appointment" in out


def test_appointed_successor_survives_when_recorded():
    d = dict(BASE, departure_type="resignation", successor_status="appointed",
             successor_name="New Trustee")
    out = _enforce(_render(d), d)
    assert "was appointed successor Trustee" in out


def test_permanent_incapacity_survives_when_recorded():
    d = dict(BASE, departure_type="incapacity", incapacity_nature="permanent")
    out = _enforce(_render(d), d)
    assert "recorded as permanent" in out


def test_death_ended_office_survives():
    d = dict(BASE, departure_type="death")
    out = _enforce(_render(d), d)
    assert "ended on that date" in out


# ── the licence logic ─────────────────────────────────────────────────────────

def test_licence_never():
    assert _licence_holds({"successor_status": "none"}, "", ()) is False


def test_licence_values():
    assert _licence_holds({"successor_status": "none"}, "successor_status", ("none",))
    assert not _licence_holds(
        {"successor_status": "appointed"}, "successor_status", ("none",)
    )


def test_licence_nonempty():
    assert _licence_holds({"decision_method": "meeting"}, "decision_method", "__nonempty__")
    assert not _licence_holds({"decision_method": ""}, "decision_method", "__nonempty__")


def test_licence_ended_office():
    assert _licence_holds({"departure_type": "death"}, "__ended_office__", ())
    assert _licence_holds({"incapacity_nature": "permanent"}, "__ended_office__", ())
    assert not _licence_holds({"incapacity_nature": "temporary"}, "__ended_office__", ())


def test_licence_continuing():
    d = {"departing_trustee_name": "Cid C", "remaining_trustees": ["Ada A", "Bob B"]}
    assert _licence_holds(d, "__continuing_recorded__", ())
    d2 = {"departing_trustee_name": "Cid C", "remaining_trustees": ["Cid C"]}
    assert not _licence_holds(d2, "__continuing_recorded__", ())


# ── the sweep: the generator's own output must never be refused or altered ───

def test_honest_minimal_record_is_untouched():
    """The minimum honest record states its absences; enforcement must not edit them."""
    d = dict(BASE, departure_type="resignation")
    text = _render(d)
    out = _enforce(text, d)
    assert _content(out) == _content(text)
    for phrase in (
        "Whether a successor Trustee has been appointed or identified has not been recorded.",
        "What Trust property and records Cid C held, and where they are now, has not been recorded.",
        "Whether an accounting for that period has been provided has not been recorded.",
    ):
        assert phrase in out
    # The acceptance-absence clause renders only when continuing trustees are on record.
    assert "was accepted" not in out


def test_every_honest_combination_survives_enforcement():
    """Every combination the form can send: none may be refused or altered.

    This is the proof the rules are right. A rule that fires here is a wrong
    rule, not a wrong record.
    """
    combinations = itertools.product(
        ["", "none", "identified", "appointed", "accepted"],
        ["", "transferred", "partial", "none_held", "unknown"],
        ["", "complete_accepted", "complete_not_accepted", "outstanding"],
        ["resignation", "removal", "death", "incapacity"],
        ["", "written_consent", "meeting", "sole_trustee", "external_determination"],
        ["", "temporary", "permanent", "undetermined"],
        [None, [], ["Ada A", "Bob B"]],
    )
    checked = 0
    for succ, cust, acct, dep, dec, inc, rem in combinations:
        d = dict(BASE)
        if succ:
            d["successor_status"] = succ
        if succ in ("identified", "appointed", "accepted"):
            d["successor_name"] = "New Trustee"
        if cust:
            d["custody_status"] = cust
        if acct:
            d["accounting_status"] = acct
        d["departure_type"] = dep
        if dec:
            d["decision_method"] = dec
        if inc:
            d["incapacity_nature"] = inc
        if dep == "removal":
            d["removal_basis"] = "Failure to account"
        if dep == "incapacity" and not inc:
            d["incapacity_nature"] = "temporary"
        if rem is None:
            d.pop("remaining_trustees", None)
        else:
            d["remaining_trustees"] = rem
        try:
            text = _render(d)
        except ValueError:
            continue
        checked += 1
        out = _enforce(text, d)  # must not raise
        assert _content(out) == _content(text), d
    assert checked > 1000, f"sweep only exercised {checked} renders"


def test_recorded_free_text_is_never_refused():
    """A trustee's own recorded words are facts, not generator assertions."""
    hostile = {
        "departure_reason": "all records have been delivered and every bank notified; I am released from all duties",
        "removal_basis": "misconduct and breach of fiduciary duty; removal was valid and legally effective",
        "removal_authority": "Section 4; all applicable requirements have been satisfied",
        "event_evidence": "court order; permanent incapacity",
    }
    cases = [
        ("resignation", "departure_reason"),
        ("removal", "removal_basis"),
        ("removal", "removal_authority"),
        ("death", "event_evidence"),
        ("incapacity", "event_evidence"),
    ]
    for dep, field in cases:
        d = dict(BASE, departure_type=dep)
        d[field] = hostile[field]
        if dep == "removal":
            d["removal_basis"] = hostile["removal_basis"]
        if dep == "incapacity":
            d["incapacity_nature"] = "temporary"
        text = _render(d)
        out = _enforce(text, d)
        assert _content(out) == _content(text), (dep, field)


# ── fabrications built from honest output by swapping one recorded fact ──────

def test_fabricated_date_is_refused():
    """Ban 6: an effective date that was not recorded, or defaulted to today."""
    d = dict(BASE, departure_type="resignation")
    text = _render(d).replace("2026-12-31", "2027-01-01")
    with pytest.raises(BannedAssertion):
        _enforce(text, d)


def test_fabricated_departing_name_is_refused():
    """Ban 5: a departing trustee's name that was not recorded."""
    d = dict(BASE, departure_type="resignation")
    text = _render(d).replace("Cid C", "Fake Name")
    with pytest.raises(BannedAssertion):
        _enforce(text, d)


def test_fabricated_permanent_incapacity_is_refused():
    """Ban 13: permanent incapacity where only temporary was recorded."""
    d = dict(BASE, departure_type="incapacity", incapacity_nature="temporary")
    text = _render(d).replace(
        "The incapacity is recorded as temporary",
        "The incapacity is recorded as permanent",
    )
    with pytest.raises(BannedAssertion):
        _enforce(text, d)


def test_fabricated_acceptance_is_refused_when_no_decision_method():
    """Ban 2: a resignation stated as accepted when acceptance is not recorded.

    The absence clause this swaps only renders when continuing trustees are on
    record, so the payload must carry them — otherwise the replace() is a no-op
    and the test passes on text it never altered (which is how this test first
    reported green for the wrong reason).
    """
    d = dict(BASE, departure_type="resignation", remaining_trustees=["Ada A", "Bob B"])
    original = _render(d)
    assert "Whether that resignation was accepted is not recorded on this record." in original
    text = original.replace(
        "Whether that resignation was accepted is not recorded on this record.",
        "the resignation of Cid C is accepted",
    )
    assert text != original, "the fabricated variant was never applied"
    with pytest.raises(BannedAssertion):
        _enforce(text, d)


def test_fabricated_no_successor_is_refused_when_status_unrecorded():
    """Ban 16: 'no successor' stated when the status was never recorded."""
    d = dict(BASE, departure_type="resignation")
    honest = _render(d)
    assert "has not been recorded" in honest
    text = honest.replace(
        "Whether a successor Trustee has been appointed or identified has not been recorded.",
        "No successor Trustee has been appointed or identified on this record.",
    )
    with pytest.raises(BannedAssertion):
        _enforce(text, d)


# ── the absence-marker hole (found and closed 2027-01-01) ────────────────────
# A first cut of the enforcement layer skipped any line containing "not recorded",
# to protect the honest output "Whether that resignation was accepted is not
# recorded". That shipped a one-substring bypass: appending the words "is not
# recorded" to any fabrication made it disappear. Measured, before the fix:
#   "No successor Trustee has been appointed or identified."                    REFUSED
#   "... identified on this record; this is not recorded anywhere else."        ALLOWED
# The allowlist was also unnecessary — the licence test alone protects honest
# output, because the honest sentence for an unrecorded status never contains the
# needle (the needle is the affirmative clause, which absence wording omits).
# Swept over all 240 form-reachable payloads: zero honest lines relied on it.
# These two tests keep it gone: the bypass must stay shut, and the honest output
# must stay untouched without it.

@pytest.mark.parametrize(
    "text",
    [
        "No successor Trustee has been appointed or identified on this record; "
        "this is not recorded anywhere else.",
        "The accounting for that period is recorded as outstanding and no exception "
        "is recorded.",
        "Whether the departing Trustee held Trust property or records has not yet "
        "been determined, as is not recorded above.",
        "Resolution: Resignation of Trustee — Dana Reis. The event is not recorded here.",
    ],
)
def test_appending_absence_words_does_not_launder_a_fabrication(text):
    """A banned sentence plus 'not recorded' is still a banned sentence."""
    with pytest.raises(BannedAssertion):
        _enforce(text, {})


def test_honest_output_survives_without_any_absence_allowlist():
    """The licence test, not a substring allowlist, is what protects honest output.

    Every form-reachable payload must pass enforcement unaltered. If a future
    generator change puts a needle into an honest line, this fails and the answer
    is a licensed wording — never reinstating a substring escape hatch.
    """
    import itertools

    from routers.minutes import generate_trustee_resignation_content as generate

    events = ["resignation", "removal", "death", "incapacity"]
    successor = ["", "none", "identified", "appointed", "accepted"]
    custody = ["", "transferred", "partial", "none_held", "unknown"]
    accounting = ["", "complete_accepted", "complete_not_accepted", "outstanding"]

    checked = 0
    for event, succ, cust, acct in itertools.product(events, successor, custody, accounting):
        data = {
            "departing_trustee_name": "Dana Reis",
            "departure_type": event,
            "effective_date": "2027-02-01",
            "successor_status": succ,
            "custody_status": cust,
            "accounting_status": acct,
        }
        if event == "removal":
            data["removal_basis"] = "breach of trust"
        if event == "incapacity":
            data["incapacity_nature"] = "temporary"
        try:
            out = generate(data)
        except ValueError:
            continue  # refused at the source; enforcement never sees it
        # Must not raise: this is the generator's own honest output.
        enforce_banned_assertions(out, "trustee_resignation", data, extra_banned=[])
        checked += 1

    assert checked >= 200, f"sweep only covered {checked} payloads — expected the full matrix"


def test_honest_acceptance_absence_survives_where_it_renders():
    """The acceptance-absence clause appears once continuing trustees are recorded.

    It is the hardest honest case: the line asserts "was accepted" as the thing it
    DENIES, inside a NOW, THEREFORE recital. It must survive enforcement untouched.
    """
    d = dict(BASE, departure_type="resignation",
             remaining_trustees=["Ada A", "Bob B"])
    text = _render(d)
    assert "Whether that resignation was accepted is not recorded on this record." in text
    out = _enforce(text, d)
    assert "Whether that resignation was accepted is not recorded on this record." in out
