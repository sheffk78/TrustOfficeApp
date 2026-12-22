"""Model defaults must name models that actually exist (2026-12-22).

WHY THIS EXISTS
================
ai_client.py defaulted OPENROUTER_DEFAULT_MODEL to google/gemini-2.5-flash and
OPENROUTER_FALLBACK_MODEL to google/gemini-2.5-pro. OpenRouter retired both; they
now 404. Production never noticed because Railway sets real env vars -- meaning
the failure was invisible until an environment forgot them, at which point
classification silently fell through to Ollama and defaulted to general_chat.
Nothing raised. A member would just get dumber answers.

This test locks two rules that are cheap to check and expensive to get wrong:

  1. Every model identifier referenced as a DEFAULT must be syntactically a
     vendor/model slug. A bare name silently fails at request time, not import.
  2. Primary and fallback must come from DIFFERENT vendors. A same-vendor
     fallback dies in the same outage as the primary, so it provides no cover.

The live "does OpenRouter still serve it" check is deliberately NOT in the unit
suite -- it needs network and would make CI flaky and slow. It lives in
scripts:check_model_defaults.py, meant to be run by the deploy preflight.
"""

import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import ai_client  # noqa: E402

DEFAULT_MODELS = {
    "OPENROUTER_DEFAULT_MODEL": ai_client.OPENROUTER_DEFAULT_MODEL,
    "OPENROUTER_FALLBACK_MODEL": ai_client.OPENROUTER_FALLBACK_MODEL,
}

SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._:-]*$")


@pytest.mark.parametrize("var,model", sorted(DEFAULT_MODELS.items()))
def test_model_default_is_a_vendor_slug(var, model):
    assert model, f"{var} resolved to an empty string"
    assert SLUG.match(model), (
        f"{var}={model!r} is not a vendor/model slug. A bare or malformed name "
        f"fails at request time, not at import time, so it ships silently."
    )


@pytest.mark.parametrize("var,model", sorted(DEFAULT_MODELS.items()))
def test_model_default_is_not_a_known_retired_model(var, model):
    """Regression pin for the specific models OpenRouter retired."""
    retired = {
        "google/gemini-2.5-flash",
        "google/gemini-2.5-pro",
        "anthropic/claude-3.5-haiku",
    }
    assert model not in retired, (
        f"{var} points at {model!r}, which OpenRouter has retired (404). "
        f"Production masked this via env vars; a fresh environment would fail "
        f"open to the Ollama path."
    )


def test_primary_and_fallback_are_different_vendors():
    primary = ai_client.OPENROUTER_DEFAULT_MODEL
    fallback = ai_client.OPENROUTER_FALLBACK_MODEL
    assert primary.split("/")[0] != fallback.split("/")[0], (
        f"primary and fallback are both {primary.split('/')[0]!r}. A same-vendor "
        f"fallback dies in the same outage as the primary, so it offers no cover."
    )


def test_primary_and_fallback_are_not_identical():
    assert (
        ai_client.OPENROUTER_DEFAULT_MODEL != ai_client.OPENROUTER_FALLBACK_MODEL
    ), "fallback must differ from primary or it can never serve as a fallback"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
