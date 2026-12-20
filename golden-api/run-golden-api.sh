#!/usr/bin/env bash
set -euo pipefail

# PYTHONPATH-strip guard (mirrors trustoffice-health-monitor-beat.py 2026-12-08):
# session envs sometimes inject a foreign interpreter's site-packages (e.g. Hermes
# python3.14) via PYTHONPATH, which shadows the venv and breaks pydantic imports.
unset PYTHONPATH PYTHONHOME
export PYTHONDONTWRITEBYTECODE=1

# Golden-path API E2E runner — Lane B (path derives from this script's location
# so the suite runs from any checkout/worktree it was merged into)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKTREE="$(cd "${SCRIPT_DIR}/.." && pwd)"
DBPATH="$WORKTREE/golden-api/.mongodb-data"
LOGPATH="$WORKTREE/golden-api/mongod.log"
PIDFILE="$WORKTREE/golden-api/mongod.pid"
RESULTSDIR="$WORKTREE/golden-api/results"
MONGO_PORT=27018
DB_NAME="trustoffice_golden_e2e"

# Env defaults — must match the conftest env + runtime needs
export MONGO_URL="mongodb://127.0.0.1:${MONGO_PORT}/${DB_NAME}"
export DB_NAME="$DB_NAME"
export JWT_SECRET="golden-e2e-local-only-secret-not-for-prod"
export CORS_ORIGINS="http://localhost:3001"
export STRIPE_SECRET_KEY="sk_test_placeholder_not_real"
export FRONTEND_URL="http://localhost:3001"
export GOOGLE_CLIENT_ID="placeholder"
export GOOGLE_CLIENT_SECRET="placeholder"
export TRUSTOFFICE_LEADS_SERVICE_KEY="golden-leads-key"
export ADMIN_API_KEY="e2e-admin-key"
export EXTERNAL_API_KEY="e2e-external-key"
export RATE_LIMIT_DISABLED="1"

for _price_env in STRIPE_TRUSTEE_MONTHLY_PRICE_ID STRIPE_TRUSTEE_ANNUAL_PRICE_ID \
    STRIPE_ESTATE_MONTHLY_PRICE_ID STRIPE_ESTATE_ANNUAL_PRICE_ID \
    STRIPE_ADVISOR_MONTHLY_PRICE_ID STRIPE_ADVISOR_ANNUAL_PRICE_ID \
    STRIPE_WINGPOINT_MONTHLY_PRICE_ID STRIPE_WINGPOINT_ANNUAL_PRICE_ID \
    STRIPE_WPTRUSTEE_MONTHLY_PRICE_ID STRIPE_WPTRUSTEE_ANNUAL_PRICE_ID \
    STRIPE_MONTHLY_PRICE_ID STRIPE_ANNUAL_PRICE_ID; do
    export "$_price_env"="price_test_placeholder"
done

cd "$WORKTREE"

mkdir -p "$DBPATH" "$RESULTSDIR"

# If port 27018 is already in use, fail loudly (per parent instructions it should be free).
if lsof -iTCP:${MONGO_PORT} -sTCP:LISTEN > /dev/null 2>&1 || nc -z 127.0.0.1 ${MONGO_PORT} > /dev/null 2>&1; then
    echo "ERROR: MongoDB port ${MONGO_PORT} is already in use" >&2
    exit 2
fi

# Start isolated mongod.
#
# 2026-12-20: this used `--fork`, which MongoDB REMOVED for macOS as of 8.x
# (8.3.4 here). mongod exited with "Server fork+exec via --fork ... is
# incompatible with macOS", `set -e` aborted the script, and the gate reported a
# generic API-contract failure — so the gate could never pass, and a green gate
# proved nothing. Start it in the background instead and track the PID ourselves.
#
# Also: the cached data dir is disposable (the DB is dropped below anyway), and a
# stale one written by an older mongod will not start. So if mongod dies during
# startup, move the dir aside and retry once with a clean one rather than
# leaving the gate permanently wedged on a corrupt cache.
_start_mongod() {
    /opt/homebrew/bin/mongod --dbpath "$DBPATH" --port "$MONGO_PORT" \
        --bind_ip 127.0.0.1 --logpath "$LOGPATH" >/dev/null 2>&1 &
    echo $! > "$PIDFILE"
    for _i in {1..30}; do
        if /opt/homebrew/bin/mongosh --quiet --port "$MONGO_PORT" \
            --eval 'db.runCommand({ping:1}).ok' >/dev/null 2>&1; then
            return 0
        fi
        kill -0 "$(cat "$PIDFILE")" 2>/dev/null || return 1   # died during startup
        sleep 0.5
    done
    return 1
}

