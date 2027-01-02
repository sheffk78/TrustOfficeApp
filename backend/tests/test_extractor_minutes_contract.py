"""The action extractor's minutes_type table must match the template registry.

Why this test exists (2027-01-01, found in a live browser walkthrough):
the extractor prompt listed 10 canonical `minutes_type` values while the
registry declared 44. The prompt tells the model to emit `general` when the
request does not map to a listed value, so 34 templates — investment policy,
change of situs, fiscal year election, the assignment family, and others —
were unreachable through the Trust Assistant. The model was not failing; it
was obeying an instruction derived from a stale table.

The symptom was not an error. A generic `general` shell was produced and saved
successfully, with the template's own declared fields (new trustee name,
effective date, …) absent, because they were never named to the extractor. A
silent downgrade is worse than a refusal, so the table is pinned here.
"""
import re
from pathlib import Path

import pytest

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "action_extractor.md"


def _registry_items():
    """(name, entry) pairs. In TEMPLATE_REGISTRY the dict KEY is the template
    name — entries carry display_name/fields but no name of their own, which is
    why an entry.get("name") reader parses empty and quietly reports success."""
    from routers.template_registry import TEMPLATE_REGISTRY

    registry = TEMPLATE_REGISTRY
    if isinstance(registry, dict):
        pairs = registry.items()
    else:
        pairs = ((e.get("name") or e.get("template_type"), e) for e in registry)
    return [(n, e) for n, e in pairs if n and not e.get("standalone_document")]


def _registry_types() -> set[str]:
    return {name for name, _ in _registry_items()}


def _prompt_types() -> set[str]:
    text = PROMPT_PATH.read_text()
    start = text.index("Canonical `minutes_type` values")
    end = text.index("## Strong Clarification Rules", start)
    block = text[start:end]
    return set(re.findall(r"^\| `([a-z0-9_]+)` \|", block, re.M))


def test_every_registry_template_is_named_in_the_extractor_prompt():
    registry = _registry_types()
    prompt = _prompt_types()
    assert registry, "registry parsed empty — the parser, not the prompt, is wrong"
    missing = sorted(registry - prompt)
    assert not missing, (
        "These templates exist but are absent from prompts/action_extractor.md, so "
        "the model is told to emit `general` instead and their declared fields never "
        f"reach the action card: {missing}"
    )


def test_prompt_names_no_template_that_does_not_exist():
    registry = _registry_types()
    prompt = _prompt_types()
    invented = sorted(prompt - registry)
    assert not invented, (
        f"The extractor prompt lists minutes types with no registry entry: {invented}. "
        "A listed-but-missing id produces a card whose execution cannot be routed."
    )


def test_prompt_lists_the_declared_fields_for_each_template():
    """A row without its fields only fixes routing, not the card: the model
    will pick the right type and still not know what to extract, which is the
    generic-shell symptom this whole change exists to remove."""
    text = PROMPT_PATH.read_text()
    start = text.index("Canonical `minutes_type` values")
    end = text.index("## Strong Clarification Rules", start)
    block = text[start:end]

    rows = dict(re.findall(r"^\| `([a-z0-9_]+)` \| .*? \| (.*?) \|$", block, re.M))
    assert rows, "no rows parsed from the contract table"

    missing = []
    for name, entry in _registry_items():
        fields = [f.get("name") for f in (entry.get("fields") or []) if f.get("name")]
        if not fields:
            continue
        row = rows.get(name, "")
        if not any(f in row for f in fields):
            missing.append(name)
    assert not missing, (
        f"Rows exist but name none of their declared fields: {missing}. "
        "The card will come back with an empty generic shell."
    )
