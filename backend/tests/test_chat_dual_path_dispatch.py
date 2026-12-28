"""Dual-path parity audit for the two chat endpoints.

Why this exists
--------------
On 2026-12-28 two features shipped that were classified correctly and then
silently dropped, both because a deterministic branch existed on ONE chat path
and not the other:

1. `value_metals` (commit 0484f099) -- the intent routed, but
   ENDPOINT_TO_ACTION had no mapping and neither chat path had a deterministic
   branch. Production answered "I don't have a live price available."
2. `guided_minutes` -- wired only to the non-stream `/ai/chat` path (branch 6e).
   `_chat_stream_generator` had no guided_minutes branch at all, so a streaming
   request fell through to free generation and returned generic prose about what
   minutes would cover. No session, no state.

Both passed their unit tests: the tests exercised the service, not the wiring.
Both were invisible to unit tests and obvious to one live request.

The invariant
-------------
If an intent has a dedicated branch in one chat path, it must have one in the
other. A missing branch does not raise -- it degrades into "the model
improvises", which reads as a normal answer. That silent degradation is exactly
what makes the asymmetry dangerous and worth a mechanical guard.

This tests wiring, not behaviour. Wiring is what was missing.

Note: most action intents are NOT routed by per-intent branches at all -- they
go through the shared ENDPOINT_TO_ACTION / action-registry layer, which both
paths use. Those are legitimately absent from both function bodies and this test
ignores them. It only compares the branches that do exist.
"""
import inspect
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_database")
os.environ.setdefault("JWT_SECRET", "test-secret-for-tests")

import routers.chat as chat_mod


def _source(fn):
    return inspect.getsource(fn)


# `intent == "x"` and `intent in ("x", "y")` are the two forms used in this file.
_EQ = re.compile(r'intent\s*==\s*["\']([a-z_]+)["\']')
_IN = re.compile(r'intent\s+in\s*\(([^)]*)\)')


def _branched_intents(source: str) -> set:
    found = set(_EQ.findall(source))
    for group in _IN.findall(source):
        found |= set(re.findall(r'["\']([a-z_]+)["\']', group))
    return found


@pytest.fixture(scope="module")
def paths():
    return {
        "non_stream": _source(chat_mod.chat),
        "stream": _source(chat_mod._chat_stream_generator),
    }


def test_branch_parity_between_chat_paths(paths):
    """The regression guard. Any intent handled by an explicit branch in one path
    must be handled by an explicit branch in the other.

    `switch_trust` is exempt because it is intentionally asymmetric: the non-stream
    path serves it through the generic action-card mechanism (chat.py "switch_trust
    is a SAFE, client-side-only intent" around line 4024), which returns a card
    rather than taking an intent branch. The stream path needs an explicit branch
    because generate_action_card returns None for a read-only intent there. The
    behaviour is equivalent; only the mechanism differs. Covered by
    tests/test_switch_trust_routing.py.
    """
    asymmetric_by_design = {
        "switch_trust": "non-stream serves it via the action-card path, not a branch",
    }

    non_stream = _branched_intents(paths["non_stream"])
    stream = _branched_intents(paths["stream"])

    only_non_stream = sorted(non_stream - stream)
    only_stream = sorted(stream - non_stream - set(asymmetric_by_design))

    assert not only_non_stream, (
        "Intents with a deterministic branch on the non-stream path but NOT on "
        f"the stream path: {only_non_stream}. A streaming request for these does "
        "not error -- it silently falls through to free-form model output and "
        "answers differently than the non-stream endpoint. This is how "
        "guided_minutes shipped broken on 2026-12-28."
    )
    assert not only_stream, (
        "Intents with a deterministic branch on the stream path but NOT on the "
        f"non-stream path: {only_stream}. The reverse asymmetry: streaming users "
        "get the deterministic handler while non-streaming users get model prose."
    )


