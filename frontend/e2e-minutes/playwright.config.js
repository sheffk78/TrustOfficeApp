/**
 * Playwright config — TrustOffice minutes-template browser harness.
 *
 * LOCAL STACK ONLY. This harness drives a real browser against a real local
 * backend + local MongoDB. It refuses to run against anything that is not a
 * loopback address (see assertLocalOnly below) so it can never be pointed at
 * production, staging, or any shared environment by accident.
 *
 * Stack is brought up by run-e2e-minutes.sh (or `npm run test:e2e`), which sets
 * MINUTES_E2E_API_URL / MINUTES_E2E_BASE_URL explicitly. Defaults here are the
 * documented local ports (backend 8010, CRA dev server 3000).
 */
const path = require('path');

// Playwright lives in e2e-minutes/.deps/ (isolated from frontend/node_modules so
// installing it cannot re-resolve and break the frontend's dependency tree).
const PW_ROOT = path.join(__dirname, '.deps');
const { defineConfig, devices } = require(require.resolve('@playwright/test', { paths: [PW_ROOT] }));

const API_URL = process.env.MINUTES_E2E_API_URL || 'http://127.0.0.1:8010';
const BASE_URL = process.env.MINUTES_E2E_BASE_URL || 'http://localhost:3000';

/**
 * Hard guard: every URL this harness touches must be loopback. A non-loopback
 * host throws at config-load time, which fails the run before any browser opens.
 * This is the single mechanism that keeps the suite local-only.
 */
function assertLocalOnly(label, url) {
  let host;
  try {
    host = new URL(url).hostname;
  } catch (e) {
    throw new Error(`[minutes-e2e] ${label} is not a valid URL: ${url}`);
  }
  const loopback = host === 'localhost' || host === '127.0.0.1' || host === '::1' || host === '[::1]';
  if (!loopback) {
    throw new Error(
      `[minutes-e2e] REFUSING TO RUN: ${label}=${url} is not loopback. ` +
      'This harness is local-only by design and must never be pointed at a remote environment.',
    );
  }
}
assertLocalOnly('MINUTES_E2E_API_URL', API_URL);
assertLocalOnly('MINUTES_E2E_BASE_URL', BASE_URL);

module.exports = defineConfig({
  testDir: './specs',
  // One worker, no parallelism: the suite shares one seeded local account and
  // one trust; parallel writes would race on per-trust minute numbering.
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: 0,
  timeout: 120 * 1000,
  expect: { timeout: 15 * 1000 },
  reporter: [['list']],
  outputDir: './test-results',
  use: {
    baseURL: BASE_URL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    actionTimeout: 20 * 1000,
    navigationTimeout: 60 * 1000,
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
