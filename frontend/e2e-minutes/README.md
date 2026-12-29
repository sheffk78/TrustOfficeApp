# Minutes-template browser harness (Playwright)

Drives a real Chromium against the real local stack to render a minutes template
and assert on the **rendered output** — the text a human has been eyeballing by hand.

Proven on `distribution_to_beneficiaries`. Adding the next template is one fixture + one fill function.

## Why this exists
The "browser test" for each minutes template was a human driving a browser. That pass
found three real defects in one template — a revocable trust labeled "Private Irrevocable
Trust", an empty "Minute Number:", and raw ISO dates in the PDF — and those are exactly
the variation defects a second human pass misses. This harness asserts each of those classes
on every run:

1. **Trust-type label matches the fixture** (wrong-branch-of-conditional class).
2. **No required field renders blank / `None` / `[]` / `undefined`** (unset-field class).
3. **No raw `yyyy-MM-dd` date leaks into prose** (format-inconsistency class).

Plus: every `mandatory` fact from the council spec (`TrustOffice/specs/<template>.json`)
must leave a trace in the record, and the spec's `banned_in_output` phrases must be absent.

## Run it

```bash
cd frontend && npm run test:e2e
# or, from the repo root:
bash frontend/e2e-minutes/run-e2e-minutes.sh
```

The runner brings up the whole local stack itself (and tears down only what it started):

| Component | Default | Notes |
|---|---|---|
| MongoDB | `127.0.0.1:27017` | **Reused if already listening** (db `trustoffice_local_test`). If not, an isolated `mongod` is started on **27027** with its own dbpath under `.stack-state/` — an existing mongod is never touched. |
| Backend | `http://127.0.0.1:8010` | `uvicorn server:app`, DB `trustoffice_local_test`, reuses an already-listening backend. |
| Frontend | `http://localhost:3000` | CRA dev server, started with `REACT_APP_BACKEND_URL=http://127.0.0.1:8010` so the UI cannot reach the production API. Reuses an already-listening server. |

Other `MINUTES_E2E_*` env knobs: `API_PORT`, `WEB_PORT`, `DB_NAME`, `MONGO_PORT`, `TRUST_ID`.

Runtime logs land in `.stack-state/` (`uvicorn.log`, `cra.log`, `mongod.log`); the last rendered
document is saved to `rendered/<template>.txt` and printed in full in the test log.

## Local-only by construction
- `playwright.config.js` **throws at load time** if `MINUTES_E2E_API_URL` or
  `MINUTES_E2E_BASE_URL` is not a loopback host. A remote host fails the run before any browser opens.
- `seed_local_trust.py` refuses a non-loopback `MONGO_URL` and a DB name that doesn't look like a test DB.
- Every URL/db name the stack uses is set explicitly by the runner — nothing falls through to a
  production default. (Note: the app's `api.js` defaults to `https://api.trustoffice.app` if
  `REACT_APP_BACKEND_URL` is unset; the runner always sets it, so this harness never exercises that default.)

## Credentials
None are stored in this directory. The local test account is `jeff@socialize.video`
(local-only, created by `backend/scripts/gate4_seed_local.py`). The password is read **at runtime**
from that seed script by regex and injected via a Playwright worker fixture. It is never printed.

## Layout
```
frontend/e2e-minutes/
├── playwright.config.js          # local-only guard, 1 worker, chromium
├── run-e2e-minutes.sh           # stack lifecycle + run (npm run test:e2e)
├── seed_local_trust.py          # normalize the seeded local trust to the app's own shape (see below)
├── harness.js                   # login / openTemplate / fill helpers / generate + capture
├── fixtures/<template>.json     # form values + expected rendered fragments + banned phrases
├── specs/<template>.spec.js     # assertions on the rendered text
├── .deps/                       # ISOLATED @playwright/test install (recreated by the runner; gitignored)
├── rendered/                    # last rendered document (gitignored)
└── .stack-state/                 # uvicorn/cra/mongod logs + isolated mongo dbpath (gitignored)
```

**Playwright is deliberately NOT installed into `frontend/node_modules`.** Doing so with
`npm install --no-save @playwright/test` still re-resolved the tree: it upgraded
`@radix-ui/react-slot` 1.2.4 → 1.5.6 and pulled in an `@radix-ui/utils` with a different API,
which broke `npm test` (40 suites: `Cannot find module '@radix-ui/utils/aria'`). It lives in
`.deps/` instead and `harness.js` / `playwright.config.js` resolve it from there explicitly.
`frontend/package.json` only gains the `test:e2e` script — no dependency change, lockfiles untouched.

## Route and API calls (as read from the code)
- Route: `/minutes/template/:template_type` → `frontend/src/pages/MinutesTemplateFormPage.js`
  (e.g. `/minutes/template/distribution_to_beneficiaries`).
- On "Generate Preview" the page calls the action layer:
  `POST /api/actions/generate-minutes` (`frontend/src/utils/actions.js` → `backend/action_layer.py`),
  falling back to `POST /api/minutes-templates` (`backend/routers/minutes.py`).
- Form → payload is built by `frontend/src/pages/minutesTemplateForm/templateDataBuilders.js`.

## Adding a template (the whole point)
1. Copy `fixtures/distribution_to_beneficiaries.json` → `fixtures/<template>.json`; set `template_type`,
   form values, `expected_text` fragments and `banned_text`.
2. Add a `fill<Template>(fixture)` method to `harness.js` (labels/placeholders from the form's JSX).
3. Copy the spec, change the fixture/spec paths and the `factTraces` map.
4. `npm run test:e2e -- <template>` (Playwright `--grep` also works).

## Two pre-existing repo issues this harness had to work around (not fixed in tracked files)
1. **`npm start` fails from a clean checkout.** The tracked `package-lock.json` hoists `ajv@6` to the top
   (for eslint) beside `ajv-keywords@5` (needs ajv ^8), so CRA dies with
   `Cannot find module 'ajv/dist/compile/codegen'`. Reproduced from a clean `npm ci` of HEAD.
   The runner installs `ajv@8` under `node_modules/ajv-keywords/node_modules/` (node_modules only;
   verified this does not affect `npm test`, which stays 116/116 suites green).
   Also pre-existing: a clean install needs `npm ci --legacy-peer-deps` because of a
   date-fns 4 / react-day-picker peer conflict.
2. **The seed script's trust is unrenderable by the backend.** `gate4_seed_local.py` stores `trustees`
   as a list of dicts, but `TrustResponse` requires `str | List[str]`, so `/trusts` logs "Skipping
   unrenderable trust" and returns `[]` and the UI bounces to `/onboarding`. It also stores
   `trust_type="revocable"`, a value the app never writes (`POST /trusts` stores the enum value,
   e.g. `revocable_living`). `seed_local_trust.py` normalizes ONLY the harness's local seeded trust to
   the shape the app itself writes. The seed script itself is untouched.

## Verifying the guard
```bash
MINUTES_E2E_BASE_URL=https://trustoffice.app npx playwright test --config e2e-minutes/playwright.config.js
# -> Error: REFUSING TO RUN ... is not loopback
```
