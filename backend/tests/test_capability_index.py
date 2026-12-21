"""Gate: the capability index must stay truthful, budgeted, and reviewable.

Three failure modes this test exists to catch, all of which have already
happened once in this repo:

1. DRIFT — the index stops matching the live action registry, so the assistant
   confidently denies capabilities the product has. (Block 3 named 21 of 50.)
2. ROUTING LIE — an action is described as "you can do this in chat" while the
   classifier cannot route to it. This is the council's category error and it is
   worse than silence, because the assistant promises and then fails.
3. BUDGET CREEP — the index silently grows into a second constitution, raising
   the cost of every member's every turn. Both 2026-12-19 reviewers required a
   hard ceiling.

Run: cd backend && ./venv/bin/python -m pytest tests/test_capability_index.py -q
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import capability_index as ci  # noqa: E402

SNAPSHOT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "snapshots", "capability_index.txt"
)
MANIFEST = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "snapshots", "capability_index.json"
)


def test_registry_loads():
    """A failed registry import would silently blank the index — the G1 bug."""
    actions = ci.registry_action_names()
    assert actions, f"action registry failed to load: {ci.LAST_RENDER_ERROR}"
    assert ci.LAST_RENDER_ERROR is None, ci.LAST_RENDER_ERROR


def test_every_capability_is_accounted_for():
    """No action may be invisible: it is either in-chat or named as app-only."""
    rendered = ci.render_capability_index()
    registry = set(ci.registry_action_names())
    missing = []
    for name in sorted(registry):
        if name in {"general_chat", "ask_knowledge", "emergency"}:
            continue
        if name.endswith(("_patch", "_delete")):
            # Rendered as a per-surface summary line, not by name.
            continue
        if name not in rendered:
            missing.append(name)
    assert not missing, f"capabilities invisible to the assistant: {missing}"


def test_no_action_claims_chat_when_it_cannot_route():
    """The category error: never say 'in chat' for an unroutable action."""
    rendered = ci.render_capability_index()
    assert ci.TIER1_HEADER in rendered and ci.TIER2_HEADER in rendered, (
        "tier headers missing — the split below would silently test nothing"
    )
    chat_block = rendered.split(ci.TIER2_HEADER)[0]
    for name in ci.app_only_names():
        if name.endswith(("_patch", "_delete")):
            continue
        assert name not in chat_block, (
            f"{name!r} has no chat route but is advertised as doable in chat"
        )


def test_budget():
    """The index must not exceed MAX_INDEX_TOKENS — both reviewers required this."""
    tokens = ci.index_tokens()
    assert tokens <= ci.MAX_INDEX_TOKENS, (
        f"capability index is {tokens} tokens, over the {ci.MAX_INDEX_TOKENS} budget. "
        "Trim formatting before raising the budget."
    )
    # Block 3 it replaces was ~774 tokens; the replacement must not cost more.
    assert tokens <= 774, (
        f"index grew to {tokens} tokens vs 774 for the block it replaced"
    )


def test_surface_map_has_no_stale_keys():
    """A removed/renamed action must not linger in the grouping map."""
    registry = set(ci.registry_action_names())
    stale = sorted(set(ci.surface_map_keys()) - registry)
    assert not stale, f"stale keys in _SURFACE: {stale}"


def test_surface_map_covers_every_rendered_action():
    """Unmapped actions fall to 'Other' — allowed, but it should be deliberate."""
    rendered = ci.render_capability_index()
    assert "- Other:" not in rendered, (
        "an action fell into 'Other' — add it to _SURFACE and give it a page"
    )


def test_benevolence_gating():
    """benevolence_approval only exists when the trust has the policy."""
    base = ci.render_capability_index(benevolence_enabled=False)
    bene = ci.render_capability_index(benevolence_enabled=True)
    assert "benevolence_approval" not in base, (
        "offering benevolence_approval without the policy — the router rejects it"
    )
    assert "benevolence_approval" in bene


def test_snapshot_matches():
    """Registry changes must show up as a reviewable diff, not a silent change.

    Regenerate deliberately with:
        cd backend && ./venv/bin/python scripts/gen_capability_catalog.py
    then read the diff before committing.
    """
    assert os.path.exists(SNAPSHOT), (
        f"missing snapshot {SNAPSHOT} — run scripts/gen_capability_catalog.py"
    )
    with open(SNAPSHOT, encoding="utf-8") as f:
        expected = f.read()
    actual = ci.render_capability_index()
    assert actual == expected, (
        "capability index changed without a snapshot update. Inspect with:\n"
        "  diff tests/snapshots/capability_index.txt <(render)\n"
        "If the change is correct, regenerate the snapshot and commit it."
    )


def test_manifest_matches_snapshot():
    """The manifest records tier membership for humans reading the diff."""
    if not os.path.exists(MANIFEST):
        pytest.skip("manifest not generated yet")
    with open(MANIFEST, encoding="utf-8") as f:
        manifest = json.load(f)
    assert manifest["in_chat"] == ci.chat_routable_names()
    assert manifest["app_only"] == ci.app_only_names()
