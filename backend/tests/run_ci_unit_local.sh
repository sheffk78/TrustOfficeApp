#!/bin/bash
# Reproduce the exact backend CI unit run locally.
# Mirrors .github/workflows/backend-tests.yml: the selector script builds the
# --ignore list, TO_UNIT_MONGO=1 turns on the shared mongomock.
set -uo pipefail
# Lives in tests/ but must run from backend/ (both the selector script and
# pytest resolve paths relative to backend/), so cd to the parent.
HERE="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$(dirname "$HERE")"
cd "$BACKEND" || exit 1
ARGS=$(bash tests/select_unit_tests.sh)
echo "SELECTOR_ARGS_COUNT=$(echo "$ARGS" | wc -w | tr -d ' ')"
echo "GOLDEN_IGNORED=$(echo "$ARGS" | tr ' ' '\n' | grep -c 'tests/golden')"
START=$(date +%s)
TO_UNIT_MONGO=1 \
MONGO_URL="mongodb://localhost:27017" \
DB_NAME="test_database" \
JWT_SECRET="ci-only-not-a-real-secret" \
CORS_ORIGINS="https://app.trustoffice.app" \
  ./.venv/bin/python -m pytest tests/ $ARGS -q -p no:cacheprovider
RC=$?
echo "PYTEST_EXIT=$RC"
echo "DURATION=$(( $(date +%s) - START ))s"
exit $RC
