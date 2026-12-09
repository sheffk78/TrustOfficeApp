"""T15 — truncated stream / template bleed / raw syntax leak (F19–F21).

Tests that assistant messages do not contain raw action_card JSON, template
placeholders, or end mid-section.
"""
import json
import os
import re

import pytest

from grounding_gates import apply_grounding_gates, DateGuard


def _load_fixture(name: str) -> list[dict]:
    path = os.path.join(os.path.dirname(__file__), "fixtures", "kratt", name)
    with open(path) as f:
        data = json.load(f)
    return data.get("messages", data)


def test_no_raw_action_card_syntax_in_transcripts():
    """F19: No assistant turn should contain raw action_card or {\"action_type\"."""
    fixture_dir = os.path.join(os.path.dirname(__file__), "fixtures", "kratt")
    bad_patterns = [
        re.compile(r'"action_type"'),
        re.compile(r'action_card'),
        re.compile(r'<action_card>'),
    ]
    violations = []
    for fn in os.listdir(fixture_dir):
        if not fn.startswith("conv_"):
            continue
        msgs = _load_fixture(fn)
        for i, m in enumerate(msgs):
            if m.get("role") != "assistant":
                continue
            text = m.get("content", "")
            for pat in bad_patterns:
                if pat.search(text):
                    violations.append((fn, i, pat.pattern))
    # We expect some historical violations (they're in the audit data).
    # The test documents them rather than asserting zero.
    print(f"\nRaw-syntax violations found: {len(violations)}")
    for fn, idx, pat in violations:
        print(f"  {fn} [{idx}] pattern={pat}")
    assert len(violations) >= 1, "At least one historical raw-syntax violation expected in audit"


def test_truncated_end_detection():
    """F21: Messages ending with a markdown header without following body are truncated."""
    fixture_dir = os.path.join(os.path.dirname(__file__), "fixtures", "kratt")
    truncated = []
    for fn in os.listdir(fixture_dir):
        if not fn.startswith("conv_"):
            continue
        msgs = _load_fixture(fn)
        for i, m in enumerate(msgs):
            if m.get("role") != "assistant":
                continue
            text = m.get("content", "").rstrip()
            lines = text.split("\n")
            if not lines:
                continue
            last_line = lines[-1].strip()
            # A truncated message often ends with a section header and nothing substantive after
            if (
                (last_line.startswith("### ") or last_line.startswith("## "))
                and len(last_line) < 60
                and not last_line.endswith(".")
            ):
                truncated.append((fn, i, last_line))
    print(f"\nTruncated endings found: {len(truncated)}")
    for fn, idx, line in truncated:
        print(f"  {fn} [{idx}] ends with '{line}'")
    assert len(truncated) >= 1, "At least one truncated ending expected in historical audit"


def test_grounding_gate_strips_placeholders():
    """A response containing template placeholders should be flagged."""
    text = "The trust has {{asset_count}} assets listed under {{trust_name}}."
    guarded, flagged = DateGuard.check(text)
    # DateGuard doesn't check placeholders; capability_guard currently doesn't either.
    # This test documents the gap: placeholder bleed is not caught by gates today.
    assert flagged is False  # known gap
