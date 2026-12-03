// @ts-check
const { defineConfig, devices } = require('@playwright/test');

require('dotenv').config();

const BASE_URL = process.env.E2E_BASE_URL || 'http://localhost:3001';
const API_URL = process.env.E2E_API_URL || 'http://localhost:8001';
const MONGO_URL = process.env.MONGO_URL || 'mongodb://127.0.0.1:27017';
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
      command: 'cd ../backend && python -m uvicorn server:app --host 0.0.0.0 --port 8001',
      url: `${API_URL}/health`,
      reuseExistingServer: false,
      timeout: 120 * 1000,
      env: {
        MONGO_URL,
        DB_NAME,
        CORS_ORIGINS: 'http://localhost:3001',
        JWT_SECRET: 'e2e-jwt-secret-do-not-use-in-production-32bytes',
        FRONTEND_URL: BASE_URL,
        RATE_LIMIT_DISABLED: '1',
        STRIPE_SECRET_KEY: 'sk_test_placeholder',
        ADMIN_API_KEY: 'e2e-admin-key',
        INTERNAL_API_KEY: 'e2e-internal-key',
      },
    },
    {
      command: 'cd ../frontend && npx serve -s build -l 3001',
      url: `${BASE_URL}/`,
      reuseExistingServer: false,
      timeout: 30 * 1000,
    },
  ],
  globalTeardown: require.resolve('./global-teardown.js'),
});
