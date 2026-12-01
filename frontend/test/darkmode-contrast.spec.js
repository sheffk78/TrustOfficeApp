const { test, expect } = require('@playwright/test');
const { AxeBuilder } = require('@axe-core/playwright');

// Logged-in routes with tables/cards/buttons where dark-mode contrast regressions
// are most likely to hide text. Force dark before the app loads via localStorage,
// and pair each dark screenshot with a light screenshot for visual diff.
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

const baseUrl = process.env.BASE_URL || 'http://localhost:3000';

for (const route of ROUTES) {
  test(`dark contrast @ ${route}`, async ({ page }) => {
    // Force dark mode BEFORE the app reads its theme state.
    await page.addInitScript(() => {
      localStorage.setItem('trustoffice-theme', 'dark');
    });
    await page.emulateMedia({ colorScheme: 'dark' });

    await page.goto(`${baseUrl}${route}`, { waitUntil: 'networkidle' });

    // Screenshot for paired visual regression review.
    const slug = route.replace(/\//g, '_') || 'root';
    await page.screenshot({ path: `test/screenshots/dark-${slug}.png`, fullPage: true });

    const results = await new AxeBuilder({ page }).analyze();
    const contrastViolations = results.violations.filter(
      (v) => v.id === 'color-contrast' && (v.impact === 'serious' || v.impact === 'critical')
    );

    expect(contrastViolations, `serious/critical color-contrast violations on ${route}`).toHaveLength(0);
  });
}
