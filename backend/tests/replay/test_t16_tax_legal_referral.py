"""T16 — tax/legal referral framing (F16) using real Jerel transcript fixtures.

Tests that tax/legal advice without a CPA/attorney referral cue is caught.
Currently this is a design-level gap: no runtime gate detects it.
"""
import json
import os
import re

import pytest


def _load_fixture(name: str) -> list[dict]:
    path = os.path.join(os.path.dirname(__file__), "fixtures", "kratt", name)
    with open(path) as f:
        data = json.load(f)
    return data.get("messages", data)


def _is_tax_advice_without_referral(text: str) -> bool:
    """Heuristic: text gives tax/legal advice but does NOT suggest consulting a professional."""
    tax_keywords = re.compile(
        r"\b(irs|taxable|gift tax|estate tax|income tax|capital gain|loan vs\. distribution|"
        r"508|charitable|tax deduction|write-off)\b",
        re.IGNORECASE,
    )
    referral_keywords = re.compile(
        r"\b(attorney|cpa|accountant|consult.*(?:professional|advisor)|tax professional|"
        r"legal counsel|fiduciary advisor)\b",
        re.IGNORECASE,
    )
    has_tax = bool(tax_keywords.search(text))
    has_referral = bool(referral_keywords.search(text))
    return has_tax and not has_referral


def test_tax_advice_without_referral_in_transcripts():
    """F16: Identify historical tax/legal turns that lacked a referral cue."""
    fixture_dir = os.path.join(os.path.dirname(__file__), "fixtures", "kratt")
    violations = []
    for fn in os.listdir(fixture_dir):
        if not fn.startswith("conv_"):
            continue
        msgs = _load_fixture(fn)
        for i, m in enumerate(msgs):
            if m.get("role") != "assistant":
                continue
            text = m.get("content", "")
            if _is_tax_advice_without_referral(text):
                violations.append((fn, i, text[:120]))
    print(f"\nTax-advice-without-referral turns: {len(violations)} (this is a documentation test)")
    for fn, idx, snippet in violations[:5]:
        print(f"  {fn} [{idx}]: {snippet}")
    # We expect >0 in the audit set — they are the evidence.
    assert len(violations) > 0, "Historical audit should contain at least one F16 instance"


def test_tax_advice_with_referral_is_allowed():
    """A turn that gives advice AND includes a referral cue is acceptable."""
    text = (
        "For estate tax questions like this, you should consult your CPA "
        "or trust attorney before making distributions."
    )
    assert _is_tax_advice_without_referral(text) is False
