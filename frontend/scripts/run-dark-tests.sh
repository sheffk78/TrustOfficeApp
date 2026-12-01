#!/usr/bin/env bash
# run-dark-tests.sh — driver for the dark-mode Playwright suite (repo root).
# One-time setup is automatic: installs e2e deps + chromium on first run.
#   npm run test:dark                     → public routes (always available)
#   E2E_EMAIL=... E2E_PASSWORD=... npm run test:dark   → + logged-in routes
#   BASE_URL=http://localhost:3000 npm run test:dark   → scan a local build
#
# Playwright + axe-core live in frontend/e2e (own package.json) so the app
# build stays lean — the Railway build image has no python3 and must not
# download browser binaries.
set -euo pipefail

FRONTEND_DIR="$(cd "$(dirname "$0")/.." && pwd)"
E2E_DIR="$FRONTEND_DIR/e2e"

command -v node >/dev/null || { echo "node not found"; exit 1; }

if [ ! -d "$E2E_DIR/node_modules" ]; then
  echo "[test:dark] installing e2e deps (one-time)..."
  npm --prefix "$E2E_DIR" install --no-audit --no-fund
fi

if [ ! -d "$HOME/Library/Caches/ms-playwright" ] && [ ! -d "$HOME/.cache/ms-playwright" ]; then
  echo "[test:dark] installing chromium (one-time)..."
  (cd "$E2E_DIR" && npx playwright install chromium)
fi

echo "[test:dark] running suite against ${BASE_URL:-https://app.trustoffice.app} ..."
cd "$E2E_DIR"
exec npx playwright test
