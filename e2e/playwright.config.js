// @ts-check
const { defineConfig, devices } = require('@playwright/test');

require('dotenv').config();

const BASE_URL = process.env.E2E_BASE_URL || 'http://localhost:3001';
const API_URL = process.env.E2E_API_URL || 'http://127.0.0.1:8017';
const MONGO_URL = process.env.MONGO_URL || 'mongodb://127.0.0.1:27018';
const DB_NAME = process.env.DB_NAME || 'trustoffice_golden_e2e';

/**
 * @see https://playwright.dev/docs/test-configuration
 */
module.exports = defineConfig({
  testDir: './specs',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.E2E_RETRIES ? parseInt(process.env.E2E_RETRIES, 10) : 0,
  workers: 1,
  reporter: [
    ['list'],
    ['./summary-reporter.js'],
  ],
  use: {
    baseURL: BASE_URL,
    trace: process.env.CI ? 'on-first-retry' : 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
    actionTimeout: 15000,
    navigationTimeout: 15000,
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],
  webServer: [
    {
      command: 'cd ../backend && /Users/socializerender/Projects/TrustOfficeApp/backend/.venv/bin/python -m uvicorn server:app --host 127.0.0.1 --port 8017',
      url: `${API_URL}/api/health`,
      reuseExistingServer: true,
      timeout: 120 * 1000,
      env: {
        MONGO_URL,
        DB_NAME,
        CORS_ORIGINS: 'http://localhost:3001,http://127.0.0.1:3001',
        JWT_SECRET: 'golden-e2e-local-only-secret-not-for-prod',
        FRONTEND_URL: BASE_URL,
        RATE_LIMIT_DISABLED: '1',
        STRIPE_SECRET_KEY: 'sk_test_placeholder_not_real',
        ADMIN_API_KEY: 'e2e-admin-key',
        EXTERNAL_API_KEY: 'e2e-external-key',
        INTERNAL_API_KEY: 'e2e-internal-key',
      },
    },
    {
      command: 'cd ../e2e && python3 serve-spa.py',
      url: `${BASE_URL}/`,
      reuseExistingServer: true,
      timeout: 30 * 1000,
    },
  ],
  globalTeardown: require.resolve('./global-teardown.js'),
});
