# TrustOffice Phase 1 — Lifecycle Correctness Shadow Replay

**Run:** 2026-11-30T20:10Z · **DB:** `trustoffice.governance_tasks` (lowercase — case-sensitive; read-only via `~/bin/rwy mongo`)
**Note:** a first pass of this replay used `db.getSiblingDB("TrustOffice")` (capital T) which resolved to an empty database — 0-scan, false neutral. Corrected numbers below come from the re-run.

## Summary

| Metric | Value |
|---|---|
| Total tasks | 470 |
| Completed under new rule (status==completed OR completed_at set) | 42 |
| Active under new rule | 428 |
| Suppression candidates (per-rule counts, NOT disjoint) | 305 seeded-type ⊃ 55 no-assets · 42 resurfacing |

## Classification by reason

| Reason | Count | Note |
|---|---|---|
| completed-but-resurfacing | 42 | completed_at set but status not "completed" — excluded from active surfaces by new rule; mostly distribution_review/quarterly_review tasks |
| seeded-type | 305 | annual/quarterly/compensation/asset_revaluation types (matches 309 bad-type baseline minus 4) |
| no-assets | 55 | asset_revaluation tasks whose trust has no Schedule A items (subset of seeded-type) |
| corrupted-status-"None" | 0 | see root-cause note below |

## Root-cause correction (str(None) corruption)

The 2 corrupted docs reported in Phase 0 ("Review Q4 distributions - COMPLETED", completed_at set, status literal "None") are **NOT live rows in trustoffice.governance_tasks** — probes by task_id (task_cd2421c43173, task_00c65b6d4065) show both rows healthy (status pending/completed_at null). The corrupted records exist only inside **serialized snapshot JSON on the two DEMO trusts' latest_snapshot payloads** — a display/serialization-layer artifact on demo data, not a production write-path bug. Consequence: the defensive str(None) guard + completion-either-signal rule (built in this branch) remain correct; the historical writer never existed in current code (confirmed against git history by Phase-1 builder). **Phase-0's claim is hereby corrected in the record.**

## 5 worst cases

Resurfacing sample (would now be suppressed, correctly): trust_fdec6b904f8e distribution_review (completed_at 2026-03-01), trust_1b4f4348c717 (2026-04-07), trust_254975473c9a (2026-04-14), trust_b153af731082 quarterly_review (2026-08-20), trust_fe3d461c73c5 distribution_review.

## Methodology

1. ACTIVE mirror: `$nor: [{status:"completed"}, {completed_at:{$ne:null}}]` (matches services/tasks_lifecycle.py is_task_complete).
2. Per-rule classification in priority order: resurfacing → seeded-type → no-assets → active.
3. Aggregate-only output (no credentials, no full docs; titles/trust_ids only in sample).
4. Executed via mongosh --file with db.getSiblingDB("trustoffice") (lowercase) internally.
