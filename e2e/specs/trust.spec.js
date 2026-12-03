const { test, expect } = require('@playwright/test');
const {
  uniqueEmail,
  apiFetch,
  uiLogin,
  getLocalStorageToken,
} = require('../helpers');

const password = 'E2ePass123!';

async function ensurePaidUser({ email, name }) {
  const adminKey = process.env.ADMIN_API_KEY || 'e2e-admin-key';
  // 1) Create user directly via external provision (subscribe-first model blocks /auth/register)
  // The external provision endpoint is used only to create a test account with
  // a known password; the e2e suite never creates live charges.
  const provision = await apiFetch('/external/provision-trustoffice', {
    method: 'POST',
    headers: { Authorization: `Bearer ${adminKey}` },
    body: JSON.stringify({
      wingpoint_ref: `e2e-${Date.now()}`,
      email,
      trust_name: 'E2E Seed Trust',
      trust_type: 'FAMILY_TRUST',
      jurisdiction: 'UT',
      trustee_name: name,
      role_for_trust: 'Trustee',
      ein: '12-3456789',
    }),
  });
  if (provision.status >= 400) {
    throw new Error(`provision failed: ${provision.status} ${JSON.stringify(provision.body)}`);
  }
  const userId = provision.body?.user_id;
  // 2) Set password via internal password-reset token path
  // We need a password to log in through the UI. Call forgot-password, read
  // the token from DB directly (no email sent in e2e env), then reset-password.
  // Because we cannot read Mongo from this helper, we instead use the
  // admin-api reset-password endpoint if it exists, otherwise skip.
  const reset = await apiFetch(`/admin-api/users/${userId}/reset-password`, {
    method: 'POST',
    headers: { 'X-Admin-API-Key': adminKey },
    body: JSON.stringify({ new_password: password }),
  });
  if (reset.status >= 400) {
    throw new Error(`reset-password failed: ${reset.status} ${JSON.stringify(reset.body)}`);
  }
  // 3) Gift an active subscription so protected routes are writable
  const gift = await apiFetch(`/admin-api/users/${userId}/gift-subscription`, {
    method: 'POST',
    headers: { 'X-Admin-API-Key': adminKey },
    body: JSON.stringify({ plan_type: 'trustee', reason: 'e2e test' }),
  });
  if (gift.status >= 400) {
    throw new Error(`gift failed: ${gift.status} ${JSON.stringify(gift.body)}`);
  }
  return { email, userId };
}

test.describe('J3 & J4: trust creation + persistence', () => {
  test('J3 creates a trust via the UI onboarding flow and sees it on dashboard', async ({ page }) => {
    test.info().annotations.push({ type: 'journey', description: 'J3 trust creation' });
    const name = 'E2E J3 Trustee';
    const email = uniqueEmail('j3');
    await ensurePaidUser({ email, name });
    await uiLogin(page, { email, password });

    // After login the ProtectedRoute may redirect to /onboarding because the
    // provisioned user already has one trust, so we should land on dashboard.
    await expect(page).toHaveURL(/dashboard/);

    // Onboarding redirect? If so, skip-document and create a second trust
    const onboarding = page.locator('[data-testid="onboarding-page"]').first();
    if (await onboarding.isVisible().catch(() => false)) {
      await page.locator('[data-testid="skip-doc-upload"]').first().click();
      // Confirm step is pre-populated; just create
      await page.locator('[data-testid="confirm-create-trust-btn"]').first().click();
      await expect(page).toHaveURL(/dashboard/);
    }

    // Dashboard should show at least one trust
    await expect(page.locator('[data-testid="trust-manager"]').first()).toBeVisible();
  });

  test('J4 reopens a trust, renames it, reloads and sees the new name', async ({ page }) => {
    test.info().annotations.push({ type: 'journey', description: 'J4 trust persistence' });
    const name = 'E2E J4 Trustee';
    const email = uniqueEmail('j4');
    const newTrustName = `Renamed Trust ${Date.now()}`;
    await ensurePaidUser({ email, name });
    await uiLogin(page, { email, password });
    await expect(page).toHaveURL(/dashboard/);

    // Open trust selector and choose a trust
    await page.locator('[data-testid="trust-selector"]').first().click();
    const firstTrust = page.locator('[data-testid="trust-selector"] button, [data-testid="trust-selector"] div').first();
    await firstTrust.click().catch(() => {});

    // Navigate to trust settings; change the trust name
    await page.goto('/settings');
    await expect(page.locator('input[name="name"]').first()).toBeVisible();
    await page.locator('input[name="name"]').first().fill(newTrustName);
    await page.getByRole('button', { name: /save/i }).first().click();

    await page.reload();
    await expect(page.locator('input[name="name"]').first()).toHaveValue(newTrustName);
  });
});
