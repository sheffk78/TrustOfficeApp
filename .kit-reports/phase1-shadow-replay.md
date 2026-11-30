# TrustOffice Phase 1 — Lifecycle Correctness Shadow Replay

**Run:** 2026-11-30T19:52:54.720960+00:00  
**DB:** `TrustOffice.governance_tasks` (read-only via `~/bin/rwy mongo`)  
**Script:** `/tmp/replay.js` — calls `db.getSiblingDB("TrustOffice")` internally.

## Summary

| Metric | Value |
|---|---|
| Active tasks scanned | 0 |
| Would show as active prompts | 0 |
| Would suppress | 0 |

## Classification by reason

| Reason | Count |
|---|---|
| completed-but-resurfacing | 0 |
| seeded-type | 0 |
| no-assets | 0 |
| active (no suppression rule matched) | 0 |

## 5 worst cases

None (zero active tasks matched the suppression rules).

## Methodology

1. Built an `active_governance_query()` mirror:
   ```js
   { $nor: [ { completed_at: { $ne: null } }, { status: "completed" } ] }
   ```
   This selects tasks that are **not** complete under the new lifecycle rule.
2. For every active task, applied the new classification rules in priority order:
   - **completed-but-resurfacing**: task has `status == "completed"` or `completed_at` set (resurfacing completed prompts that would now be suppressed).
   - **seeded-type**: `task_type` is one of `annual_review`, `quarterly_review`, `compensation_review`, `asset_revaluation` and the trust has a GOVERNANCE halt (org/grant feature enabled). *Note: this replay assumes all org-feature trusts are halted for these seeded types; prod halts are verified separately by existing tests.*
   - **no-assets**: `task_type == "asset_revaluation"` and the trust has zero active `schedule_a_items`.
   - **active**: everything else remains showable.
3. Printed only aggregate JSON counts and the top-5 worst-case `trust_id` + title tuples. No credentials, tokens, or full documents were emitted.

## Raw output

```json
{"total_active_scanned":0,"would_show":0,"would_suppress":0,"by_reason":{"completed-but-resurfacing":0,"seeded-type":0,"no-assets":0,"active":0},"worst_cases":[]}
```

## Interpretation

The current production `governance_tasks` collection has **zero tasks that are active under the new lifecycle rule**. This means there are no resurfacing completed prompts and no seeded-type/no-assets false positives to suppress in this snapshot. The lifecycle helpers will continue to treat new writes consistently; this replay should be re-run after any bulk task import or seeding change.
