# TrustOffice Golden-Path E2E UI Suite

Journeys covered (specs in `e2e/specs/`):

- **J1** — UI login via real form after external+admin provisioning, asserts `localStorage.auth_token` is set and URL lands on `/dashboard`.
- **J2** — UI logout clears the token and returns to `/login`.
- **J3** — Dashboard renders the provisioned trust inside `trust-manager-section`.
- **J4** — Open the trust card, rename it on Settings > Trust Profile, reload, and assert the new name persists.
- **J5** — API guardrails on the same account: second `POST /api/trusts` returns 403-class (trustee limit), `POST /api/auth/register` returns 410, `POST /api/subscription/create-checkout` returns a documented error shape because Stripe is a placeholder key.
- **J6** — Tenant isolation: a second provisioned account cannot see/list the first account's trust.
- **J7** — App shell + `GET /api/health` returns 200 `{status:'ok'}`.

## Run

```bash
cd /Users/socializerender/Projects/TrustOfficeApp-wt-e2e-ui
bash e2e/run-gate.sh
```

The runner:
1. Cleans stale `mongod` on port 27018 and uvicorn on port 8017.
2. Starts `mongod --port 27018 --bind_ip 127.0.0.1`.
3. Drops the `trustoffice_golden_e2e` database.
4. Starts uvicorn with the full golden env block (incl. `ADMIN_API_KEY` and `EXTERNAL_API_KEY`).
5. Polls `/api/health` up to 90s.
6. Runs `npx playwright test` with a 10-minute timeout guard.
7. Always tears down services and writes `e2e/results/e2e-summary.json`.

## Notes

- The frontend `build/` is already built and points at `http://127.0.0.1:8017`; do not rebuild.
- Stripe is intentionally a placeholder key; checkout tests assert the real backend error response, not a session.
- Public signup is disabled (checkout-first), so accounts are provisioned through the external partner endpoint + admin reset-password + gift-subscription helpers.

## Results artifact

`e2e/results/e2e-summary.json` is consumed by the deploy gate.
