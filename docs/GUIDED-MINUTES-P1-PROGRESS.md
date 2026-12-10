# Guided Minutes Phase 1 — Backend Progress

## Milestones Completed

### 1. Session Store + TTL
- Collection `guided_minutes_sessions` with fields per contract.
- TTL index on `expires_at` (24h) via `ensure_guided_minutes_indexes()`.
- States: ASSEMBLING → LOGISTICS → ASSET_WALK → DRAFT_READY → DONE | ABANDONED.
- Valid transitions enforced in `update_session_state()`.

### 2. Intent Classification + Dispatcher
- Added `guided_minutes` intent to `backend/prompts/intent_classifier.md`.
- Added `guided_minutes` entry to `backend/action_registry.py`.
- Added `guided_minutes` to `ACTION_INTENTS` in `backend/chat_service.py`.
- Wired deterministic branch in `backend/routers/chat.py` (before AI budget gate).
- Created `backend/guided_minutes_chat_integration.py` — full lifecycle dispatch:
  - Resume / abandon detection.
  - Scanner prefill → LOGISTICS → ASSET_WALK → DRAFT_READY.

### 3. Scanner Wiring into Prefill
- `fetch_scanner_prefill()` calls quarterly_scanner / annual_scanner.
- Downgrades to `manual_mode` when scanner data sparse (<3 items).
- Scanner-derived values labeled `app_verified`; user-provided values labeled `user_stated`.

### 4. Asset Walk + Batch-Unchanged Rule
- `categorize_assets()` splits into material (>10% corpus or changed), stale (>12mo), routine.
- Material + stale get individual turns; routine batched into single confirm turn.
- Value provenance tracked in `template_data.asset_walk[].value_source`.

### 5. Draft Save + draft_link Emission
- `save_draft_via_minutes_router()` inserts into `minutes_records` (existing collection).
- `build_draft_link_card()` emits `{kind:'draft_link', minutes_id, url, headline, summary}`.
- NEVER renders full draft text in chat per contract.

### 6. Legal-Fact Gate / Banned-Phrase Classifier
- `classify_banned_phrases()` deterministic scan for forbidden legal language.
- `enforce_banned_phrase_gate()` blocks draft save if banned phrases detected.
- System prompt constraints included in integration (no citations, no fabricated conclusions).

### 7. Tests
- `backend/tests/test_guided_minutes.py`: 29 tests covering:
  - State machine transitions (valid + invalid).
  - Resume / abandon logic.
  - Batch rule (material/stale/routine).
  - draft_link card shape.
  - Banned-phrase gate.
  - Scanner manual-mode downgrade.
  - Dispatch integration (create, resume, abandon).
- All 29 pass with `pytest -k guided_minutes`.

## Files Changed
- `backend/guided_minutes_service.py` (new)
- `backend/guided_minutes_chat_integration.py` (new)
- `backend/tests/test_guided_minutes.py` (new)
- `backend/chat_service.py` (+import, +ACTION_INTENTS)
- `backend/routers/chat.py` (+import, +deterministic branch)
- `backend/action_registry.py` (+guided_minutes entry)
- `backend/prompts/intent_classifier.md` (+guided_minutes intent)

## Remaining / Noted
- Frontend action-card rendering for `draft_link`, `guided_minutes_resume`, `guided_minutes_logistics`, `guided_minutes_asset`, `guided_minutes_batch_confirm`.
- Phase 2: inline rich-text editor, progress indicator, analytics.
