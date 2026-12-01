#!/usr/bin/env bash
# pre-push-darkmode.sh — cheap static gate for dark-mode UI consistency.
# This script is intentionally dependency-light: it runs the same Python scan
# used in `npm run lint`. It does NOT run the Playwright axe-core suite
# because that requires browsers and node deps; run `npm run test:dark`
# separately once those are installed.
#
# Usage as a git pre-push hook:
#   cp frontend/scripts/pre-push-darkmode.sh .git/hooks/pre-push
#   chmod +x .git/hooks/pre-push
#
set -euo pipefail

FRONTEND_DIR="$(cd "$(dirname "$0")/.." && pwd)"

cd "$FRONTEND_DIR"
echo "[pre-push] running UI consistency static scan..."
python3 scripts/ui-consistency-scan.py
echo "[pre-push] UI consistency scan passed."
