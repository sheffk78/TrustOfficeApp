#!/usr/bin/env python3
"""
Wave 1 backend execution-integrity tests (pytest async, single loop).

Run: cd backend && .venv-test/bin/pytest tests/test_wave1_execution_integrity.py -q
"""
import os
import sys
import uuid
import pytest
import httpx

os.environ["MONGO_URL"] = "mongodb://127.0.0.1:27999"
os.environ["DB_NAME"] = "trustoffice_wave1test_single"
os.environ["RATE_LIMIT_DISABLED"] = "1"
if not os.environ.get("JWT_SECRET"):
    os.environ["JWT_SECRET"] = "wave1-test-secret-not-used-in-prod"
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ["MAILERCLOUD_API_KEY"] = ""
os.environ["DISCORD_WEBHOOK_URL"] = ""
os.environ["TIDYCAL_API_TOKEN"] = ""
os.environ["POSTMARK_SERVER_TOKEN"] = ""

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from pymongo import MongoClient

URL = "mongodb://127.0.0.1:27999"
TEST_DB = "trustoffice_wave1test_single"

try:
    MongoClient(URL, serverSelectionTimeoutMS=3000).drop_database(TEST_DB)
except Exception:
    pass

UID = f"user_{uuid.uuid4().hex[:10]}"
EMAIL = f"wave1-{uuid.uuid4().hex[:8]}@example.com"
PASSWORD = "Wave1Test#2026"
TRUST = f"trust_{uuid.uuid4().hex[:10]}"


def seed_sync():
    db = MongoClient(URL)[TEST_DB]
    from dependencies import hash_password as get_password_hash
    now = "2026-11-30T00:00:00+00:00"
    db.users.insert_one({
        "user_id": UID, "email": EMAIL, "name": "Wave 1 Test",
        "password_hash": get_password_hash(PASSWORD), "is_admin": False,
        "created_at": now,
    })
    db.subscriptions.insert_one({
        "user_id": UID, "plan_type": "trustee", "status": "active",
        "current_period_end": "2027-11-30T00:00:00+00:00", "is_legacy_price": False,
    })
    db.trusts.insert_one({
        "trust_id": TRUST, "user_id": UID, "name": "Wave 1 Trust",
        "status": "active", "created_at": now,
    })
    return db


seed_sync()


