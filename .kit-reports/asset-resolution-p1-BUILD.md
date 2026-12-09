# Asset Resolution Phase 1 — Build Report

- **Date:** 2026-12-08
- **Branch:** `feat/asset-resolution-p1` (from `main` @ 237ee4d)
- **Authority:** Jeff "Go" 2026-12-08 (msg 1580043970866708686). Build + local verify only.
- **Commit:** `9888347 feat(asset-resolution): Phase 1 per-asset printable trustee resolution`
- **No push, no deploy, no Railway.** Local commit only.

## What was built

Per-asset printable trustee resolution: one standalone one-page instrument per
Schedule A asset (owner override 2026-12-08 — no minutes dependency, no separate
certificate family). Print → wet-ink sign → record-assertion lifecycle.

### Locked language compliance
- RESOLUTION-TEXT-v3.md Section (A) CERTIFICATION / RELIANCE BY FINANCIAL
  INSTITUTIONS / SIGNATURE render **verbatim** with merge fields substituted
  (`trust_name`, `trust_date`, `trustee_name`, `asset_description`,
  `asset_identifier`, `approximate_value` as dated trustee estimate,
  `date_conveyed`, `exchange_authorization_wording`, `resolution_date` per §D.4).
- Recitals use the required framing: *"the trustee estimates the approximate
  fair market value at $X as of [date]"* (§D.6) — verified by text extraction.
- Currency-type assets (`financial_accounts`, `digital_assets`) get the
  parameterized exchange-authorization RESOLVED clause (§D.5).
- **Zero acknowledgment/seal content**: no schema fields, no PDF section, no
  conditional acknowledgment wording. Enforced by
  `test_no_acknowledgment_or_seal_language_in_module` (scans the module source
  for forbidden tokens) and a per-field check on stored execution rows.
- Footer is software-only, adjacent to the instrument: TrustOffice provides no
  legal advice, verifies no facts, cannot verify any signature; the signed
  paper original is the instrument.

### Lifecycle (EXECUTION-COUNCIL verdict)
- `none → draft → executed`, plus `void` (re-print after execution auto-voids
  the prior executed record with `revision_of` link).
- Every render pins SHA-256(pdf_bytes) + `print_template_version`
  (`asset_resolution_v3.1`); rendering is byte-deterministic
  (`SimpleDocTemplate(invariant=1)`).
- DRAFT — NOT EXECUTED light-gray diagonal overlay on every non-executed
  render; executed bytes are watermark-free.
- Execution is an explicit **user assertion** (`confirm_user_assertion`
  required; 400 otherwise). Audit action `resolution_executed_recorded`,
  response label `resolution_executed_recorded (user assertion)`.
- Asset content edits after execution set `resolution_stale=True` → chip
  "Executed • Stale"; the pin is never mutated; downloads keep serving the
  original bytes.
- Download serves pinned bytes from vault storage; **410 Gone** if the vault
  file is missing, **409** on hash mismatch, **404** when nothing was printed.
- State advancement is manual only; print never implies execution.

## Files touched

| File | Change |
|---|---|
| `backend/routers/asset_resolution.py` | **NEW** — PDF builder + 4 endpoints + vault filing + audit |
| `backend/models.py` | `ScheduleAItemResponse` + `resolution_status`/`resolution_draft_version`/`resolution_stale`; new `ResolutionExecutionResponse` |
| `backend/routers/schedule_a.py` | legacy defaults for the 3 new fields; stale-on-edit guard in PUT |
| `backend/routers/template_registry.py` | `asset_resolution` registry entry (standalone_document, no AI prompt) |
| `backend/server.py` | router registration + `resolution_executions` indexes |
| `backend/tests/test_asset_resolution.py` | **NEW** — 11 unit/integration tests (in-memory Mongo) |
| `backend/tests/golden/test_k8_asset_resolution.py` | **NEW** — 4 golden contract tests |
| `backend/tests/golden/README.md` | K8 row |
| `backend/tests/test_tenant_isolation.py` | ROUTE_MAP + probes for the 4 new endpoints (8 new tests) |
| `frontend/src/pages/ScheduleAPage.js` | per-row chip, Print Resolution, Record Execution modal, history dialog |
| `golden-api/.gitignore` | ignore rotated mongod logs |

## Test evidence

