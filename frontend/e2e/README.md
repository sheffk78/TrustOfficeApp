# Dark-mode contrast suite (Playwright + axe-core)

Catches "text invisible in dark mode" regressions automatically — the bug class
from 2026-10-01 and 2026-12-01 (navy `#010079` text on dark surfaces).

**How it works:** forces dark theme via the app's own mechanism
(`localStorage['trustoffice-theme']='dark'` + dark `prefers-color-scheme`) before
the app loads, then runs axe-core's `color-contrast` rule per route and fails on
any serious/critical violation. Saves paired screenshots for visual review.

## Run

```bash
npm run test:dark
# → public routes (/login, /register, /forgot-password, /) against PROD

BASE_URL=http://localhost:3000 npm run test:dark      # scan a local build
E2E_EMAIL=you@x.com E2E_PASSWORD=... npm run test:dark # + logged-in routes
```

First run installs e2e deps + chromium automatically (~150 MB, one-time).

## Logged-in routes

The 12 logged-in routes (dashboard, distributions, minutes, trust-assistant, …)
only run when test-account credentials are provided via `E2E_EMAIL` /
`E2E_PASSWORD` env vars (or an existing `E2E_STORAGE_STATE` JSON). Auth uses
storageState injection — credentials are never typed into the DOM. Without
creds those routes are skipped, deliberately: no test account exists yet.
When a QA account exists, put creds in `frontend/e2e/.env.local` (gitignored)
as `E2E_EMAIL=` / `E2E_PASSWORD=`.

## Design notes

- Deps live in `frontend/e2e/package.json` — NOT the app `package.json`.
  Railway's build image must stay Node-only (no python3) and must never
  download browser binaries; keeping e2e self-contained guarantees both.
- Threshold: axe-core "serious" + "critical" `color-contrast` = fail. Minor
  contrast warnings surface in the JSON report (`e2e/test-results.json`).
- Pre-push gate (static half): `frontend/scripts/pre-push-darkmode.sh` —
  install with `cp frontend/scripts/pre-push-darkmode.sh .git/hooks/pre-push`.
  It runs the Node ui-consistency scan (seconds); the full browser suite is
  opt-in here since a push-hook that eats minutes gets disabled by humans.
- Nightly candidate: wire `npm run test:dark` into CI on a schedule once the
  suite has proven stable for a few weeks locally.

## Files

- `e2e/playwright.config.js` — single config; `public-dark` project always
  runs, `logged-in-dark` project activates only with creds/state present.
- `e2e/public-dark.spec.js` — logged-out routes.
- `e2e/logged-in-dark.spec.js` — the 12 logged-in routes.
- `e2e/package.json` — suite deps (`@playwright/test`, `@axe-core/playwright`).
- `scripts/run-dark-tests.sh` — the `npm run test:dark` driver.
