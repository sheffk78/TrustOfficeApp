const { test: base, expect } = require('@playwright/test');

const API_URL = process.env.E2E_API_URL || 'http://127.0.0.1:8017';
const BASE_URL = process.env.E2E_BASE_URL || 'http://localhost:3001';

const timestamp = () => Date.now();

const uniqueEmail = (label = 'e2e') =>
  `${label}+${Date.now()}${Math.random().toString(36).slice(2, 6)}@example.com`;

const apiFetch = async (endpoint, { token, ...options } = {}) => {
  const headers = {
    'Content-Type': 'application/json',
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(options.headers || {}),
  };
  const res = await fetch(`${API_URL}${endpoint}`, {
    ...options,
    headers,
  });
  let body;
  try {
    body = await res.json();
  } catch (e) {
    body = null;
  }
  return { status: res.status, body, headers: res.headers };
};

const loginDirect = async ({ email, password }) => {
  const res = await apiFetch('/api/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
  });
  return res;
};

const createTrustDirect = async ({ token, body }) => {
  const res = await apiFetch('/api/trusts', {
    method: 'POST',
    token,
    body: JSON.stringify(body),
  });
  return res;
};

const getTrustsDirect = async ({ token }) => {
  const res = await apiFetch('/api/trusts', { token });
  return res;
};

const getTrustDirect = async ({ token, trustId }) => {
  const res = await apiFetch(`/api/trusts/${trustId}`, { token });
  return res;
};

const checkoutCreateDirect = async ({ token, body }) => {
  const res = await apiFetch('/api/subscription/create-checkout', {
    method: 'POST',
    token,
    body: JSON.stringify(body),
  });
  return res;
};

const provisionAccount = async ({ email, name, trustName = 'E2E Seed Trust' }) => {
  const externalKey = process.env.EXTERNAL_API_KEY || 'e2e-external-key';
  const adminKey = process.env.ADMIN_API_KEY || 'e2e-admin-key';
  const wingpointRef = `e2e-golden-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

  // 1) External provision
  const provision = await apiFetch('/api/external/provision-trustoffice', {
    method: 'POST',
    headers: { Authorization: `Bearer ${externalKey}` },
    body: JSON.stringify({
      wingpoint_ref: wingpointRef,
      email,
      trust_name: trustName,
      trust_type: 'FAMILY_TRUST',
      jurisdiction: 'UT',
      trustee_name: name,
      role_for_trust: 'trustee',
      ein: '12-3456789',
    }),
  });
  if (provision.status >= 400) {
    throw new Error(`provision failed: ${provision.status} ${JSON.stringify(provision.body)}`);
  }

  let userId = provision.body?.user_id;
  if (!userId) {
    // Fallback: look up by email via admin-api search
    const search = await apiFetch(`/api/admin-api/users?search=${encodeURIComponent(email)}&limit=5`, {
      headers: { 'X-Admin-API-Key': adminKey },
    });
    if (search.status >= 400) {
      throw new Error(`admin search failed: ${search.status} ${JSON.stringify(search.body)}`);
    }
    const users = search.body?.users || [];
    const found = users.find((u) => u.email?.toLowerCase() === email.toLowerCase());
    if (!found) {
      throw new Error(`provision succeeded but no user_id and no user found by email: ${email}`);
    }
    userId = found.user_id;
  }

  // 2) Reset password (body key is 'password')
  const reset = await apiFetch(`/api/admin-api/users/${userId}/reset-password`, {
    method: 'POST',
    headers: { 'X-Admin-API-Key': adminKey },
    body: JSON.stringify({ password: 'E2ePass123!' }),
  });
  if (reset.status >= 400) {
    throw new Error(`reset-password failed: ${reset.status} ${JSON.stringify(reset.body)}`);
  }

  // 3) Gift trustee subscription
  const gift = await apiFetch(`/api/admin-api/users/${userId}/gift-subscription`, {
    method: 'POST',
    headers: { 'X-Admin-API-Key': adminKey },
    body: JSON.stringify({ plan_type: 'trustee', reason: 'golden-e2e' }),
  });
  if (gift.status >= 400) {
    throw new Error(`gift-subscription failed: ${gift.status} ${JSON.stringify(gift.body)}`);
  }

  return { email, userId, trustId: provision.body?.trust_id, trustName };
};

const uiLogin = async (page, { email, password }) => {
  await page.goto('/login');
  await expect(page.getByRole('heading', { name: /sign in/i })).toBeVisible();
  await page.getByTestId('email-input').fill(email);
  await page.getByTestId('password-input').fill(password);
  await page.getByTestId('login-submit-btn').click();
  await expect(page).toHaveURL(/dashboard|onboarding/, { timeout: 15000 });
};

const uiLogout = async (page) => {
  const sidebar = page.locator('[data-testid="sidebar"]').first();
  const logoutBtn = page.locator('[data-testid="logout-btn"]').first();
  if (await sidebar.isVisible().catch(() => false)) {
    await logoutBtn.click();
  } else {
    await page.locator('[data-testid="mobile-menu-btn"]').first().click();
    await logoutBtn.click();
  }
  // AuthContext.logout removes the token AFTER an async POST /auth/logout
  // attempt; the un-auth redirect (to '/' or '/login') only happens once the
  // context state cleared — so waiting on the URL covers the token race.
  await expect(page).toHaveURL(/\/(login)?(\?.*)?$/, { timeout: 15000 });
};

const getLocalStorageToken = async (page) => {
  return page.evaluate(() => localStorage.getItem('auth_token'));
};

module.exports = {
  API_URL,
  BASE_URL,
  timestamp,
  uniqueEmail,
  apiFetch,
  loginDirect,
  createTrustDirect,
  getTrustsDirect,
  getTrustDirect,
  checkoutCreateDirect,
  provisionAccount,
  uiLogin,
  uiLogout,
  getLocalStorageToken,
};
