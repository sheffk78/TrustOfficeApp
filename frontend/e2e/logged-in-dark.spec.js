// Logged-in routes — dark-mode contrast + paired screenshots.
// Only runs when the 'logged-in-dark' project is active (E2E creds/storageState present).
// Auth happens via storageState injected once in the auth setup test —
// credentials are never typed into the DOM in this file.
const { test, expect } = require('@playwright/test');
const AxeBuilder = require('@axe-core/playwright');

const ROUTES = [
  '/dashboard',
  '/distributions',
  '/beneficiaries',
  '/minutes',
  '/transactions',
  '/trust-assistant',
  '/trust/units',
  '/governance',
  '/vault',
  '/settings',
  '/org-console',
  '/billing',
];

for (const route of ROUTES) {
  test(`logged-in dark contrast @ ${route}`, async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.setItem('trustoffice-theme', 'dark');
    });
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto(route, { waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('networkidle').catch(() => {});

    // If auth didn't take (e.g. stale state), bail out with a clear skip.
    if (/\/login/.test(page.url())) {
      test.skip(true, `auth redirect to /login on ${route} — storageState invalid/expired`);
    }

    const slug = route.replace(/\//g, '_') || 'root';
    await page.screenshot({ path: `screenshots/dark-app-${slug}.png`, fullPage: true });

    const results = await new AxeBuilder({ page }).analyze();
    const contrast = results.violations.filter(
      (v) => v.id === 'color-contrast' && (v.impact === 'serious' || v.impact === 'critical')
    );
    expect(contrast, `serious/critical color-contrast on ${route}`).toHaveLength(0);
  });
}
