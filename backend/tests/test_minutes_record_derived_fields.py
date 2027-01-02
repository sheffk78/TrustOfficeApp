"""Facts the system already holds must not be asked of the member.

Found in live walkthrough 2 (2027-01-01): a change-of-situs draft rendered

    WHEREAS, the Trust is currently administered ... (situs) in ;
    WHAT THIS DRAFT STILL NEEDS: Current situs, Reasons for the change

while the trust record held jurisdiction=CA. The empty slot and the request for
a fact already on file are the same defect from the member's side: the product
looked like it wasn't paying attention.

The counter-risk is worse than the bug — silently filling a member-only fact
(reasons for the change, a new trustee's name) would put invented content into a
legal record. So these tests pin both directions.
"""
from routers.chat import _fields_known_from_record, _state_display


def test_state_code_renders_as_a_name():
    assert _state_display("CA") == "California"
    assert _state_display("NV") == "Nevada"
    assert _state_display("ca") == "California"
    assert _state_display("") == ""
    # An unknown value passes through rather than being blanked — a non-US
    # jurisdiction must not be dropped from the record.
    assert _state_display("Ontario") == "Ontario"


def test_current_situs_is_filled_from_the_trust_record():
    declared = {"current_situs", "new_situs", "effective_date", "reasons"}
    template_data = {"new_situs": "Nevada", "effective_date": "2027-04-01"}
    out = _fields_known_from_record(
        declared, template_data, {"jurisdiction": "CA"}, "Test Trust"
    )
    assert out["current_situs"] == "California"


def test_member_only_facts_are_never_invented():
    """reasons / new trustee names exist only in the member's head. Deriving
    them would be fabrication inside a legal document."""
    declared = {"current_situs", "new_situs", "effective_date", "reasons"}
    out = _fields_known_from_record(
        declared,
        {"new_situs": "Nevada", "effective_date": "2027-04-01"},
        {"jurisdiction": "CA"},
        "Test Trust",
    )
    assert "reasons" not in out
    assert "new_situs" not in out  # supplied by member, not re-derived
    assert "effective_date" not in out


def test_supplied_values_are_not_overwritten_by_record_values():
    """If the member or the card already set current_situs, the record must not
    win — the member's assertion about their own trust is authoritative."""
    declared = {"current_situs"}
    out = _fields_known_from_record(
        declared, {"current_situs": "Texas"}, {"jurisdiction": "CA"}, "Test Trust"
    )
    assert "current_situs" not in out


def test_undeclared_fields_are_ignored():
    declared = {"new_situs"}
    out = _fields_known_from_record(declared, {}, {"jurisdiction": "CA"}, "Test Trust")
    assert out == {}


def test_missing_jurisdiction_derives_nothing():
    declared = {"current_situs"}
    assert _fields_known_from_record(declared, {}, {}, "") == {}
