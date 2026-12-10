# Test Repair — Real Bugs Logged

Branch: kit/test-repair-env
Date: 2026-12-10

## 1. Golden suite login fixture produces "Invalid credentials" (41 tests)
- **Affected:** tests/golden/test_k1_auth_contract.py (3), test_k2_trust_lifecycle.py (4), test_k3_beneficiary_association.py (1), test_k4_export_contract.py (4), test_k5_billing_contract.py (3), test_k6_cross_tenant_isolation.py (4), test_k7_admin_health_surface.py (1), test_k8_asset_resolution.py (4), test_p2_legal_fact_gate.py (5), test_zerotype_journey_smoke.py (5)
- **Root cause:** `_provision_user()` in tests/golden/conftest.py inserts a user document but the bcrypt hash generated at fixture time does NOT match the hash computed by the live `/api/auth/login` endpoint in the app. The `register_user` fixture calls `_provision_user`, then POSTs to login — returning 401.
- **Evidence:** `AssertionError: login failed: {"detail":"Invalid credentials"}` (401 == 200) in every golden test.
- **Note:** This is a genuine product/test-harness mismatch — the golden suite expects the app to accept the fixture-inserted hash, but something in the auth pipeline (password normalisation, hash format, or a new guard) rejects it. Fixing the test fixture alone masks the mismatch; needs product investigation.

## 2. test_admin_customers_status_filter — all 6 tests FAIL
- **Affected:** tests/test_admin_customers_status_filter.py
- **Root cause:** Uses `asyncio.run(_run())` inside a synchronous test helper. Under pytest-asyncio default function-scoped loop, `asyncio.run()` creates a NEW event loop and closes it after the coroutine finishes. The mongomock client created on the FIRST module-level loop is then re-used by database.db in subsequent calls, but its internal asyncio.Future objects (from Motor operations) are bound to the closed loop → RuntimeError when `asyncio.run()` fires a second time.
- **Evidence:** RuntimeError: "Event loop is closed" or "Task got Future attached to a different loop".
- **Fix candidate:** Replace `asyncio.run(_run())` with the running pytest-asyncio loop (e.g., make `_seeded_call` async and call it from async tests).

## 3. test_exec_readback_and_audit — all 3 tests FAIL
- **Affected:** tests/test_exec_readback_and_audit.py
- **Root cause:** Same `asyncio.run()` anti-pattern inside synchronous helpers (`make_trust`, `call_delete`, etc.).
- **Fix candidate:** Convert helpers to async fixtures/functions.

## 4. test_minutes_prefill_and_link — all 6 tests FAIL
- **Affected:** tests/test_minutes_prefill_and_link.py
- **Root cause:** Same `asyncio.run()` anti-pattern inside `_seed_call`.
- **Fix candidate:** Convert `_seed_call` to an async helper.

## 5. test_benevolence_declined — 4 tests FAIL
- **Affected:** tests/test_benevolence_declined.py
- **Root cause:** Needs investigation — not yet triaged.

## 6. test_oauth_callback_redirects — all 5 tests FAIL
- **Affected:** tests/test_oauth_callback_redirects.py
- **Root cause:** Needs investigation — not yet triaged.

## 7. test_org_console_guards_20261002 — 2 tests FAIL (GrantExpiry)
- **Affected:** TestGrantExpiryFractionalDay
- **Root cause:** Needs investigation — not yet triaged.

## 8. test_provision_plan_tier_url — 2 tests FAIL
- **Affected:** tests/test_provision_plan_tier_url.py
- **Root cause:** Needs investigation — not yet triaged.

## 9. test_service_errors — 5 tests FAIL
- **Affected:** TestResolveDisconnects
- **Root cause:** Needs investigation — not yet triaged.

## 10. test_state_compliance — 2 tests FAIL
- **Affected:** TestCreateMinutesAutoRecord
- **Root cause:** Needs investigation — not yet triaged.

## 11. test_ta_honesty_days — 1 test FAIL
- **Affected:** tests/test_ta_honesty_days.py
- **Root cause:** Needs investigation — not yet triaged.

## 12. test_wingpoint_connect_e2e — 3 tests FAIL
- **Affected:** tests/test_wingpoint_connect_e2e.py
- **Root cause:** Needs investigation — not yet triaged.

## 13. test_wave1_execution_integrity — 1 ERROR
- **Affected:** tests/test_wave1_execution_integrity.py
- **Root cause:** Tries to spawn a uvicorn subprocess from `.venv-test/bin/uvicorn` which does not exist in this worktree.
- **Fix candidate:** Update the test to use the actual `.venv` path or mark it as requiring a pre-built test venv.

## Infrastructure Fixes Applied

1. **test_class_member_mutations.py collection error fixed**
   - Changed `from conftest import REAL_MOTOR_CLIENT_CLASS` → `from tests.conftest import REAL_MOTOR_CLIENT_CLASS` (line 42).
   - Fixes ImportError when golden/conftest.py shadows tests/conftest.py.

## Remaining Issues (honest state)

- **Collection errors:** 349 (all ERRORs = RuntimeError "different loop" in async fixtures using `await db[...]` under pytest-asyncio function-scoped loop with mongomock-motor client cached across loops).
- **FAILEDs:** 73 (root causes: golden login hash mismatch (41), asyncio.run() anti-pattern (15), untriaged (17)).