@pytest.mark.asyncio
async def test_wave1_execution_integrity():
    from server import app
    from dependencies import require_write_access
    from database import db
    from action_layer import ACTIONS, call_action
    from chat_service import validate_extracted_action_payload
    from capability_guard import apply_capability_guard, capability_claim_detected

    app.dependency_overrides[require_write_access] = lambda: {"user_id": UID, "email": EMAIL}
    passed, failed = [], []

    def check(name, cond, detail=""):
        (passed if cond else failed).append((name, detail))
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f" — {detail}" if not cond and detail else ""))

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
        # 1. Ledger replay no duplicate
        conv_id = f"conv_{uuid.uuid4().hex[:10]}"
        card = {
            "type": "beneficiary_preview",
            "data": {
                "name": "Ledger Beneficiary", "email": "lb@example.com",
                "allocation_pct": 10, "phone": "5550002222",
            },
            "confirmation_status": "pending",
            "conversation_id": conv_id,
            "assistant_message_id": None,
        }
        await db.chat_conversations.insert_one({
            "conversation_id": conv_id, "user_id": UID, "trust_id": TRUST,
            "created_at": "2026-11-30T00:00:00+00:00",
            "messages": [
                {"role": "user", "content": "add beneficiary"},
                {"role": "assistant", "content": "Here is the card.", "action_card": card},
            ],
        })

        r = await client.post(f"/api/ai/chat/actions/{conv_id}/1/confirm", json={"action": "approve"})
        ex = r.json()["execution_result"]
        check("ledger: first approve succeeds", r.status_code == 200 and ex.get("success") is True, str(ex)[:300])
        first_id = ex.get("record_id")
        ledger = await db.action_executions.find_one({"conversation_id": conv_id})
        check("ledger row created", ledger is not None and ledger.get("status") == "completed", str(ledger)[:200])

        r2 = await client.post(f"/api/ai/chat/actions/{conv_id}/1/confirm", json={"action": "approve"})
        ex2 = r2.json()["execution_result"]
        check("ledger: replay returns stored result", ex2.get("replay") is True, str(ex2)[:300])
        check("ledger: replay no duplicate record", ex2.get("record_id") == first_id, f"{ex2.get('record_id')} != {first_id}")

        # 2. Universal dry-run contract
        required_keys = {"would_succeed", "expected_record_id", "validation_errors", "side_effects", "diff", "irreversible"}
        for name, act in ACTIONS.items():
            if name == "chat-assistant":
                continue
            payload = _sample_payload(name, act)
            outcome = await call_action(name, payload, UID, TRUST, surface="chat", dry_run=True)
            dr = outcome.get("result") or {}
            missing = required_keys - set(dr.keys())
            check(f"dry-run: {name}", not missing and isinstance(dr.get("would_succeed"), bool) and isinstance(dr.get("validation_errors"), list),
                  f"missing={missing} result={str(dr)[:200]}")

        fake_outcome = await call_action("no-such-action", {}, UID, TRUST, dry_run=True)
        check("dry-run unsupported action fails", fake_outcome.get("ok") is False, str(fake_outcome)[:200])

        # 3. Tool-schema parse + validation
        v = validate_extracted_action_payload("beneficiary_preview", {"holder_name": "Jane Doe", "email": "jane@example.com", "units": 25})
        check("tool-schema validates known action", v["valid"] is True and v["coerced"].get("holder_name") == "Jane Doe", str(v))
        inv = validate_extracted_action_payload("beneficiary_preview", {"unknown_field": "x"})
        check("tool-schema rejects unknown field", inv["valid"] is False, str(inv))
        tool_payload = {"name": "create-beneficiary", "arguments": {"holder_name": "Tool Call", "email": "tc@example.com", "units": 5}}
        parsed = _simulate_tool_parse(tool_payload)
        check("tool-call arguments shape parsed", parsed.get("holder_name") == "Tool Call", str(parsed))

        # 4. Capability-guard false claims
        claim = "I have added the new beneficiary to your trust."
        check("capability: beneficiary claim detected", capability_claim_detected(claim) is True)
        rewritten, flagged = apply_capability_guard(claim)
        check("capability: false beneficiary claim rewritten", flagged is True and "nothing was saved" in rewritten.lower(), rewritten)
        trustee_claim = "I updated the successor trustee."
        check("capability: trustee claim detected", capability_claim_detected(trustee_claim) is True)
        _, flagged2 = apply_capability_guard(trustee_claim)
        check("capability: false trustee claim rewritten", flagged2 is True)
        ok_text, ok_flagged = apply_capability_guard("Added the beneficiary.", {"success": True, "record_id": "rec_1"})
        check("capability: legitimate claim allowed", ok_flagged is False and ok_text == "Added the beneficiary.")

    app.dependency_overrides.pop(require_write_access, None)

    print(f"\n{len(passed)} passed, {len(failed)} failed")
    for name, detail in failed:
        print(f"  FAIL {name}: {detail}")
    assert not failed, f"{len(failed)} checks failed"


def _sample_payload(name: str, act) -> dict:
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
    overrides = {
        "generate-minutes": {"minutes_type": "annual", "meeting_date": "2026-11-30", "participants": ["T"], "decisions": ["D"]},
        "submit-distribution": {"beneficiary_name": "B", "amount": 100},
        "evaluate-distribution": {"beneficiary_name": "B", "amount": 100},
        "create-distribution": {"beneficiary_name": "B", "amount": 100},
        "create-beneficiary": {"holder_name": "Jane", "email": "j@example.com", "units": 10},
        "add-schedule-a-asset": {"description": "Asset", "approximate_value": 1000},
        "contribute-property-to-trust": {"description": "House", "approximate_value": 1000},
        "update-beneficiary": {"holder_name": "Ledger Beneficiary"},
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
    payload.update(overrides.get(name, {}))
    for f in act.fields:
        if f.enum and f.name in payload and payload[f.name] not in f.enum:
            payload[f.name] = f.enum[0]
    return payload


def _simulate_tool_parse(tool_payload: dict) -> dict:
    parsed = tool_payload
    if isinstance(parsed, dict):
        if "arguments" in parsed and isinstance(parsed.get("arguments"), dict):
            return parsed["arguments"]
        if "parameters" in parsed and isinstance(parsed.get("parameters"), dict):
            return parsed["parameters"]
    return {}
