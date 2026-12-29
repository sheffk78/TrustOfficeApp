#!/usr/bin/env bash
# Minutes-template browser harness — local stack runner.
#
# Brings up (or reuses) a LOCAL-ONLY stack and runs the Playwright suite:
#   - MongoDB on 127.0.0.1:27017 if already listening; otherwise an isolated
#     mongod on 27027 with its own dbpath (never touches an existing mongod).
#   - Backend: uvicorn server:app on 127.0.0.1:8010 (DB trustoffice_local_test).
#   - Frontend: CRA dev server on 3000, REACT_APP_BACKEND_URL pinned to the
#     loopback backend so nothing can reach the production API by default.
#   - Seeds the local test account/trust via backend/scripts/gate4_seed_local.py.
#   - Runs Playwright; tears down only the processes IT started.
#
# Usage:  bash frontend/e2e-minutes/run-e2e-minutes.sh   (or: cd frontend && npm run test:e2e)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRONTEND="$(cd "${HERE}/.." && pwd)"
ROOT="$(cd "${FRONTEND}/.." && pwd)"
BACKEND="${ROOT}/backend"
PY="${BACKEND}/.venv/bin/python"

API_PORT="${MINUTES_E2E_API_PORT:-8010}"
WEB_PORT="${MINUTES_E2E_WEB_PORT:-3000}"
DB_NAME="${MINUTES_E2E_DB_NAME:-trustoffice_local_test}"
ISOLATED_MONGO_PORT="${MINUTES_E2E_MONGO_PORT:-27027}"
STATE_DIR="${HERE}/.stack-state"

API_URL="http://127.0.0.1:${API_PORT}"
BASE_URL="http://localhost:${WEB_PORT}"

MONGO_URL=""
MONGO_PID=""
UVICORN_PID=""
CRA_PID=""
STARTED_MONGO=0
STARTED_UVICORN=0
STARTED_CRA=0

mkdir -p "${STATE_DIR}"

log() { echo "[minutes-e2e] $*"; }

cleanup() {
  echo "[minutes-e2e] tearing down (only processes this script started)..."
  [[ -n "${CRA_PID}" ]] && kill "${CRA_PID}" 2>/dev/null || true
  [[ -n "${UVICORN_PID}" ]] && kill "${UVICORN_PID}" 2>/dev/null || true
  if [[ "${STARTED_MONGO}" == "1" && -n "${MONGO_PID}" ]]; then
    /opt/homebrew/bin/mongosh "mongodb://127.0.0.1:${ISOLATED_MONGO_PORT}/admin" --quiet --eval 'db.shutdownServer()' >/dev/null 2>&1 || kill "${MONGO_PID}" 2>/dev/null || true
  fi
  sleep 1
  # Reap the CRA process tree (npm start spawns react-scripts + webpack children).
  if [[ -n "${CRA_PID}" ]]; then
    pkill -TERM -P "${CRA_PID}" 2>/dev/null || true
    kill -TERM -- "-${CRA_PID}" 2>/dev/null || true
  fi
  # And anything still holding the web port that we started (best effort, port-scoped).
  if [[ "${STARTED_CRA}" == "1" ]]; then
    local holder
    holder="$(lsof -nP -tiTCP:"${WEB_PORT}" -sTCP:LISTEN 2>/dev/null | head -1 || true)"
    if [[ -n "${holder}" ]]; then kill "${holder}" 2>/dev/null || true; fi
  fi
  echo "[minutes-e2e] teardown complete"
}
trap cleanup EXIT

# ── 1. MongoDB ─────────────────────────────────────────────────────────────
if lsof -nP -iTCP:27017 -sTCP:LISTEN >/dev/null 2>&1; then
  log "mongo already listening on 27017 — reusing it (db: ${DB_NAME})"
  MONGO_URL="mongodb://127.0.0.1:27017"
else
  log "mongo not running on 27017 — starting ISOLATED mongod on ${ISOLATED_MONGO_PORT}"
  MONGO_DATA="${STATE_DIR}/mongo-data"
  mkdir -p "${MONGO_DATA}"
  /opt/homebrew/bin/mongod \
    --dbpath "${MONGO_DATA}" \
    --port "${ISOLATED_MONGO_PORT}" \
    --bind_ip 127.0.0.1 \
    --fork \
    --logpath "${STATE_DIR}/mongod.log" \
    --pidfilepath "${STATE_DIR}/mongod.pid"
  MONGO_PID="$(cat "${STATE_DIR}/mongod.pid")"
  STARTED_MONGO=1
  MONGO_URL="mongodb://127.0.0.1:${ISOLATED_MONGO_PORT}"
fi

# ── 2. Backend ─────────────────────────────────────────────────────────────
if lsof -nP -iTCP:"${API_PORT}" -sTCP:LISTEN >/dev/null 2>&1; then
  log "port ${API_PORT} already listening — reusing existing backend"
  curl -fs "${API_URL}/api/health" >/dev/null || { log "ERROR: ${API_URL}/api/health not ok"; exit 1; }
