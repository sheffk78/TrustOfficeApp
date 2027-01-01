"""Fabrication guards for the two minutes generators rebuilt on 2027-01-01.

Both templates (appointment_successor_trustee, trustee_direction) shipped with live
generators and no spec at all. The audit found fabricated assertions and placeholder
fallbacks in each; these tests pin the corrected behavior so a later refactor cannot
quietly reintroduce them.

Each test is anchored to a specific spec clause in backend/specs/ (vendored from
Kit/life/brands/TrustOffice/specs/). Keep them in sync: a spec clause without a test is
a promise, not a gate.
"""
import pytest
from fastapi import HTTPException

from routers.minutes import (
    generate_trustee_appointment_content,
    generate_trustee_direction_content,
    generate_trustee_resignation_content,
)


# ── trustee_direction ────────────────────────────────────────────────────────

def test_direction_refuses_without_custodian():
    """banned_in_output: 'A custody direction rendered without a named custodian.'"""
    with pytest.raises(HTTPException) as exc:
        generate_trustee_direction_content({"meeting_date": "2027-01-01"})
    assert exc.value.status_code == 422
    assert "Custodian" in str(exc.value.detail)


def test_direction_refuses_whitespace_custodian():
    """A field of spaces names nobody — it must not render a direction."""
    with pytest.raises(HTTPException) as exc:
        generate_trustee_direction_content({"custodian_name": "   "})
    assert exc.value.status_code == 422


def test_direction_states_the_vote_absence_instead_of_claiming_one():
    """banned_in_output: unanimity that was not recorded.

    Every direction used to print 'Vote: Unanimous approval'. It now follows the
    platform convention (banned_assertions._ABSENT_VOTE): silence about a vote in a
    signed record reads as an omission, so the absence is stated in words.
    """
    out = generate_trustee_direction_content(
        {"meeting_date": "2027-01-01", "custodian_name": "Anchorage Digital"}
    )
    lowered = out.lower()
    assert "unanimous" not in lowered
    assert "not recorded" in lowered
    assert "Anchorage Digital" in out


def test_direction_reproduces_a_recorded_vote_verbatim():
    """A vote the trustees actually recorded is stated as recorded, never mapped."""
    out = generate_trustee_direction_content(
        {
            "meeting_date": "2027-01-01",
            "custodian_name": "Anchorage Digital",
            "vote": "Approved 2-1, D. Chen dissenting",
        }
    )
    assert "Vote: Approved 2-1, D. Chen dissenting" in out


def test_direction_never_invents_an_effective_date():
    """banned_in_output: an effective date that was not recorded."""
    out = generate_trustee_direction_content(
        {"meeting_date": "2027-01-01", "custodian_name": "Anchorage Digital"}
    )
    assert "immediately upon adoption" not in out.lower()


def test_direction_does_not_claim_the_evaluation_happened():
    """banned_in_output: 'The Trustees evaluated, compared, or considered alternatives.'

    The recital asserted a deliberative process no field documents. The trustees
    record their direction; they do not record an evaluation through this form.
    """
    out = generate_trustee_direction_content(
        {"meeting_date": "2027-01-01", "custodian_name": "Fidelity Digital"}
    )
    assert "have evaluated" not in out.lower()


def test_direction_renders_optional_fields_only_when_recorded():
    """Spec: optional custody terms render only when recorded; a blank states nothing."""
    base = {"meeting_date": "2027-01-01", "custodian_name": "Coinbase Custody"}
    bare = generate_trustee_direction_content(dict(base))
    assert "acct-991" not in bare

    full = generate_trustee_direction_content(
        dict(base, account_or_wallet_id="acct-991", storage_location="cold storage")
    )
    assert "acct-991" in full
    assert "cold storage" in full


def test_direction_never_records_credentials():
    """banned_in_output: keys, seed phrases, recovery phrases, passwords.

    The record states that no credentials are recorded; it must never emit one
    even if a user pastes it into a free-text field.
    """
    out = generate_trustee_direction_content(
        {
            "meeting_date": "2027-01-01",
            "custodian_name": "Self-custody",
            "storage_location": "hardware device",
        }
    )
    assert "no private keys, seed phrases, or wallet credentials are recorded" in out.lower()


