const { test, expect } = require('@playwright/test');
const {
  uniqueEmail,
  provisionAccount,
  uiLogin,
  apiFetch,
  createTrustDirect,
  getTrustsDirect,
  getTrustDirect,
  checkoutCreateDirect,
} = require('../helpers');

const password = 'E2ePass123!';

test.describe('J3-J6: trust dashboard + guardrails + isolation', () => {
  let accountA;

  test.beforeAll(async () => {
    const email = uniqueEmail('j3');
    accountA = await provisionAccount({
      email,
      name: 'E2E J3 Trustee',
      trustName: 'E2E Seed Trust A',
    });
  });

  test('J3 dashboard shows the provisioned trust card', async ({ page }) => {
    test.info().annotations.push({ type: 'journey', description: 'J3 dashboard trust card' });
    await uiLogin(page, { email: accountA.email, password });
    await expect(page).toHaveURL(/dashboard/);
    // Single-trust accounts render the ACTIVE TRUST layout: the sidebar
    // trust-selector names the provisioned trust (verified live 2026-12-02).
    const selector = page.locator('[data-testid="trust-selector"]').first();
    await expect(selector).toBeVisible({ timeout: 15000 });
    await expect(selector).toContainText(accountA.trustName, { timeout: 15000 });
  });

  test('J4 UI trust edit: rename via Settings, reload, assert persistence', async ({ page }) => {
    test.info().annotations.push({ type: 'journey', description: 'J4 trust rename persistence' });
    await uiLogin(page, { email: accountA.email, password });
    await expect(page).toHaveURL(/dashboard/);

    // The selected trust (auto-selected on login) carries into Settings >
    // Trust Profile; the input pre-fills with the current name.
    await page.goto('/settings');
    const nameInput = page.locator('[data-testid="settings-trust-name"]');
    await expect(nameInput).toBeVisible({ timeout: 15000 });
    await expect(nameInput).toHaveValue(accountA.trustName, { timeout: 15000 });

    const newName = `Renamed Trust ${Date.now()}`;
    await nameInput.fill(newName);

    // Save and capture the real PUT round-trip (no fixed sleeps).
    const [putResp] = await Promise.all([
      page.waitForResponse(r => r.request().method() === 'PUT' && r.url().includes(`/api/trusts/${accountA.trustId}`), { timeout: 20000 }),
      page.locator('[data-testid="save-trust-profile-btn"]').first().click(),
    ]);
    expect(putResp.status()).toBe(200);

    // Persistence proof: reload and verify the input holds the new name.
    await page.reload({ waitUntil: 'networkidle' });
    await expect(page.locator('[data-testid="settings-trust-name"]')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('[data-testid="settings-trust-name"]')).toHaveValue(newName, { timeout: 15000 });
  });

  test('J5 API guardrails on same account', async () => {
    test.info().annotations.push({ type: 'journey', description: 'J5 API guardrails' });
    // Login to obtain a valid session token
    const login = await apiFetch('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email: accountA.email, password }),
    });
    expect(login.status).toBe(200);
    const token = login.body?.token;
    expect(token).toBeTruthy();

    // Second POST /api/trusts => 403-class trustee limit
    const secondTrust = await createTrustDirect({
      token,
      body: {
        name: 'Second Trust',
        trust_type: 'family',
        jurisdiction: 'UT',
      },
    });
    // Second POST /api/trusts => 402 limit gate (verified: trusted code raises
    // PREMIUM_FEATURE_ERROR_CODE = 402 in _enforce_trust_creation_limits)
    expect(secondTrust.status).toBe(402);
    expect(String(secondTrust.body?.detail || '')).toContain('trusts');

    // POST /api/auth/register => 410 (checkout-first hard stop)
    const register = await apiFetch('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ email: uniqueEmail('register'), password: 'Pass1234!', name: 'Register Test' }),
    });
    expect(register.status).toBe(410);

    // POST create-checkout with placeholder Stripe key => documented failure shape
    const checkout = await checkoutCreateDirect({
      token,
      body: { plan_type: 'trustee', billing_period: 'monthly' },
    });
    expect(checkout.status).toBeGreaterThanOrEqual(400);
    expect(checkout.status).toBeLessThan(600);
    expect(checkout.body).toHaveProperty('detail');
  });

  test('J6 tenant isolation: account B cannot see account A trusts', async () => {
    test.info().annotations.push({ type: 'journey', description: 'J6 tenant isolation' });
    const emailB = uniqueEmail('j6');
    const accountB = await provisionAccount({ email: emailB, name: 'E2E J6 Isolated' });

    const loginB = await apiFetch('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email: accountB.email, password }),
    });
    expect(loginB.status).toBe(200);
    const tokenB = loginB.body?.token;

    const listB = await getTrustsDirect({ token: tokenB });
    expect(listB.body?.trusts || []).not.toEqual(
      expect.arrayContaining([
        expect.objectContaining({ trust_id: accountA.trustId }),
      ])
    );

    const getAasB = await getTrustDirect({ token: tokenB, trustId: accountA.trustId });
    expect(getAasB.status).toBeGreaterThanOrEqual(403);
    expect(getAasB.status).toBeLessThan(500);
  });
});
