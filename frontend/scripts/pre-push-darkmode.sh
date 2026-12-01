#!/usr/bin/env bash
# pre-push-darkmode.sh — cheap static gate for dark-mode UI consistency.
# Runs the Node ui-consistency scan (same one wired into `npm run lint`,
# so Railway build failures catch violations too — this hook catches them
# one step earlier, at push time).
#
# Fail-safe design: if the scan file doesn't exist in THIS checkout/worktree
# (branch predates the gate), the hook exits 0 with a notice instead of
# blocking parallel-lane pushes. Any branch that includes the gate gets it.
#
# Install (repo-level, shared by all worktrees):
#   cp frontend/scripts/pre-push-darkmode.sh .git/hooks/pre-push
#   chmod +x .git/hooks/pre-push
#
# The Playwright + axe-core browser suite is NOT run here — it needs browser
# binaries (~150 MB) and minutes; humans disable slow hooks. Run it opt-in:
#   npm run test:dark
set -euo pipefail

FRONTEND_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCAN="$FRONTEND_DIR/scripts/ui-consistency-scan.js"

if [ ! -f "$SCAN" ]; then
  echo "[pre-push] ui-consistency gate not present in this branch — skipping (notice only)."
  exit 0
fi

command -v node >/dev/null 2>&1 || { echo "[pre-push] node not found — skipping gate."; exit 0; }

cd "$FRONTEND_DIR"
echo "[pre-push] running UI consistency static scan..."
node scripts/ui-consistency-scan.js
echo "[pre-push] UI consistency scan passed."
