#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
E2E_DIR="${ROOT}/e2e"
PID_DIR="${E2E_DIR}/.pids"
MONGO_DATA="${E2E_DIR}/.mongodb-data"
MONGO_LOG="${E2E_DIR}/.mongodb-log"
MONGO_PIDFILE="${E2E_DIR}/.mongodb.pid"
UVICORN_PIDFILE="${PID_DIR}/uvicorn.pid"
UVICORN_LOG="${PID_DIR}/uvicorn.log"
DB_NAME="trustoffice_golden_e2e"
MONGO_URL="mongodb://127.0.0.1:27018"
API_URL="http://127.0.0.1:8017"
BASE_URL="http://localhost:3001"

mkdir -p "${PID_DIR}" "${MONGO_DATA}"

cleanup() {
  echo "[teardown] stopping services..."
  if [[ -f "${UVICORN_PIDFILE}" ]]; then
    local pid; pid="$(cat "${UVICORN_PIDFILE}" 2>/dev/null || true)"
    if [[ -n "${pid}" ]]; then
      kill "${pid}" 2>/dev/null || true
      wait "${pid}" 2>/dev/null || true
    fi
    rm -f "${UVICORN_PIDFILE}"
  fi
  if [[ -f "${MONGO_PIDFILE}" ]]; then
    local pid; pid="$(cat "${MONGO_PIDFILE}" 2>/dev/null || true)"
    if [[ -n "${pid}" ]]; then
      kill "${pid}" 2>/dev/null || true
      wait "${pid}" 2>/dev/null || true
    fi
    rm -f "${MONGO_PIDFILE}"
  fi
  # Defensive pgrep cleanup for stale 27018/8017
  pgrep -f 'mongod.*--port 27018' | while read -r pid; do kill "${pid}" 2>/dev/null || true; done || true
  pgrep -f 'port 8017' | while read -r pid; do kill "${pid}" 2>/dev/null || true; done || true
  echo "[teardown] done"
}
trap cleanup EXIT

# Kill any stale pidfiles
for f in "${UVICORN_PIDFILE}" "${MONGO_PIDFILE}"; do
  if [[ -f "${f}" ]]; then
    pid="$(cat "${f}" 2>/dev/null || true)"
    [[ -n "${pid}" ]] && kill "${pid}" 2>/dev/null || true
    rm -f "${f}"
  fi
done

# Start mongod on 27018
if ! pgrep -f 'mongod.*--port 27018' >/dev/null 2>&1; then
  echo "[mongod] starting on 27018..."
  /opt/homebrew/bin/mongod \
    --dbpath "${MONGO_DATA}" \
    --port 27018 \
    --bind_ip 127.0.0.1 \
    --fork \
    --logpath "${MONGO_LOG}" \
    --pidfilepath "${MONGO_PIDFILE}"
  echo "[mongod] pid $(cat "${MONGO_PIDFILE}")"
fi

# Wipe e2e database
echo "[mongo] dropping ${DB_NAME}..."
/opt/homebrew/bin/mongosh "${MONGO_URL}/${DB_NAME}" --eval 'db.dropDatabase()' --quiet || true

# Start uvicorn
BACKEND_DIR="${ROOT}/backend"
PYTHON="/Users/socializerender/Projects/TrustOfficeApp/backend/.venv/bin/python"
echo "[uvicorn] starting on 8017..."
nohup env \
  -u PYTHONPATH \
  -u VIRTUAL_ENV \
  -u CONDA_PREFIX \
  MONGO_URL="${MONGO_URL}" \
  DB_NAME="${DB_NAME}" \
  CORS_ORIGINS="http://localhost:3001,http://127.0.0.1:3001" \
  JWT_SECRET="golden-e2e-local-only-secret-not-for-prod" \
  FRONTEND_URL="${BASE_URL}" \
  RATE_LIMIT_DISABLED="1" \
  STRIPE_SECRET_KEY="sk_test_placeholder_not_real" \
  ADMIN_API_KEY="e2e-admin-key" \
  EXTERNAL_API_KEY="e2e-external-key" \
  INTERNAL_API_KEY="e2e-internal-key" \
  "${PYTHON}" -m uvicorn server:app \
  --host 127.0.0.1 \
  --port 8017 \
  --app-dir "${BACKEND_DIR}" \
  > "${UVICORN_LOG}" 2>&1 &
UVICORN_PID=$!
echo "${UVICORN_PID}" > "${UVICORN_PIDFILE}"

# Poll health for up to 90s
echo "[health] polling ${API_URL}/api/health..."
for i in $(seq 1 90); do
  if curl -fs "${API_URL}/api/health" >/dev/null 2>&1; then
    echo "[health] ready"
    break
  fi
  if [[ $i -eq 90 ]]; then
    echo "[health] backend failed to become ready" >&2
    tail -50 "${UVICORN_LOG}" >&2 || true
    exit 1
  fi
  sleep 1
done

# Ensure Playwright deps (fresh checkout has no e2e/node_modules)
if [[ ! -x "${E2E_DIR}/node_modules/.bin/playwright" && ! -d "${E2E_DIR}/node_modules/@playwright" ]]; then
  echo "[deps] installing e2e deps..."
  npm install --prefix "${E2E_DIR}" --no-fund --no-audit 2>&1 | tail -2
fi

# Run Playwright with 10-min guard (|| capture so set -e doesn't skip the summary)
echo "[playwright] running suite..."
cd "${E2E_DIR}"
PW_EXIT=0
timeout 600 npx playwright test || PW_EXIT=$?

if [[ -f "${E2E_DIR}/results/e2e-summary.json" ]]; then
  echo "[summary]"
  cat "${E2E_DIR}/results/e2e-summary.json"
fi

exit ${PW_EXIT}
