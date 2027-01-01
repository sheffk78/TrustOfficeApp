#!/usr/bin/env bash
# select_unit_tests.sh — compute pytest --ignore args for CI unit runs.
#
# Background (2026-09-19): the backend test tree mixes two kinds of suites:
#   1. Live-API suites that call requests.post/get against BASE_URL derived
#      from REACT_APP_BACKEND_URL — designed for the nightly cron run against
#      a deployed server (conftest.py gates these away from prod hosts).
#   2. True unit suites that run in-process against a local Mongo.
# Running (1) without a server produces ~820 errors + ~190 failures that are
# all MissingSchema noise, drowning real regressions.
#
# This script scans tests/ for live-API markers and emits --ignore args for
# them, so CI runs the rest. Self-maintaining: new live-API suites are picked
# up automatically by their imports/calls, no list to hand-update.
#
# Live-API markers (any one qualifies):
#   - REACT_APP_BACKEND_URL / BACKEND_URL / TEST_BASE_URL env reads
#   - requests.(post|get|put|delete|patch) calls
#   - httpx.(post|get) calls with an http URL
# Exemptions (never ignored):
#   - conftest.py, health_monitor.py, __init__.py
set -uo pipefail
cd "$(dirname "$0")"   # now inside tests/

MARKERS='REACT_APP_BACKEND_URL|BACKEND_URL|TEST_BASE_URL|requests\.(post|get|put|delete|patch)\(|httpx\.(post|get)\(|^from test_[a-z_]+_router import \*|BASE_URL *='

# Isolation-hostile files: they inject sys.modules stubs (e.g. a fake
# "dependencies") at import time that poison every later collection in the
# same process. They must run alone, never in the combined CI unit run.
# Standalone integration scripts: run via __main__ with their OWN mongod/port, 
# no pytest test functions. Module-level Mongo I/O breaks pytest collection
# (2026-09-22 CI: drop_database against 127.0.0.1:27999 aborted the suite).
ISOLATION_HOSTILES='test_cc_normalize.py test_booking_email_endpoints.py test_booking_lead_push.py test_action_layer_integration.py'

args=""
# TA replay dir: mongomock+stub harness, opt-in only (TA_REPLAY=1) — never
# part of the combined CI unit run (own dedicated step, P1.6 will gate it).
args="$args --ignore=tests/replay"

# tests/golden is a real-Mongo E2E suite and MUST be excluded from the unit run
# (2027-01-01). Its conftest.py says so in as many words — "The parent
# tests/conftest.py reads [TO_UNIT_MONGO] at import ... Scope is this pytest
# process only: a caller's shell is never modified, and the unit run never
# loads this file (it passes --ignore=tests/golden)" — but this selector never
# emitted that flag, so the contract was unenforced.
#
# The consequence was not a subtle flake. tests/golden/conftest.py deliberately
# RESTORES the real Motor client class to undo the unit suite's shared mongomock.
# tests/conftest.py's pytest_collectreport guard then sees
# `AsyncIOMotorClient is not UNIT_MOCK_CLIENT_CLASS` and calls pytest.exit(3)
# mid-collection. Backend CI therefore aborted before running a single test on
# every push since TO_UNIT_MONGO=1 was set (3d12dd0e, 2026-12-21). The guard's
# message blamed test_admin_customers_status_filter.py only because that file
# sorts first among the 48 suites that re-patch the client; the real divergence
# is tests/golden, measured with a read-only collection probe 2027-01-01.
#
# If a suite needs real Mongo it gets its own step (as tests/golden should:
# `cd tests/golden && pytest .` against a live mongod), never the unit run.
args="$args --ignore=tests/golden"

for f in test_*.py; do
  # Isolation-hostile check first (by name)
  skip=0
  for h in $ISOLATION_HOSTILES; do
    [ "$f" = "$h" ] && skip=1
  done
  [ "$skip" = "1" ] && { args="$args --ignore=tests/$f"; continue; }
  if grep -qE "$MARKERS" "$f" 2>/dev/null; then
    args="$args --ignore=tests/$f"
  fi
done

echo "$args"