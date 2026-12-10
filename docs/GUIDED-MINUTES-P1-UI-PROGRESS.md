# Guided Minutes Phase 1 — Frontend UI Progress

## Task
Implement frontend support for the `draft_link` chat card (kind:'draft_link') and guided-flow quick chips per the DESIGN-GUIDED-MINUTES-2026-12-10 and API contract.

## Branch
kit/guided-minutes-p1-ui

## Changes Planned
1. **ActionCard.js**: Add `draft_link` type to TYPE_CONFIG, render a link-button card that routes to `/minutes/<minutes_id>` — never renders full draft text inline.
2. **ChatPanel.js**: Add guided-flow quick chips (Start quarterly draft / Still $X / Update / Skip this one / Confirm all unchanged) in message-level chip rows, styled consistent with existing empty-state chips.
3. **useChatStream.js**: Handle `draft_link` action cards from backend SSE `done` event (type parsing + buildActionCards support).
4. **index.css**: Add `.message-quick-chips` scoped style for chips rendered inside message bubbles.
5. **Tests**: ActionCard.draft-link.test.js, ChatPanel.guided-chips.test.js.
6. **Verification**: `npm test` green, `npm run build` exit 0.

## Progress