else
  log "starting backend on ${API_PORT} (db ${DB_NAME})"
  env -u PYTHONPATH -u VIRTUAL_ENV -u CONDA_PREFIX \
    MONGO_URL="${MONGO_URL}" \
    DB_NAME="${DB_NAME}" \
    CORS_ORIGINS="http://localhost:${WEB_PORT},http://127.0.0.1:${WEB_PORT}" \
    JWT_SECRET="minutes-e2e-local-only-secret-not-for-prod" \
    FRONTEND_URL="${BASE_URL}" \
    RATE_LIMIT_DISABLED="1" \
    "${PY}" -m uvicorn server:app --host 127.0.0.1 --port "${API_PORT}" --app-dir "${BACKEND}" \
    > "${STATE_DIR}/uvicorn.log" 2>&1 &
  UVICORN_PID=$!
  STARTED_UVICORN=1
  for i in $(seq 1 90); do
    if curl -fs "${API_URL}/api/health" >/dev/null 2>&1; then log "backend ready"; break; fi
    if [[ $i -eq 90 ]]; then log "backend failed to start"; tail -40 "${STATE_DIR}/uvicorn.log"; exit 1; fi
    sleep 1
  done
fi

# ── 3. Seed local test account + trust (idempotent upsert) ─────────────────
log "seeding local test account/trust into ${DB_NAME}"
env -u PYTHONPATH -u VIRTUAL_ENV -u CONDA_PREFIX \
  MONGO_URL="${MONGO_URL}" DB_NAME="${DB_NAME}" \
  "${PY}" "${BACKEND}/scripts/gate4_seed_local.py"
# Normalize the seeded local trust to the shape the app itself writes
# (trustees as names, trust_type as the enum value) — see seed_local_trust.py.
env -u PYTHONPATH -u VIRTUAL_ENV -u CONDA_PREFIX \
  MONGO_URL="${MONGO_URL}" DB_NAME="${DB_NAME}" \
  "${PY}" "${HERE}/seed_local_trust.py"

# ── 4. Frontend dev server (CRA) ───────────────────────────────────────────
# Pre-existing repo issue (not caused by this harness): the tracked lockfile
# hoists ajv-keywords@5 (needs ajv ^8) to the top level beside ajv@6 (hoisted for
# eslint), so `npm start` dies with "Cannot find module 'ajv/dist/compile/codegen'".
# Verified from a clean `npm ci` of HEAD. Fix is local to node_modules and
# touches no tracked file: give ajv-keywords its own ajv@8 to resolve against.
ensure_cra_ajv() {
  local kw="${FRONTEND}/node_modules/ajv-keywords"
  local nested="${kw}/node_modules/ajv"
  if [[ -d "${kw}" && ! -d "${nested}/dist/compile/codegen" ]]; then
    log " CRA ajv hoisting bug: installing ajv@8 under ajv-keywords/node_modules (node_modules only)"
    mkdir -p "${kw}/node_modules"
    npm install --prefix "${kw}" --no-save --package-lock=false --no-fund --no-audit ajv@8 >/dev/null 2>&1 \
      || log " WARN: could not nest ajv@8; CRA may fail to start"
  fi
}
ensure_cra_ajv

if lsof -nP -iTCP:"${WEB_PORT}" -sTCP:LISTEN >/dev/null 2>&1; then
  log "port ${WEB_PORT} already listening — reusing existing frontend"
else
  log "starting CRA dev server on ${WEB_PORT} (backend pinned to ${API_URL})"
  BROWSER=none REACT_APP_BACKEND_URL="${API_URL}" PORT="${WEB_PORT}" \
    npm start --prefix "${FRONTEND}" > "${STATE_DIR}/cra.log" 2>&1 &
  CRA_PID=$!
  STARTED_CRA=1
  for i in $(seq 1 240); do
    if curl -fs "${BASE_URL}" >/dev/null 2>&1; then log "frontend ready"; break; fi
    if [[ $i -eq 240 ]]; then log "frontend failed to start"; tail -40 "${STATE_DIR}/cra.log"; exit 1; fi
    sleep 1
  done
  # CRA compiles lazily; give the first page load room to finish bundling.
  sleep 5
fi

# ── 5. Playwright deps (ISOLATED — never installed into frontend/) ──────────
# Installing @playwright/test into frontend/node_modules re-resolves the tree
# (it upgraded @radix-ui packages and broke `npm test`: 40 suites). So it lives
# in e2e-minutes/.deps/ and the harness resolves it from there explicitly.
PW_BIN="${HERE}/.deps/node_modules/.bin/playwright"
if [[ ! -x "${PW_BIN}" ]]; then
  log "installing @playwright/test into isolated ${HERE}/.deps (frontend/node_modules untouched)"
  npm install --prefix "${HERE}/.deps" --no-fund --no-audit --no-package-lock @playwright/test
fi
if [[ ! -d "${HOME}/Library/Caches/ms-playwright" ]]; then
  log "installing chromium browser binary"
  node "${HERE}/.deps/node_modules/@playwright/test/cli.js" install chromium
fi

# ── 6. Run ─────────────────────────────────────────────────────────────────
log "running Playwright suite against ${BASE_URL} (api ${API_URL})"
cd "${FRONTEND}"
MINUTES_E2E_API_URL="${API_URL}" MINUTES_E2E_BASE_URL="${BASE_URL}" \
  node "${HERE}/.deps/node_modules/@playwright/test/cli.js" test --config e2e-minutes/playwright.config.js
