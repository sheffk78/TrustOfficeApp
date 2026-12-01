#!/usr/bin/env bash
# pre-push-darkmode.sh — cheap static gate for dark-mode UI consistency.
# This script is intentionally dependency-light: it runs the same Node scan
# used in `npm run lint` (Node stdlib only — Railway's build image has no
# python3). It does NOT run the Playwright axe-core suite because that
# requires browsers and extra node deps; run `npm run test:dark` separately
# once those are installed.
#
# Usage as a git pre-push hook:
#   cp frontend/scripts/pre-push-darkmode.sh .git/hooks/pre-push
#   chmod +x .git/hooks/pre-push
#
set -euo pipefail

FRONTEND_DIR="$(cd "$(dirname "$0")/.." && pwd)"

cd "$FRONTEND_DIR"
echo "[pre-push] running UI consistency static scan..."
node scripts/ui-consistency-scan.js
echo "[pre-push] UI consistency scan passed."
