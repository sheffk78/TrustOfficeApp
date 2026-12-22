#!/usr/bin/env python3
"""Verify every configured OpenRouter model is still served (deploy preflight).

WHY THIS EXISTS
================
The unit suite pins that model *defaults* are well-formed and not on a known
retired list, but it cannot know what OpenRouter is serving today without
network -- and a network call in the unit suite makes CI slow and flaky.

The gap that actually bit us: google/gemini-2.5-flash and -pro were retired.
Production kept working only because Railway overrode them with env vars, so
the breakage was invisible. The next time a model is retired, the failure mode
is silent degradation, not an error.

This script closes that gap at deploy time. It asks OpenRouter what it serves
and compares against the resolved configuration (env var if set, else the
in-code default), then exits non-zero on any dead model.

USAGE
    OPENROUTER_API_KEY=... python scripts/check_model_defaults.py
    python scripts/check_model_defaults.py --allow-missing-key   # skip silently in CI

Exit codes: 0 all live, 1 a model is dead, 2 could not verify (network/no key).
"""

import argparse
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
sys.path.insert(0, BACKEND)

MODELS_ENDPOINT = "https://openrouter.ai/api/v1/models"
TIMEOUT = 20


def _resolved_models():
    """Resolve exactly what the app would use: env var wins, else code default."""
    import ai_client  # imported for its constants only

    return {
        "OPENROUTER_DEFAULT_MODEL": ai_client.OPENROUTER_DEFAULT_MODEL,
        "OPENROUTER_FALLBACK_MODEL": ai_client.OPENROUTER_FALLBACK_MODEL,
    }


def _live_ids():
    req = urllib.request.Request(
        MODELS_ENDPOINT, headers={"User-Agent": "trustoffice-deploy-preflight"}
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        payload = json.load(r)
    return {m["id"] for m in payload.get("data", [])}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--allow-missing-key",
        action="store_true",
        help="exit 0 instead of 2 when the model list cannot be fetched",
    )
    args = ap.parse_args()

    models = _resolved_models()

    try:
        live = _live_ids()
    except Exception as exc:  # network, DNS, 5xx, bad JSON
        msg = f"could not fetch OpenRouter model list: {type(exc).__name__}: {exc}"
        if args.allow_missing_key:
            print(f"SKIP  {msg}")
            return 0
        print(f"FAIL  {msg}")
        return 2

    print(f"OpenRouter serves {len(live)} models.")
    dead = []
    for var, model in models.items():
        if model in live:
            print(f"  LIVE  {var} = {model}")
        else:
            print(f"  DEAD  {var} = {model}   <-- not served; requests will 404")
            dead.append(f"{var}={model}")

    if dead:
        print(
            "\nRetired model(s) in config: "
            + ", ".join(dead)
            + "\nUpdate the env var on the service, or the default in ai_client.py."
        )
        return 1

    print("All configured models are live.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
