#!/usr/bin/env python3
"""
Wave 1 dry-run contract runner — executed as a SUBPROCESS by
test_wave1_action_contracts.py.

Why a subprocess: the dry-run contract must exercise the REAL action handlers,
which touch the app's Motor singleton. In the shared pytest process another
suite's TestClient may have already closed its event loop, leaving Motor bound
to a dead loop ("RuntimeError: Event loop is closed" regardless of suite
order). A fresh interpreter has no prior loop, so asyncio.run works cleanly.

stdout: one JSON object: {"mongo_ok": bool, "results": {action: {"missing": [...],
"would_succeed": bool, "validation_errors_is_list": bool, ...}}, "failures": {...}}
"""
import asyncio
import json
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_wave1_contracts")
os.environ.setdefault("RATE_LIMIT_DISABLED", "1")
os.environ["MAILERCLOUD_API_KEY"] = ""
os.environ["POSTMARK_SERVER_TOKEN"] = ""
os.environ["TIDYCAL_API_TOKEN"] = ""

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

REQUIRED = ["would_succeed", "expected_record_id", "validation_errors",
            "side_effects", "diff", "irreversible"]

OVERRIDES = {
    "generate-minutes": {"minutes_type": "annual", "meeting_date": "2026-11-30", "participants": ["T"], "decisions": ["D"]},
    "submit-distribution": {"beneficiary_name": "B", "amount": 100},
    "evaluate-distribution": {"beneficiary_name": "B", "amount": 100},
    "create-distribution": {"beneficiary_name": "B", "amount": 100},
    "create-beneficiary": {"holder_name": "Jane", "email": "j@example.com", "units": 10},
    "add-schedule-a-asset": {"description": "Asset", "approximate_value": 1000},
    "contribute-property-to-trust": {"description": "House", "approximate_value": 1000},
    "update-beneficiary": {"holder_name": "Sample"},
    "update-schedule-a-asset": {"asset_description": "Asset"},
    "update-trust-settings": {"field": "name", "value": "New Name"},
    "upload-vault-document": {"title": "Doc", "category": "other"},
    "create-compensation-plan": {"trustee_name": "T", "annual_amount": 1000},
    "record-compensation-payment": {"trustee_name": "T", "amount": 100},
    "add-investment": {"asset_name": "Stock"},
    "create-governance-task": {"task_type": "annual_review", "description": "Task"},
    "create-transaction": {"transaction_type": "income", "amount": 100, "description": "X"},
    "create-entity": {"name": "LLC", "entity_type": "holding_llc"},
    "dismiss-alert": {"criterion_name": "test"},
    "add-class-beneficiary": {"class_type": "remainder", "description": "Class"},
    "remove-class-beneficiary": {"class_name": "Class"},
    "send-certificate": {"holder_name": "Jane", "email": "j@example.com"},
    "cancel-distribution": {"beneficiary_name": "B", "amount": 100, "date": "2026-11-30"},
    "book-consult": {"name": "X", "email": "x@example.com"},
}


def _sample_payload(name, act):
    payload = {}
    for f in act.fields:
        if f.required:
            if f.type == "string":
                payload[f.name] = "Sample"
            elif f.type == "number":
                payload[f.name] = 100
            elif f.type == "boolean":
                payload[f.name] = True
            elif f.type == "list":
                payload[f.name] = ["A", "B"]
            elif f.type == "dict":
                payload[f.name] = {}
        elif f.default is not None:
            payload[f.name] = f.default
    payload.update(OVERRIDES.get(name, {}))
    for f in act.fields:
        if f.enum and f.name in payload and payload[f.name] not in f.enum:
            payload[f.name] = f.enum[0]
    return payload


def _mongo_ok() -> bool:
    try:
        from pymongo import MongoClient
        MongoClient(os.environ["MONGO_URL"], serverSelectionTimeoutMS=2000).server_info()
        return True
    except Exception:
        return False


def main():
    if not _mongo_ok():
        print(json.dumps({"mongo_ok": False, "results": {}, "failures": {}}))
        return 0

    from action_layer import ACTIONS, call_action

    results, failures = {}, {}
    for name, act in ACTIONS.items():
        if name == "chat-assistant":
            continue
        payload = _sample_payload(name, act)
        try:
            outcome = asyncio.run(call_action(name, payload, "user_contract", "trust_contract",
                                              surface="chat", dry_run=True))
        except Exception as e:  # noqa: BLE001 — contract failure IS the finding
            failures[name] = f"exception: {type(e).__name__}: {e}"
            continue
        dr = (outcome or {}).get("result") or {}
        missing = [k for k in REQUIRED if k not in dr]
        ok = (
            not missing
            and isinstance(dr.get("would_succeed"), bool)
            and isinstance(dr.get("validation_errors"), list)
            and isinstance(dr.get("diff"), list)
            and isinstance(dr.get("irreversible"), bool)
        )
        results[name] = {
            "ok": ok,
            "missing": missing,
            "would_succeed": dr.get("would_succeed"),
            "validation_errors_is_list": isinstance(dr.get("validation_errors"), list),
            "diff_is_list": isinstance(dr.get("diff"), list),
            "irreversible_is_bool": isinstance(dr.get("irreversible"), bool),
            "sample": str(dr)[:160],
        }
        if not ok:
            failures[name] = f"missing={missing} sample={str(dr)[:200]}"

    # Unsupported action must fail cleanly rather than throw.
    try:
        outcome = asyncio.run(call_action("no-such-action", {}, "user_contract", "trust_contract", dry_run=True))
        results["__unsupported__"] = {"ok": (outcome or {}).get("ok") is False}
        if (outcome or {}).get("ok") is not False:
            failures["__unsupported__"] = str(outcome)[:200]
    except Exception as e:  # noqa: BLE001
        failures["__unsupported__"] = f"exception: {type(e).__name__}: {e}"

    print(json.dumps({"mongo_ok": True, "results": results, "failures": failures}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
