#!/usr/bin/env bash
# run_unit_default.sh — the DEFAULT CI path: TO_UNIT_MONGO unset, combined run.
#
# Same selection and argv splitting as run_unit_isolated.sh, but with the
# opt-in isolation mode OFF. This is what CI actually runs, so it answers the
# question "is this failure real in CI, or an artifact of my flag-on runs?"
# Portable to bash 3.2 (macOS default): no mapfile/readarray.
set -uo pipefail
cd "$(dirname "$0")" || exit 1

ARGS=()
while IFS= read -r tok; do
  [ -n "$tok" ] && ARGS+=("$tok")
done < <(bash tests/select_unit_tests.sh | tr ' ' '\n')

echo "ignore-arg count: ${#ARGS[@]}"

exec env -u TO_UNIT_MONGO ./.venv/bin/python -m pytest tests/ "${ARGS[@]}" \
  --ignore=tests/golden -q --tb=line -p no:randomly "$@"
