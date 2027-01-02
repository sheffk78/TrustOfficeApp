# Trust Assistant — Phase 3: grounded answers via a read-only tool loop

Status: **LIVE in production, flag on.** `TA_TOOL_LOOP=1`, commit `fa962d2`,
deploy `fb8d05a8` (SUCCESS 2026-12-28).
Date: 2026-12-27, updated 2026-12-28 · Commits: see `git log --grep="phase 3"`

## What Phase 3 was meant to fix

Before this, answers about the member's own records came from the model's memory
of a flattened system prompt, plus whatever the retrieval layer happened to
inject. The failure mode is specific and quiet: when the model does not have a
fact, it produces a plausible one. No amount of prompt wording fixes that.
Grounding fixes it — the model gets a tool, calls it, and answers from the
result, or says it could not check.

## What was built

Three new units, plus a small addition to an existing client.

**`tool_surface.py` — five read-only tools.**
`get_trust_overview`, `list_schedule_a_assets`, `list_upcoming_deadlines`,
`search_trust_document`, `lookup_capability`.

- **No write tool exists.** `assert_read_only_surface()` fails the build if one
  is ever registered, and catches schema/handler drift.
- **Scope is server-derived.** No schema exposes `user_id` or `trust_id`.
  `Scope` is constructed from the authenticated request; `dispatch()` strips
  those keys if a model tries to pass them.
- **`request.trust_id` is client-supplied**, so queries filter on `user_id` from
  the JWT as well. `user_id` is the only guard against a forged trust_id.
- Results are clipped (`MAX_ITEMS=25`, `MAX_CHARS=1200`) so a trust with 400
  assets cannot flood the context window.

**`tool_loop.py` — one bounded round-trip.**
Round 1 may call tools; round 2 is sent `tool_choice="none"` and must answer
from what it was given. `MAX_STEPS=2`, `MAX_TOOL_CALLS=4` per round,
`MAX_RESULT_CHARS=4000` total. Fail-soft: any provider error or malformed
response returns `None` and the caller uses the existing path.

**`openrouter_client._call_openrouter_raw()` — raw message passthrough.**
The existing `_call_openrouter` flattens responses to a string, discarding
`tool_calls`. Added as a separate function so the string path every current
caller depends on is untouched.

**`chat_service.generate_response_stream(..., scope=...)` — opt-in hook.**
Gated on `TA_TOOL_LOOP`. Off → byte-identical streaming path.

## The tradeoff that keeps the flag off

A tool round-trip has to complete before there is any text to send, so the reply
arrives in one burst rather than token by token. Grounding costs the streaming
feel. That is a product decision, not a bug, which is why the flag is off.

## Verification

| Check | Result |
|---|---|
| New tests | **30 passed** (`test_tool_loop_phase3.py` 21, `test_tool_surface_db.py` 9) |
| Full backend suite | **2822 passed, 22 skipped** |
| Flag off → unchanged path | verified: text from `ai_draft_stream`, tool loop never called |
| Flag on + broken provider | verified: falls back to streaming |
| Model tool support | `deepseek/deepseek-v4-flash` tools ✓ tool_choice ✓; `google/gemini-3.8-flash` ✓ ✓ (from OpenRouter catalogue) |

### Mutation checks — proving the tests can fail

A passing test proves nothing until it has been seen to fail.

1. **Removed `user_id` from the assets query** → isolation test failed. This one
   initially did *not* fail: the fixture had no trust_id collision between users,
   so the test was vacuous. Fixed the fixture to give USER_B the *same* trust_id
   as USER_A, which is the real threat model. Now it fails when the guard goes.
2. **Allowing smuggled `scope` through `dispatch`** → handler received
   `trust_id: victim`; the strip is load-bearing.
3. **Round-2 `tool_choice`** → sequence observed `[None, "none"]`, so unbounded
   looping is impossible.

## Which turns take the loop (added 2026-12-28, `fa962d2`)

The loop answers in ONE burst and can only read five sources. Both are wrong for
some turns, so `tool_loop.should_use_tools(intent, message)` gates it. Order of
checks is load-bearing:

1. **`DETERMINISTIC_INTENTS` first.** Write intents (`add_asset`, `log_minutes`,
   …) and card intents (`check_deadlines`, `check_compliance`,
   `financial_overview`, `review_document`, …) return False. Before this gate
   the loop intercepted these and answered in prose from a reader with no write
   tool: the approval card never rendered and the member was told the change
   happened. `review_document` belongs here, not in the grounded set —
   `action_registry` maps it to a vault locator card.
2. **`CRISIS_MARKERS` second.** "My trustee just passed away, what do I do?"
   contains a record marker but belongs on the fiduciary escalation path. Checked
   before the markers for the same reason.
3. **`GROUNDED_INTENTS`** (`ask_knowledge`) **or a record phrase** in the message
   ("my trust", "my trustees", …) → True. This is what grounding is for.

A test asserts `DETERMINISTIC_INTENTS` is a superset of
`chat_service.ACTION_INTENTS`, so a new action intent cannot silently fall into
the loop. Anything unexplained defaults to False: an un-streamed answer costs
polish, a swallowed card misinforms the member.

Verified live on `fa962d2`: record question grounded in one burst and cited no
trustees rather than inventing one; greeting streamed 28 token frames with no
lookup language; write request rendered a real `asset_preview` card;
crisis message streamed 145 frames into the escalation answer.

## Known gaps


- ~~**No live end-to-end run.**~~ **Closed 2026-12-28.** Live prod turns now
  answered by the loop; record questions cite real rows or refuse honestly.
- ~~**Not deployed.**~~ **Deployed** 2026-12-28, commit `fa962d2`.

- **`search_trust_document` untested against a real analysed document** — it
  delegates to `retrieve_document_passages`, which is pre-existing, but the
  wrapper's `None` case has no fixture.
- **Watch window closed without real-user volume (closed 2027-01-02).** The 48h
  canary ran from 2026-12-28 and was watched for 5 days (10 checks, every 12h):
  zero hits on all five failure patterns, health 200 on every check, deploy
  genealogy held through 7 deploys that landed *during* the window. But the
  demo/QA harness traffic was the only chat traffic for the whole window —
  **no real member has exercised the tool loop in production yet.** A clean
  watch with zero traffic proves stability, not correctness under load. The
  flag stays on; the first real-user turns are the remaining test. Rolling it
  back stays a one-variable flip (`TA_TOOL_LOOP=0` + redeploy) and the existing
  error-loop cron + demo canary + health monitor cover the ground this watch
  covered.

## Rolling it back

Set `TA_TOOL_LOOP=0` and redeploy. With the flag off, `tool_loop.run()` returns
`None` and every turn falls through to the streaming path exactly as before the
feature existed — verified locally. The gate is ANDed with the flag, so it cannot
block the stream on its own.