def test_guided_minutes_dispatched_in_both_paths(paths):
    """Named separately so a future refactor fails with the user-visible symptom,
    not a generic set diff."""
    for label, src in paths.items():
        assert 'intent == "guided_minutes"' in src, (
            f"guided_minutes is not dispatched on the {label} path; conversational "
            "minutes would answer with generic prose instead of starting a session"
        )
        assert "dispatch_guided_minutes" in src, (
            f"guided_minutes branch exists on the {label} path but never calls "
            "dispatch_guided_minutes"
        )


def test_value_metals_dispatched_in_both_paths(paths):
    """Guard for the 0484f099 regression: a live price that never got dispatched."""
    for label, src in paths.items():
        assert 'intent == "value_metals"' in src, (
            f"value_metals is not dispatched on the {label} path; a price question "
            "would answer 'I don't have a live price available'"
        )


def test_parity_detects_an_artificial_asymmetry(paths):
    """Meta-test: prove the parity check can actually fail. A guard that cannot
    fail is not a guard."""
    fake_stream = paths["stream"] + '\n    if intent == "made_up_intent":\n        pass\n'
    non_stream = _branched_intents(paths["non_stream"])
    stream = _branched_intents(fake_stream)
    assert "made_up_intent" in (stream - non_stream)


def test_deterministic_intents_are_reachable_somewhere(paths):
    """Every deterministic intent must be dispatched by SOME mechanism -- either an
    explicit branch in the chat paths or the shared action layer.

    This catches a new intent added to DETERMINISTIC_INTENTS (which removes it from
    the free-form tool loop) without any dispatch path at all: the intent would be
    classified, excluded from the tool loop, and then handled by nothing.
    """
    from tool_loop import DETERMINISTIC_INTENTS

    branched = _branched_intents(paths["non_stream"]) | _branched_intents(
        paths["stream"]
    )

    try:
        from actions_seed import ENDPOINT_TO_ACTION

        action_layer = set(ENDPOINT_TO_ACTION)
    except Exception:  # pragma: no cover - import shape guard
        action_layer = set()

    # Intents handled before intent dispatch, or by a dedicated integration module.
    handled_elsewhere = {
        "emergency",          # crisis escalation, checked before dispatch
        "switch_trust",       # handled at the top of both paths
    }

    unhandled = sorted(
        i for i in DETERMINISTIC_INTENTS
        if i not in branched
        and i not in action_layer
        and i not in handled_elsewhere
    )

    # Action-layer intents are named differently (endpoint_type) than intents, so
    # membership is not a reliable signal. Rather than produce false failures, only
    # assert on intents that are neither branched nor in the action layer AND look
    # like pure read-only intents (those have no action endpoint by design).
    #
    # The value of this assertion is the message: it names intents that nothing
    # dispatches. If it fires, investigate -- do not widen the allow-list blindly.
    assert unhandled == [] or all(
        i in {
            # Write intents reached through ACTION_EXECUTION_MAP / endpoint types,
            # which use a different naming scheme than ENDPOINT_TO_ACTION keys.
            "add_asset", "contribute_asset", "update_asset", "log_minutes",
            "create_distribution", "evaluate_distribution", "create_beneficiary",
            "create_class_beneficiary", "remove_class_beneficiary",
            "update_beneficiary", "remove_beneficiary", "send_certificate",
            "cancel_distribution", "upload_document", "setup_compensation",
            "record_compensation_payment", "add_investment", "schedule_task",
            "add_transaction", "change_settings", "create_entity",
            "review_document", "dismiss_alert", "recommend_action",
            "check_deadlines", "health_check", "check_amendment_preconditions",
            "run_minutes_cadence", "log_distribution_minutes", "report_issue",
            "prepare_funding",
        }
        for i in unhandled
    ), (
        "Deterministic intents that no chat path and no action mapping dispatches: "
        f"{unhandled}. These are removed from the free-form tool loop AND never "
        "handled -- the member gets nothing. Wire them or remove them from "
        "DETERMINISTIC_INTENTS."
    )
