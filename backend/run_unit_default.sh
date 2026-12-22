#!/usr/bin/env bash
# run_unit_default.sh — the PRE-FIX baseline: TO_UNIT_MONGO unset, combined run.
#
# NOT what CI runs. Corrected 2026-12-22: this header used to claim "the DEFAULT
# CI path ... TO_UNIT_MONGO which CI also leaves unset", but
# .github/workflows/backend-tests.yml:74 sets TO_UNIT_MONGO: "1". CI runs the
# ISOLATED mode (run_unit_isolated.sh). This script exists only as the
# comparison arm -- flag-off reproduces the 391-error cascade so you can prove
# the isolation mode is what removes it. Do not read a 391-error result from
# here as a CI failure or a product regression; it is the control, not the test.
#
# ENV mirrors .github/workflows/backend-tests.yml (JWT_SECRET, CORS_ORIGINS,
# MONGO_URL, DB_NAME) with TO_UNIT_MONGO explicitly unset. The two
# secrets-named vars are import-time hard requirements, not production values.
# Portable to bash 3.2 (macOS default): no mapfile/readarray.
set -uo pipefail
cd "$(dirname "$0")" || exit 1

ARGS=()
while IFS= read -r tok; do
  [ -n "$tok" ] && ARGS+=("$tok")
done < <(bash tests/select_unit_tests.sh | tr ' ' '\n')

echo "ignore-arg count: ${#ARGS[@]}"

exec env -u TO_UNIT_MONGO \
  MONGO_URL="${MONGO_URL:-mongodb://localhost:27017}" \
  DB_NAME="${DB_NAME:-test_database}" \
  JWT_SECRET="${JWT_SECRET:-ci-only-not-a-real-secret}" \
  CORS_ORIGINS="${CORS_ORIGINS:-https://app.trustoffice.app}" \
  ./.venv/bin/python -m pytest tests/ "${ARGS[@]}" \
  --ignore=tests/golden -q --tb=line -p no:randomly "$@"