if ! _start_mongod; then
    echo "mongod failed to start on port ${MONGO_PORT}; resetting disposable data dir" >&2
    kill "$(cat "$PIDFILE")" 2>/dev/null || true
    rm -f "$PIDFILE"
    # Keep ONE stale copy for postmortem, then delete it — the earlier version
    # moved the dir aside and never removed it, so every failed start leaked a
    # full ~6MB mongo data dir into the working tree as untracked clutter.
    rm -rf "${DBPATH}".stale.* 2>/dev/null || true
    mv "$DBPATH" "${DBPATH}.stale.$(date +%s)" 2>/dev/null || true
    mkdir -p "$DBPATH"
    if ! _start_mongod; then
        echo "ERROR: mongod still will not start; see $LOGPATH" >&2
        exit 4
    fi
fi

_cleanup() {
    if [ -f "$PIDFILE" ]; then
        kill "$(cat "$PIDFILE")" 2>/dev/null || true
        rm -f "$PIDFILE"
    fi
}
trap _cleanup EXIT INT TERM

# Wipe the golden DB before running
/opt/homebrew/bin/mongosh --quiet --port "$MONGO_PORT" --eval 'db.dropDatabase()' "${MONGO_URL}" >/dev/null 2>&1 || true

SUMMARY="$RESULTSDIR/golden-api-summary.json"
PYTEST_EXIT=0
# Python: prefer THIS worktree's backend venv; fall back to the original checkout.
if [ -x "$WORKTREE/backend/.venv/bin/python" ]; then
    PY="$WORKTREE/backend/.venv/bin/python"
elif [ -x "/Users/socializerender/Projects/TrustOfficeApp/backend/.venv/bin/python" ]; then
    PY="/Users/socializerender/Projects/TrustOfficeApp/backend/.venv/bin/python"
else
    echo "ERROR: no backend/.venv/bin/python found (worktree or original checkout)" >&2
    exit 3
fi

# Run only the golden suite with an 8-minute timeout and generate JSON summary
"$PY" -m pytest backend/tests/golden -m golden -q --tb=short \
    --timeout=480 \
    --json-report --json-report-file="$SUMMARY" \
    || PYTEST_EXIT=$?

# If pytest-json-report is not installed, fall back to a manual summary
if [ ! -f "$SUMMARY" ]; then
    "$PY" -m pytest backend/tests/golden -m golden -q --tb=short --timeout=480 > "$RESULTSDIR/pytest-output.txt" 2>&1 || PYTEST_EXIT=$?
    "$PY" - <<PY
import re, json, os, sys
path = os.path.join("$RESULTSDIR", "pytest-output.txt")
with open(path) as f:
    text = f.read()
# Try full pytest summary line
m = re.search(
    r"(\d+) passed(?:, (\d+) failed)?(?:, (\d+) error(?:ed)?)?(?:, (\d+) skipped)? in [\d.]+s",
    text,
)
passed = int(m.group(1)) if m and m.group(1) else 0
failed = int(m.group(2)) if m and m.group(2) else 0
errors = int(m.group(3)) if m and m.group(3) else 0
skipped = int(m.group(4)) if m and m.group(4) else 0
total = passed + failed + errors + skipped
summary = {
    "passed": passed,
    "failed": failed,
    "errors": errors,
    "skipped": skipped,
    "total": total,
    "failures": []
}
out = os.path.join("$RESULTSDIR", "golden-api-summary.json")
with open(out, "w") as f:
    json.dump(summary, f, indent=2)
PY
fi

# Ensure summary has failures list if pytest-json-report wrote the file
"$PY" - <<PY
import json, os
path = os.path.join("$RESULTSDIR", "golden-api-summary.json")
if os.path.exists(path):
    with open(path) as f:
        summary = json.load(f)
    summary.setdefault("failures", [])
    with open(path, "w") as f:
        json.dump(summary, f, indent=2)
PY

exit "$PYTEST_EXIT"
