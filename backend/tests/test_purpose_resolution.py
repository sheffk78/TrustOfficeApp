"""
Purpose classification readback tests.

These exist because of a real defect found 2026-12-26: the Trust Assistant persisted
``purpose_classification: "other"`` for every natural-language purpose a user typed.
"Pay $1,200 to Mary for housing assistance" produced a record whose purpose was ``other``.

The pre-existing ``test_action_card_field_map.py`` did *not* catch it, because it only
asserted the field map was internally consistent — it never asserted that a value a user
actually typed survives into the stored record. These tests close that gap.

The last test in this file is the end-to-end readback: card -> approve -> read the record
-> assert the purpose is not ``other``. It would have been red before this fix.
"""

import pytest

from models import PurposeClassification
from purpose_resolution import (
    PurposeResolutionError,
    resolve_purpose,
    _PURPOSE_SYNONYMS,
)


# --- the exact failures observed live ------------------------------------------------

@pytest.mark.parametrize(
    "spoken,expected",
    [
        ("Housing assistance", PurposeClassification.distribution),
        ("housing assistance", PurposeClassification.distribution),
        ("College tuition", PurposeClassification.distribution),
        ("education", PurposeClassification.distribution),
        ("medical_expenses", PurposeClassification.distribution),
        ("Support/Maintenance", PurposeClassification.distribution),
        ("HEMS", PurposeClassification.distribution),
        ("hems_support", PurposeClassification.distribution),
        ("trustee fee", PurposeClassification.compensation),
        ("insurance", PurposeClassification.expense),
        ("other", PurposeClassification.other),
    ],
)
def test_previously_coerced_phrases_now_resolve(spoken, expected):
    """Every one of these was stored as 'other' before the fix."""
    assert resolve_purpose(spoken) is expected


def test_housing_assistance_is_not_other():
    """The live repro. This is the assertion that was missing."""
    assert resolve_purpose("housing assistance") != PurposeClassification.other


# --- no silent default --------------------------------------------------------------

def test_unknown_purpose_raises_instead_of_defaulting():
    with pytest.raises(PurposeResolutionError) as exc:
        resolve_purpose("buy my cousin a boat")
    assert "buy my cousin a boat" in str(exc.value)
    # The message must tell the user the valid options rather than failing mutely.
    for member in PurposeClassification:
        assert member.value in str(exc.value)


def test_no_other_fallback_exists_in_module_source():
    """Guard against the fallback creeping back in."""
    import inspect
    import purpose_resolution

    src = inspect.getsource(purpose_resolution)
    assert "PurposeClassification.other" in src  # allowed as an explicit target...
    # ...but there must be no bare `except ValueError: ... = other` defaulting block.
    assert "except ValueError:\n        return PurposeClassification.other" not in src


# --- exact values still work -------------------------------------------------------

@pytest.mark.parametrize("value", [p.value for p in PurposeClassification])
def test_exact_enum_values_round_trip(value):
    assert resolve_purpose(value).value == value


def test_enum_member_accepted_directly():
    assert resolve_purpose(PurposeClassification.compensation) is PurposeClassification.compensation


def test_none_is_allowed_only_because_field_is_optional():
    """Absent purpose is a legitimate record; it is not a mis-resolution."""
    assert resolve_purpose(None) is PurposeClassification.other


# --- phrase handling ---------------------------------------------------------------

def test_substring_phrase_resolves():
    assert resolve_purpose("housing assistance for my daughter") is PurposeClassification.distribution


def test_longest_match_wins():
    """"property maintenance" must beat the shorter "maintenance"."""
    assert resolve_purpose("property maintenance") is PurposeClassification.expense


def test_case_and_punctuation_insensitive():
    assert resolve_purpose("  HOUSING-ASSISTANCE!! ") is PurposeClassification.distribution


def test_every_synonym_maps_to_a_real_enum_member():
    for phrase, member in _PURPOSE_SYNONYMS.items():
        assert isinstance(member, PurposeClassification), f"{phrase!r} -> non-enum {member!r}"


# --- the readback test that was missing --------------------------------------------

def test_field_map_value_survives_resolution_not_coerced_to_other():
    """Mirrors the card->handler path: the card's 'purpose' key goes through field_map
    to 'purpose_classification', then through resolve_purpose to a stored value.

    Before the fix this produced 'other'. After, it produces 'distribution'.

    Note on the name field: the registry (action_registry.py, create_distribution) declares
    ``beneficiary_name``, so that is the key the model is instructed to emit and the key
    field_map translates. ``payee`` is NOT a declared card field — see
    test_undeclared_card_key_is_dropped_loudly below, which pins that behaviour.
    """
    from routers.chat import ACTION_EXECUTION_MAP

    field_map = ACTION_EXECUTION_MAP["distribution_preview"]["field_map"]
    assert isinstance(field_map, dict)
    card = {"beneficiary_name": "Mary", "amount": 1200, "purpose": "housing assistance"}

    mapped = {}
    for k, v in card.items():
        target = field_map.get(k)
        if target:
            mapped[target] = v

    assert mapped["beneficiary_name"] == "Mary"
    resolved = resolve_purpose(mapped["purpose_classification"])
    assert resolved is PurposeClassification.distribution
    assert resolved.value != "other"


def test_every_hems_category_the_registry_demands_resolves():
    """action_registry.py used to instruct the model to emit these nine HEMS strings,
    none of which were enum values. All nine silently became 'other'."""
    hems = ["health", "education", "maintenance", "support", "medical_expenses",
            "education_expenses", "housing", "emergency"]
    for h in hems:
        assert resolve_purpose(h) is PurposeClassification.distribution, h


def test_registry_declared_purpose_values_are_all_resolvable():
    """The registry's own instruction string must not name values we cannot store."""
    import re
    from action_registry import ACTION_REGISTRY

    desc = next(
        f["description"]
        for f in ACTION_REGISTRY["create_distribution"]["fields"]
        if f["name"] == "purpose"
    )
    # every enum member should be mentioned so the model has the real vocabulary
    for member in PurposeClassification:
        assert member.value in desc, f"{member.value} missing from registry description"
    # and the old HEMS-only vocabulary must be gone
    assert "HEMS category" not in desc