# ── appointment_successor_trustee ────────────────────────────────────────────

def test_appointment_refuses_without_new_trustee():
    """banned_in_output: 'An appointment rendered without a named new trustee.'"""
    with pytest.raises(HTTPException) as exc:
        generate_trustee_appointment_content(
            {"departing_trustee_name": "Dana Reis"}, "successor"
        )
    assert exc.value.status_code == 422
    assert "New Trustee Name" in str(exc.value.detail)


def test_appointment_never_emits_placeholder_name():
    """The fallback was '[New Trustee Name]' — a slot appointed as Trustee."""
    with pytest.raises(HTTPException):
        generate_trustee_appointment_content(
            {"new_trustee_name": "   ", "departing_trustee_name": "Dana Reis"}, "successor"
        )


def test_appointment_never_asserts_a_vote_or_indenture_requirement():
    """banned_in_output: a vote count, decision method, or unanimity not recorded —
    including 'Requires unanimous consent per Indenture: YES'."""
    out = generate_trustee_appointment_content(
        {
            "new_trustee_name": "Priya Raman",
            "departing_trustee_name": "Dana Reis",
            "departing_reason": "resigned",
            "effective_date": "2027-02-01",
        },
        "successor",
    )
    lowered = out.lower()
    assert "unanimous approval" not in lowered
    assert "unanimous consent" not in lowered
    assert "requires unanimous" not in lowered


def test_appointment_records_a_death_as_a_death():
    """The vacancy event must be recorded, never defaulted to 'resigned'."""
    out = generate_trustee_appointment_content(
        {
            "new_trustee_name": "Priya Raman",
            "departing_trustee_name": "Dana Reis",
            "departing_reason": "died",
            "effective_date": "2027-02-01",
        },
        "successor",
    )
    assert "Dana Reis has died" in out
    assert "has resigned" not in out


def test_appointment_does_not_default_an_unrecorded_reason():
    """An unrecorded event states the vacancy without inventing its cause."""
    out = generate_trustee_appointment_content(
        {
            "new_trustee_name": "Priya Raman",
            "departing_trustee_name": "Dana Reis",
            "effective_date": "2027-02-01",
        },
        "successor",
    )
    assert "has resigned" not in out
    assert "is not recorded herein" in out


def test_appointment_never_asserts_willingness_before_acceptance():
    """banned_in_output: willingness/consent/acceptance stated before Exhibit A is signed."""
    out = generate_trustee_appointment_content(
        {
            "new_trustee_name": "Priya Raman",
            "departing_trustee_name": "Dana Reis",
            "departing_reason": "resigned",
            "effective_date": "2027-02-01",
        },
        "successor",
    )
    assert "expressed willingness" not in out.lower()
    assert "has accepted" not in out.lower()


def test_appointment_omits_signature_authority_when_unrecorded():
    """banned_in_output: signature authority no field recorded.

    signature_requirement defaulted to 'any_one', which rendered
    'Any one Trustee may sign individually for all transactions without limit.'
    """
    out = generate_trustee_appointment_content(
        {
            "new_trustee_name": "Priya Raman",
            "departing_trustee_name": "Dana Reis",
            "departing_reason": "resigned",
            "effective_date": "2027-02-01",
            "signature_requirement": "",
        },
        "successor",
    )
    assert "without limit" not in out.lower()
    assert "Signature Requirements:" not in out


def test_appointment_states_a_recorded_signature_requirement():
    """A recorded requirement is stated as recorded."""
    out = generate_trustee_appointment_content(
        {
            "new_trustee_name": "Priya Raman",
            "departing_trustee_name": "Dana Reis",
            "departing_reason": "removed",
            "effective_date": "2027-02-01",
            "signature_requirement": "any_two",
        },
        "successor",
    )
    assert "Any two Trustees must sign jointly" in out
    assert "without limit" not in out.lower()


