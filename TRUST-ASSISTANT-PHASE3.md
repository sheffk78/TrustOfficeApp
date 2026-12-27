# Trust Assistant — Phase 3: grounded answers via a read-only tool loop

Status: **built, tested, NOT deployed, flag off by default.**
Date: 2026-12-27 · Commits: see `git log --grep="phase 3"`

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

## Known gaps

- **No live end-to-end run.** Local Mongo has 25 users and 0 trusts; prod
  secrets are not readable from here (correctly). Handler *shape* is proven
  against a real Mongo with the real schema, and model capability is proven from
  the catalogue, but nobody has yet seen a prod chat turn answered by a tool.
- **Not deployed.** Deploying needs Jeff's explicit yes.
- **`search_trust_document` untested against a real analysed document** — it
  delegates to `retrieve_document_passages`, which is pre-existing, but the
  wrapper's `None` case has no fixture.

## To turn it on (when approved)

1. Deploy the backend.
2. Set `TA_TOOL_LOOP=1` on the Railway service.
3. Ask a question whose answer is only in Schedule A. Confirm the reply cites
   the asset and does not invent one.
4. Ask something the trust does not address. Confirm it says it could not find
   it rather than supplying a clause.
5. Unset the flag if either check fails. Cost of failure is one env change.
