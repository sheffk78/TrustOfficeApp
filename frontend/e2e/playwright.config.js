// Playwright config for the TrustOffice dark-mode contrast suite.
// Self-contained e2e/ workspace: own deps (e2e/package.json), own baseURL.
//
// Sources of truth:
//   BASE_URL             — site to scan (default: https://app.trustoffice.app PROD)
//   E2E_EMAIL/E2E_PASSWORD — test-account creds; when present, logged-in routes
//                           are scanned via storageState auth (creds never typed in DOM)
//   E2E_STORAGE_STATE    — optional path to an existing auth storageState JSON
// Runs:  cd frontend/e2e && npx playwright test

const { defineConfig } = require('@playwright/test');

const STORAGE_STATE_PATH = process.env.E2E_STORAGE_STATE || 'e2e/.auth/state.json';

const use = {
  baseURL: process.env.BASE_URL || 'https://app.trustoffice.app',
  headless: true,
  viewport: { width: 1440, height: 900 },
  colorScheme: 'dark', // default dark; specs may override per test
  trace: 'retain-on-failure',
  screenshot: 'only-on-failure',
};

const hasCreds = !!(
  (process.env.E2E_EMAIL && process.env.E2E_PASSWORD) ||
  process.env.E2E_STORAGE_STATE
);

const projects = [
  {
    name: 'public-dark',
    testIgnore: /logged-in\.spec\.js/,
    use,
  },
];

// Auth-capable project: only defined when creds or a storage state exist.
// The logged-in spec file is skipped entirely otherwise.
if (hasCreds) {
  projects.push({
    name: 'logged-in-dark',
    testMatch: /logged-in\.spec\.js/,
    use: {
      ...use,
      storageState: process.env.E2E_STORAGE_STATE || STORAGE_STATE_PATH,
    },
  });
}

module.exports = defineConfig({
  timeout: 60_000,
  retries: process.env.CI ? 1 : 0,
  workers: 2,
  reporter: [['list'], ['json', { outputFile: 'test-results.json' }]],
  outputDir: 'test-results',
  projects,
});
