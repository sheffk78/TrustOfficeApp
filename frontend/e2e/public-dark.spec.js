// Public (logged-out) routes — dark-mode contrast + paired screenshots.
// These routes always run; no auth needed.
const { test, expect } = require('@playwright/test');
const AxeBuilder = require('@axe-core/playwright');

const ROUTES = ['/login', '/register', '/forgot-password', '/'];

for (const route of ROUTES) {
  test(`public dark contrast @ ${route}`, async ({ page }) => {
    await page.addInitScript(() => {
      localStorage.setItem('trustoffice-theme', 'dark');
    });
    await page.emulateMedia({ colorScheme: 'dark' });
    await page.goto(route, { waitUntil: 'domcontentloaded' });
    await page.waitForLoadState('networkidle').catch(() => {});

    // Skip 404s and hard redirects to a route we're not scanning.
    if (page.url().includes('404')) test.skip(true, 'route not found');

    const slug = route.replace(/\//g, '_') || 'root';
    await page.screenshot({ path: `screenshots/dark-pub-${slug}.png`, fullPage: true });

    const results = await new AxeBuilder({ page }).analyze();
    const contrast = results.violations.filter(
      (v) => v.id === 'color-contrast' && (v.impact === 'serious' || v.impact === 'critical')
    );
    expect(contrast, `serious/critical color-contrast on public route ${route}`).toHaveLength(0);
  });
}
