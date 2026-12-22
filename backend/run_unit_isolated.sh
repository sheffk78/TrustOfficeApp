#!/usr/bin/env bash
# run_unit_isolated.sh — reproduce the TO_UNIT_MONGO=1 unit run with correct arg splitting.
#
# Why this exists: on 2026-12-21 the combined run was reported as "0 errors, 36 failed"
# in one place and "145 failed" in another. Both attempts to re-measure with
# `pytest tests/ $IGN` failed with `no tests ran` / `file or directory not found`
# because a multi-token $IGN string collapsed into a single argv entry. Arrays make
# the split explicit and wrapper-independent.
#
# Portable to bash 3.2 (macOS default): no mapfile/readarray.
#
# ENV mirrors .github/workflows/backend-tests.yml (JWT_SECRET, CORS_ORIGINS,
# MONGO_URL, DB_NAME). JWT_SECRET and CORS_ORIGINS are hard requirements at
# import time — dependencies.py:22 raises without JWT_SECRET and the CORS guard
# raises without CORS_ORIGINS — so without them whole modules fail to collect,
# which reads as product failures when it is only a local env gap. Values are
# the CI dummies, never real secrets.
set -uo pipefail
cd "$(dirname "$0")" || exit 1

ARGS=()
while IFS= read -r tok; do
  [ -n "$tok" ] && ARGS+=("$tok")
done < <(bash tests/select_unit_tests.sh | tr ' ' '\n')

echo "ignore-arg count: ${#ARGS[@]}"

exec env \
  TO_UNIT_MONGO=1 \
  MONGO_URL="${MONGO_URL:-mongodb://localhost:27017}" \
  DB_NAME="${DB_NAME:-test_database}" \
  JWT_SECRET="${JWT_SECRET:-ci-only-not-a-real-secret}" \
  CORS_ORIGINS="${CORS_ORIGINS:-https://app.trustoffice.app}" \
  ./.venv/bin/python -m pytest tests/ "${ARGS[@]}" \
  --ignore=tests/golden -q --tb=line -p no:randomly "$@"
