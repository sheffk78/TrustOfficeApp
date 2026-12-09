"""TrustOffice Golden-Path API E2E Suite

FastAPI contract-level tests against an isolated local MongoDB.

## Run

From the worktree root:

```bash
./golden-api/run-golden-api.sh
```

Or manually after starting your own mongod on the configured port:

```bash
cd /Users/socializerender/Projects/TrustOfficeApp-wt-e2e-api
export MONGO_URL="mongodb://127.0.0.1:27017/trustoffice_golden_e2e"
export DB_NAME="trustoffice_golden_e2e"
export JWT_SECRET="golden-api-secret-do-not-use-elsewhere"
export CORS_ORIGINS="http://localhost:3001"
export STRIPE_SECRET_KEY="sk_test_placeholder"
export RATE_LIMIT_DISABLED="1"
python -m pytest backend/tests/golden -m golden -q
```

## What's covered

| Spec | File | Focus |
|------|------|-------|
| K1 | `test_k1_auth_contract.py` | register disabled, login token, wrong password 401, invalid token rejected, /auth/me |
| K2 | `test_k2_trust_lifecycle.py` | create trust, read-back, update trust, persistence proof, list scoping |
| K3 | `test_k3_beneficiary_association.py` | attach beneficiary to trust, read back, survive updates on both sides |
| K4 | `test_k4_export_contract.py` | trust JSON export, CSV exports, archive endpoint contract |
| K5 | `test_k5_billing_contract.py` | create-checkout contract, no active subscription persisted, inactive state |
| K6 | `test_k6_cross_tenant_isolation.py` | cross-account list/read/update/sub-resource isolation |
| K7 | `test_k7_admin_health_surface.py` | /health + /api/health, authed business op, unauthorized rejection |
| K8 | `test_k8_asset_resolution.py` | per-asset resolution: render/execute/download/history, hash pinning, stale flag, cross-tenant isolation, currency exchange clause, DRAFT watermark |

## Markers

- `golden` — all tests in this directory are tagged with `@pytest.mark.golden`.
- Registered in `backend/pytest.ini`.

## Runtime

- Isolated MongoDB: `golden-api/.mongodb-data` (gitignored), port 27017 preferred (27018 fallback).
- DB name: `trustoffice_golden_e2e` only.
- No production writes; no Railway; no push.
- The runner wipes the golden DB, enforces an 8-minute timeout, always tears down mongod, and writes a JSON summary to `golden-api/results/golden-api-summary.json`.