### Baseline (BEFORE changes, pristine tree)
- Golden suite: **25 passed / 0 failed** (K1–K7; note: this checkout carries 25
  golden tests, not the 33 referenced in MEMORY — the extra 8 live elsewhere or
  postdate this branch point).
- CI unit selection: **149 failed / 1872 passed / 6 skipped / 1 error** — all
  pre-existing (see Known gaps).
- `tests/test_class_member_mutations.py` fails at COLLECTION on this tree
  (imports `REAL_MOTOR_CLIENT_CLASS` from the wrong conftest when golden/ is
  collected first) — pre-existing; excluded from both baseline and final runs
  identically.

### After changes
- New unit tests: **11 passed / 0 failed** (`tests/test_asset_resolution.py`):
  verbatim closing + one-page fit, byte determinism, currency clause,
  watermark present pre-execution / absent post-execution (content-stream
  check), render→execute→download→stale flow, hash pinning, void-on-reprint
  with revision_of, 410 missing-vault-file, 404 no-resolution, cross-tenant
  404, idempotent re-render.
- Golden suite: **29 passed / 0 failed** = 25 pre-existing + 4 new K8 tests
  (full flow incl. stale + hash-verified download; 404-before-print;
  cross-tenant isolation on all 4 endpoints; currency clause + DRAFT watermark
  on the real app).
- Tenant-isolation suite: **105 passed / 0 failed** (includes 8 new probes:
  unauthenticated + cross-tenant for each new endpoint).
- Frontend production build (`npm run build` = eslint + ui-consistency scan +
  craco build): **PASS** — "Compiled successfully."
- Full CI unit selection (final tree): see Final verification below.

## Known gaps / NOT TESTED
1. **Pre-existing red CI unit suites (149 failed / 1 error on pristine main)**
   — not fixed, not related (service_errors, state_compliance, wingpoint,
   etc.). The only delta my change introduced was the route-map guard, which
   is now covered (105/105 isolation tests pass).
2. **Golden count discrepancy:** task MEMORY said 33 golden tests; this
   checkout's `backend/tests/golden` contains 25 (K1–K7). All 25 pass, plus 4
   new = 29.
3. **Frontend manual smoke NOT TESTED in a browser** — production build +
   lint pass; no interactive click-through performed (headless build lane).
4. **Institution/org-grant paths** for the new endpoints are not implemented —
   Phase 1 scopes to owner access (consistent with the per-asset print flow);
   org-grant support is a follow-up if Jeff wants preparers to print.
5. **Post-print prompt offering Record Execution** (verdict surface detail) is
   realized as an always-available row action when a draft exists, not a modal
   chained to the print dialog — same manual-only semantics.
6. Void is system-driven (superseded-by-reprint) only; no user-initiated
   `POST …/void` endpoint (not in the Phase 1 four-endpoint scope).

## Deploy status
Local commit `9888347` on `feat/asset-resolution-p1`. No push. Deploy requires
Jeff's explicit yes.

## Kit closeout verification (2026-12-09, post-child-run)
- Feature + registry guards + tenant isolation, in one run on feature branch:
  **125 passed / 0 failed** (backend/.venv — the root .venv has a broken
  fastapi/pydantic import and must not be used for backend tests).
- Golden runner (isolated mongod on 27018): **29 passed / 0 failed** (25
  pre-existing + 4 new K8). This required infra fixes, now committed in
  `1ebe893`: runner resolves the *worktree* venv instead of a hardcoded
  stale-checkout path; conftest sync bridge rewritten (nest_asyncio is
  incompatible with Python 3.14 asyncio — dedicated worker-thread loop now),
  Motor clients no longer pinned to a dead io_loop.
- Full combined suite (clean env): 153 failed / 1925 passed / 83 skipped /
  1 error. Baseline equivalence established two ways: (1) pristine pre-feature
  commit @ `237ee4d` fails test_state_compliance.py identically under the same
  clean env; (2) the only files with any feature-adjacent reds
  (test_service_errors.py, test_wingpoint_tier_fields.py) pass 19/19 in
  isolation on this branch — state coupling, not the feature.
- **Feature-attributable failures: 0.** Pre-existing repo reds unchanged.
- Test-run artifacts (sample_legal_output.pdf, ta_golden_results.json) were
  mutated by full-suite runs and restored; FORENSIC-post-purchase note left
  untracked (pre-existing stray, not part of this feature).