def test_appointment_never_claims_notice_or_certification_already_done():
    """banned_in_output: notice given / Certification prepared, where neither is recorded."""
    out = generate_trustee_appointment_content(
        {
            "new_trustee_name": "Priya Raman",
            "departing_trustee_name": "Dana Reis",
            "departing_reason": "resigned",
            "effective_date": "2027-02-01",
        },
        "successor",
    )
    lowered = out.lower()
    # Undertakings are allowed ("shall take all actions necessary to notify");
    # completed acts are not.
    assert "has notified" not in lowered
    assert "have notified" not in lowered
    assert "certification of trust has been" not in lowered


# ── trustee_resignation ──────────────────────────────────────────────────────
# Added 2027-01-01. This template had the same defect class as the two above: an
# untouched form produced findings nobody recorded. The event itself defaulted to
# 'resignation', so a death, a removal and an incapacity all rendered as
# "Resignation of Trustee". Three status fields and their UI selects defaulted to
# 'none'/'unknown'/'outstanding', each of which the generator printed as a finding.
# The 422 gate could not catch any of it because the fields looked answered.

def _resign_base(**over):
    data = {
        "departing_trustee_name": "Dana Reis",
        "departure_type": "resignation",
        "effective_date": "2027-02-01",
    }
    data.update(over)
    return data


def test_resignation_refuses_without_the_event():
    """The event is the central fact. Without it this is not a departure record."""
    with pytest.raises(ValueError) as exc:
        generate_trustee_resignation_content(_resign_base(departure_type=""))
    assert "event" in str(exc.value).lower()


def test_resignation_refuses_an_unrecognised_event():
    with pytest.raises(ValueError):
        generate_trustee_resignation_content(_resign_base(departure_type="dismissal"))


@pytest.mark.parametrize(
    "event,title",
    [
        ("resignation", "Resignation of Trustee"),
        ("removal", "Removal of Trustee"),
        ("death", "Death of Trustee"),
        ("incapacity", "Incapacity of Trustee"),
    ],
)
def test_resignation_titles_the_event_that_actually_happened(event, title):
    """A death must never be titled a resignation (the pre-defaulted 'resignation')."""
    extra = {}
    if event == "removal":
        extra["removal_basis"] = "breach of trust"
    if event == "incapacity":
        extra["incapacity_nature"] = "temporary"
    out = generate_trustee_resignation_content(_resign_base(departure_type=event, **extra))
    assert title in out


def test_resignation_does_not_invent_a_successor_finding():
    """banned_in_output: 'No successor Trustee has been appointed or identified'
    where succession was simply never recorded. Silence is not a finding."""
    out = generate_trustee_resignation_content(_resign_base())
    assert "No successor Trustee has been appointed or identified" not in out
    assert "has not been recorded" in out


def test_resignation_still_states_an_explicit_no_successor():
    """When a member actually records 'none', that IS a finding and must be stated."""
    out = generate_trustee_resignation_content(_resign_base(successor_status="none"))
    assert "No successor Trustee has been appointed or identified" in out


def test_resignation_does_not_invent_a_custody_finding():
    """banned_in_output: 'has not been determined' about custody nobody assessed."""
    out = generate_trustee_resignation_content(_resign_base())
    assert "has not been determined" not in out
    assert "has not been recorded" in out


def test_resignation_states_an_explicit_undetermined_custody():
    """An explicit 'unknown' is the member's answer and gets its own sentence."""
    out = generate_trustee_resignation_content(_resign_base(custody_status="unknown"))
    assert "has not yet been determined" in out


def test_resignation_does_not_invent_an_accounting_finding():
    """banned_in_output: 'The accounting ... is recorded as outstanding', where
    nothing was recorded. Fired on every untouched form via the 'outstanding' default."""
    out = generate_trustee_resignation_content(_resign_base())
    assert "is recorded as outstanding" not in out


def test_resignation_states_an_explicit_outstanding_accounting():
    out = generate_trustee_resignation_content(_resign_base(accounting_status="outstanding"))
    assert "is recorded as outstanding" in out


def test_resignation_never_treats_empty_successor_as_none():
    """The legacy path coerced a missing status to 'none'. A payload carrying only
    the old boolean must still not produce the 'no successor' finding."""
    out = generate_trustee_resignation_content(
        _resign_base(successor_appointed=False)
    )
    assert "No successor Trustee has been appointed or identified" not in out
