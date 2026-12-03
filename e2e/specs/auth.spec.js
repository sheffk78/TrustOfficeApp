const { test, expect } = require('@playwright/test');
const {
  uniqueEmail,
  provisionAccount,
  uiLogin,
  uiLogout,
  getLocalStorageToken,
  apiFetch,
} = require('../helpers');

const password = 'E2ePass123!';

test.describe('J1, J2, J7: auth + app shell', () => {
  test('J1 provisions an account and logs in through the real UI', async ({ page }) => {
    test.info().annotations.push({ type: 'journey', description: 'J1 UI login' });
    const email = uniqueEmail('j1');
    await provisionAccount({ email, name: 'E2E J1 User' });

    await uiLogin(page, { email, password });

    const token = await getLocalStorageToken(page);
    expect(token).toBeTruthy();
    await expect(page).toHaveURL(/dashboard/);
    await expect(page.locator('[data-testid="dashboard-page"]')).toBeVisible();
  });

  test('J2 logs out and clears the auth token', async ({ page }) => {
    test.info().annotations.push({ type: 'journey', description: 'J2 UI logout' });
    const email = uniqueEmail('j2');
    await provisionAccount({ email, name: 'E2E J2 User' });
    await uiLogin(page, { email, password });
    expect(await getLocalStorageToken(page)).toBeTruthy();

    await uiLogout(page);
    expect(await getLocalStorageToken(page)).toBeNull();
    });

  test('J7 health endpoint returns 200', async () => {
    test.info().annotations.push({ type: 'journey', description: 'J7 health' });
    const res = await apiFetch('/api/health');
    expect(res.status).toBe(200);
    expect(res.body).toMatchObject({ status: 'ok' });
  });

  test('wrong password returns 401 (golden contract)', async () => {
    test.info().annotations.push({ type: 'journey', description: 'wrong-password 401' });
    const email = uniqueEmail('j1-wrongpw');
    await provisionAccount({ email, name: 'E2E WrongPW User' });
    const res = await apiFetch('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ email, password: 'WrongPass123!' }),
    });
    expect(res.status).toBe(401);
  });
});
