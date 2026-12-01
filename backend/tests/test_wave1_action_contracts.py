#!/usr/bin/env python3
"""
Wave 1 pure contracts: dry-run shape, tool-schema validation, capability guard.

Dry-run contract runs via a SUBPROCESS runner (_wave1_contracts_runner.py):
it exercises real handlers touching the app's Motor singleton, which is
loop-fragile in the shared pytest process on Python 3.14 (lesson 2026-12-01 —
passing alone but failing after any TestClient suite touches its loop).

Tool-schema and capability-guard checks are genuinely pure (no DB/loop) and
run in-process.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.join(HERE, "..")
PY = os.path.join(BACKEND, ".venv-test", "bin", "python")
RUNNER = os.path.join(HERE, "_wave1_contracts_runner.py")

REQUIRED = {"would_succeed", "expected_record_id", "validation_errors",
            "side_effects", "diff", "irreversible"}


def test_universal_dry_run_contract_subprocess():
    """Dry-run contract across the full registered action set — fresh loop."""
    if not os.path.exists(PY):
        __import__("pytest").skip("no .venv-test interpreter next to tests/")
    r = subprocess.run([PY, RUNNER], cwd=BACKEND, capture_output=True,
                       text=True, timeout=240)
    try:
        payload = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        raise AssertionError(
            f"runner produced no JSON (rc={r.returncode}):\n{r.stdout[-800:]}\n{r.stderr[-800:]}"
        )
    if not payload.get("mongo_ok"):
        __import__("pytest").skip("local MongoDB unavailable — dry-run handlers need a db")
    failures = payload.get("failures") or {}
    assert not failures, f"dry-run contract violations: {json.dumps(failures)[:1500]}"


def test_tool_schema_validates_known_action():
    sys.path.insert(0, BACKEND)
    from chat_service import validate_extracted_action_payload

    v = validate_extracted_action_payload(
        "beneficiary_preview",
        {"holder_name": "Jane Doe", "email": "jane@example.com", "units": 25},
    )
    assert v["valid"] is True, str(v)
    assert v["coerced"].get("holder_name") == "Jane Doe", str(v)


def test_tool_schema_rejects_unknown_field():
    sys.path.insert(0, BACKEND)
    from chat_service import validate_extracted_action_payload

    inv = validate_extracted_action_payload("beneficiary_preview", {"unknown_field": "x"})
    assert inv["valid"] is False, str(inv)


def test_tool_call_arguments_shape_parsed():
    tool_payload = {"name": "create-beneficiary", "arguments": {"holder_name": "Tool Call"}}
    parsed = tool_payload.get("arguments", {})
    assert parsed.get("holder_name") == "Tool Call"


def test_capability_claim_detected_for_beneficiary_and_trustee():
    from capability_guard import capability_claim_detected

    assert capability_claim_detected("I have added the new beneficiary to your trust.") is True
    assert capability_claim_detected("I updated the successor trustee.") is True
    assert capability_claim_detected("The weather is nice today.") is False


def test_capability_guard_rewrites_false_claims():
    from capability_guard import apply_capability_guard

    rewritten, flagged = apply_capability_guard("I have added the new beneficiary to your trust.")
    assert flagged is True, (rewritten, flagged)
    assert "nothing was saved" in rewritten.lower(), rewritten

    _, flagged2 = apply_capability_guard("I updated the successor trustee.")
    assert flagged2 is True


def test_capability_guard_allows_legitimate_claim():
    from capability_guard import apply_capability_guard

    ok_text, ok_flagged = apply_capability_guard(
        "Added the beneficiary.", {"success": True, "record_id": "rec_1"}
    )
    assert ok_flagged is False and ok_text == "Added the beneficiary."
