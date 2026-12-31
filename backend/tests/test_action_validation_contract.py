"""Regression: bad input in an action parameter must be a rejection, not a 500.

Production failure (2 occurrences, 2026-12-23):
  TypeError: Field 'notes' must be a string
  POST /api/ai/chat/actions/conv_7d10899d3af8/1/confirm

_validate_type raises bare TypeError while every caller (call_action,
chat_service) catches only ActionError, so an LLM-shaped type mismatch escaped as
an unhandled 500 and the member could never confirm the action card.

The fix (commit e1ea157c) converts TypeError to ActionError at the single
validation choke point, validate_params. It deliberately left _validate_type
raising TypeError, so this file asserts the CONTRACT that matters — validate_params
and above never leak a TypeError — rather than pinning the internal helper's
exception type. Pinning the helper would have made the fix look broken to anyone
who later tidied the helper's signature.

Written 2026-12-31 after finding that e1ea157c shipped the fix with only its broad
acceptance suite (test_acceptance_session_20261223.py) and no focused test for this
invariant, so a refactor of validate_params could have silently reopened the 500.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from action_layer import Action, ActionError, F, validate_params  # noqa: E402


async def _noop_handler(params, ctx):
    return {"ok": True}


def _make_action(name, fields):
    return Action(name=name, description="test action",
                  handler=_noop_handler, fields=fields, write=True)


def test_type_mismatch_never_escapes_validate_params():
    """The production path: call_action -> validate_params -> _validate_type.

    Every one of these is a 400-shaped rejection, not a 500.
    """
    cases = [
        ({"notes": 1}, "string"),
        ({"notes": {"nested": "object"}}, "string"),
        ({"notes": "ok", "count": "not-a-number"}, "number"),
        ({"notes": "ok", "count": [1]}, "number"),
        ({"notes": "ok", "flag": "maybe"}, "boolean"),
        ({"notes": "ok", "items": "not-a-list"}, "list"),
        ({"notes": "ok", "meta": "not-a-dict"}, "dict"),
    ]
    for params, _kind in cases:
        act = _make_action("type-test", [
            F("notes", "string", required=True, description="n"),
            F("count", "number", required=False, description="c"),
            F("flag", "boolean", required=False, description="f"),
            F("items", "list", required=False, description="i"),
            F("meta", "dict", required=False, description="m"),
        ])
        try:
            validate_params(act, params)
        except ActionError as exc:
            assert exc.code == "action_params_invalid"
            assert exc.detail, "detail must be human-readable"
        except TypeError as exc:  # the defect
            pytest.fail(f"bare TypeError escaped for {params}: {exc}")
        else:
            pytest.fail(f"expected rejection for {params}")


def test_production_message_shape_is_preserved():
    """Support triage greps logs for this wording; it must survive the conversion."""
    act = _make_action("note-shape", [F("notes", "string", required=True, description="n")])
    with pytest.raises(ActionError) as exc:
        validate_params(act, {"notes": 5})
    assert exc.value.code == "action_params_invalid"
    assert "Field 'notes' must be a string" in exc.value.detail


def test_conversion_keeps_the_cause_chain():
    """`raise ... from e` matters: without it the traceback loses why it failed."""
    act = _make_action("note-cause", [F("notes", "string", required=True, description="n")])
    with pytest.raises(ActionError) as exc:
        validate_params(act, {"notes": 5})
    assert isinstance(exc.value.__cause__, TypeError)


def test_valid_coercions_still_work():
    """The conversion must not disturb the happy path."""
    act = _make_action("ok-path", [
        F("notes", "string", required=True, description="n"),
        F("count", "number", required=False, description="c"),
        F("flag", "boolean", required=False, description="f"),
    ])
    out = validate_params(act, {"notes": "hello", "count": "42", "flag": "yes"})
    assert out["notes"] == "hello"
    assert out["count"] == 42
    assert out["flag"] is True


def test_required_field_still_reports_its_own_error():
    """Pre-existing behaviour must not be shadowed by the new except clause."""
    act = _make_action("required-test", [F("notes", "string", required=True, description="n")])
    with pytest.raises(ActionError) as exc:
        validate_params(act, {})
    assert "required" in exc.value.detail.lower()
