"""Regression: no unrendered Python template literal may reach a trustee's document.

Incident (found 2026-12-28, live in production commit afc1e791):
`generate_trustee_resignation_content` built its "no successor named" branch with a
plain ``\"\"\"`` string instead of an f-string, so the conditional expression rendered
verbatim into the final record:

    • A successor Trustee {'will be appointed pursuant to the Trust Indenture' if
      departure_type != 'removal' else 'may be appointed if deemed necessary'}.

Every member who generated a departure record without naming a successor was handed a
document containing raw Python source.

Two distinct classes of defect are guarded here:

  A. LEAKED FORMATTING EXPRESSION — a f-string/format expression that was never
     evaluated. Always a bug, in every generator, no exceptions.

  B. UNFILLED BRACKET PLACEHOLDER — e.g. ``[Date]``. These are intentional "fill in by
     hand" fallbacks in most generators. For the trustee-departure record they are
     forbidden outright, because that record must never be written with gaps; its
     completeness gate and generator both refuse instead.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import routers.minutes as minutes_mod  # noqa: E402

# Class A: a formatting expression that survived into prose.
EXPRESSION_LEAKS = [
    (re.compile(r"\{[^{}\n]*'(?:will|may|shall|is|has|are|was)[^{}\n]*'[^{}\n]*\}", re.I), "embedded conditional expression"),
    (re.compile(r"\{[^{}\n]*\bif\b[^{}\n]*\belse\b[^{}\n]*\}"), "embedded if/else expression"),
    (re.compile(r"(?<!\{)\{[A-Za-z_][A-Za-z0-9_]*(?:[!:][^{}\n]*)?\}(?!\})"), "unfilled format field"),
    (re.compile(r"(?<!\{)\{\d+(?:[!:][^{}\n]*)?\}(?!\})"), "unfilled positional field"),
]

# Class B: hand-fill placeholders that must never appear in a departure record.
PLACEHOLDERS = re.compile(r"\[(?:Trustee Name|Effective Date|Trust Name|Location|Date|Name)\]")

TRUST = {
    "name": "The Wong Family Trust",
    "trustees": "Alice Wong, Bob Smith",
    "start_date": "2020-01-15",
}


def _leaks(text):
    hits = []
    for pattern, label in EXPRESSION_LEAKS:
        for match in pattern.finditer(text):
            hits.append((label, match.group(0)))
    return hits


# The incident case plus every event branch that shares the template id.
VARIANTS = [
    {
        "departing_trustee_name": "Alice Wong",
        "departure_type": "resignation",
        "effective_date": "2026-03-01",
        "departure_reason": "relocating",
        "remaining_trustees": ["Bob Smith"],
        "successor_appointed": False,
    },
    {
        "departing_trustee_name": "Alice Wong",
        "departure_type": "removal",
        "effective_date": "2026-03-01",
        "removal_basis": "failure to account",
        "remaining_trustees": [],
        "successor_appointed": False,
    },
    {
        "departing_trustee_name": "Alice Wong",
        "departure_type": "death",
        "effective_date": "2026-03-01",
        "remaining_trustees": ["Bob Smith"],
        "successor_appointed": True,
        "successor_name": "Carol Danvers",
    },
    {
        "departing_trustee_name": "Alice Wong",
        "departure_type": "incapacity",
        "effective_date": "2026-03-01",
        "incapacity_nature": "temporary",
        "remaining_trustees": [],
        "successor_status": "identified",
        "successor_name": "Carol Danvers",
    },
]


@pytest.mark.parametrize("index", range(len(VARIANTS)))
def test_departure_generator_has_no_expression_leak(index):
    content = minutes_mod.generate_trustee_resignation_content(dict(VARIANTS[index]))
    assert not _leaks(content), f"leaked formatting expression: {_leaks(content)}"
    assert "departure_type !=" not in content
    assert "'will be appointed pursuant to the Trust Indenture' if" not in content


@pytest.mark.parametrize("index", range(len(VARIANTS)))
def test_departure_document_has_no_expression_leak(index):
    data = dict(VARIANTS[index])
    data.update({
        "meeting_date": "2026-02-15",
        "meeting_type": "unanimous_written_consent",
        "minute_number": "2026-001",
    })
    doc = minutes_mod.generate_template_document(TRUST, "trustee_resignation", data)
    assert not _leaks(doc), f"leaked formatting expression in final document: {_leaks(doc)}"


@pytest.mark.parametrize("index", range(len(VARIANTS)))
def test_departure_record_has_no_bracket_placeholder(index):
    """Stricter than the rest of the app: this record must never carry gaps."""
    content = minutes_mod.generate_trustee_resignation_content(dict(VARIANTS[index]))
    found = PLACEHOLDERS.findall(content)
    assert not found, f"unfilled placeholder in departure record: {found}"


def test_no_generator_emits_an_expression_leak():
    """Whole-app sweep for class A. Placeholders are out of scope here."""
    generators = [
        (name, obj)
        for name, obj in vars(minutes_mod).items()
        if name.startswith("generate_") and name.endswith("_content") and callable(obj)
    ]
    assert generators, "expected to discover content generators"

    failures = []
    for name, fn in generators:
        try:
            out = fn({})
        except Exception:
            # Generators that require richer payloads are covered by their own
            # suites; empty-dict is just the cheapest way to hit default branches.
            continue
        if not isinstance(out, str):
            continue
        leaks = _leaks(out)
        if leaks:
            failures.append((name, leaks[:3]))
    assert not failures, f"generators emitting leaked formatting expressions: {failures}"


# ── behaviour: the record must state what was recorded, not invent ──────────

def _render(**overrides):
    data = {
        "departing_trustee_name": "Alice Wong",
        "departure_type": "resignation",
        "effective_date": "2026-03-01",
        "remaining_trustees": ["Bob Smith"],
    }
    data.update(overrides)
    return minutes_mod.generate_trustee_resignation_content(data)


def test_successor_branch_states_the_right_thing():
    """Corrected 2027-01-01: this test previously asserted the FABRICATION.

    It required "No successor Trustee has been appointed or identified" on any
    departure where the successor fields were blank — but blank means nobody
    recorded a successor status, not that the trustees found there to be none.
    The form pre-selected successor_status='none', so every untouched departure
    printed that sentence as a finding. A record may not report a fact nobody
    established; where succession was simply not recorded it must say so.

    An explicitly recorded 'none' is a real finding and is still stated.
    """
    resignation = _render(departure_type="resignation")
    assert "No successor Trustee has been appointed or identified" not in resignation
    assert "has not been recorded" in resignation

    removal = _render(departure_type="removal", removal_basis="failure to account")
    assert "No successor Trustee has been appointed or identified" not in removal
    assert "has not been recorded" in removal

    # A member who actually records "no successor" gets that stated plainly.
    recorded_none = _render(successor_status="none")
    assert "No successor Trustee has been appointed or identified" in recorded_none


def test_no_hardcoded_vote_or_blanket_release():
    content = _render()
    assert "Unanimous approval" not in content, "vote must never be invented"
    assert "unanimous" not in content.lower(), (
        "unanimity must never be the default rendering of written consent — "
        "written_consent means consent in writing, not that every trustee agreed"
    )
    assert "released from all ongoing duties" not in content, "blanket release must not be asserted"
    assert "remains responsible for delivering" in content


def test_acceptance_is_never_inferred_from_a_continuing_trustee():
    """A continuing trustee proves the trust still has one. It does not prove they
    accepted the resignation. Acceptance needs a recorded decision. (2026-12-28)"""
    content = _render(departure_type="resignation")  # Bob Smith continues, no decision recorded
    assert "is accepted" not in content, (
        "acceptance was asserted with no acceptance recorded — the exact defect the "
        "council flagged; a record may document an unfinished transition but must "
        "never manufacture a finished one"
    )
    assert "Whether that resignation was accepted is not recorded" in content

    decided = _render(departure_type="resignation", decision_method="written_consent")
    assert "is accepted" in decided, "a recorded decision does let the record state acceptance"


def test_sole_trustee_resignation_does_not_claim_acceptance():
    content = _render(departure_type="resignation", remaining_trustees=[])
    assert "is accepted" not in content
    assert "leaving no Trustee in office" in content


def test_dead_trustee_is_not_assigned_duties():
    content = _render(departure_type="death")
    assert "remains responsible for delivering" not in content
    assert "by whoever has custody of them" in content


def test_temporary_incapacity_suspends_rather_than_ends():
    content = _render(departure_type="incapacity", incapacity_nature="temporary")
    assert "is suspended from 2026-03-01" in content
    assert "not treated as vacant" in content
    assert "authority to act as Trustee ends" not in content


def test_sole_trustee_departure_is_recorded_as_a_vacancy():
    content = _render(remaining_trustees=[])
    assert "no Trustee in office" in content
    assert "No Trustee remains in office" in content
    assert "A successor Trustee must be appointed" in content


def test_removal_requires_a_basis():
    with pytest.raises(ValueError, match="basis for removal"):
        _render(departure_type="removal")


def test_missing_effective_date_blocks():
    with pytest.raises(ValueError, match="effective date"):
        _render(effective_date="")


def test_appointed_successor_without_a_name_blocks():
    with pytest.raises(ValueError, match="successor name"):
        _render(successor_status="appointed", successor_name="")
