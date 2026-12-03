const { test: base, expect } = require('@playwright/test');

const API_URL = process.env.E2E_API_URL || 'http://localhost:8001';
const BASE_URL = process.env.E2E_BASE_URL || 'http://localhost:3001';

const timestamp = () => Date.now();

const uniqueEmail = (label = 'e2e') =>
  `${label}+${timestamp()}@trustoffice.test`;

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

const registerDirect = async ({ email, password, name }) => {
  const res = await apiFetch('/auth/register', {
    method: 'POST',
    body: JSON.stringify({ email, password, name }),
  });
  return res;
};

const loginDirect = async ({ email, password }) => {
  const res = await apiFetch('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ email, password }),
  });
  return res;
};

const createTrustDirect = async ({ token, body }) => {
  const res = await apiFetch('/trusts', {
    method: 'POST',
    token,
    body: JSON.stringify(body),
  });
  return res;
};

const getTrustsDirect = async ({ token }) => {
  const res = await apiFetch('/trusts', { token });
  return res;
};

const getTrustDirect = async ({ token, trustId }) => {
  const res = await apiFetch(`/trusts/${trustId}`, { token });
  return res;
};

const provisionAccountViaAdmin = async ({ email, name, planType = 'trustee' }) => {
  const adminKey = process.env.ADMIN_API_KEY || 'e2e-admin-key';
  const res = await apiFetch('/admin-api/users/create', {
    method: 'POST',
    headers: { 'X-Admin-API-Key': adminKey },
    body: JSON.stringify({ email, name, plan_type: planType }),
  });
  return res;
};

const uiLogin = async (page, { email, password }) => {
  await page.goto('/login');
  await expect(page.getByRole('heading', { name: /sign in/i })).toBeVisible();
  await page.getByLabel(/email/i).fill(email);
  await page.getByLabel(/password/i).fill(password);
  await page.getByRole('button', { name: /sign in/i }).click();
  await expect(page).toHaveURL(/dashboard|onboarding/);
};

const uiLogout = async (page) => {
  // Desktop sidebar logout
  const sidebar = page.locator('[data-testid="sidebar"]').first();
  const logoutBtn = page.locator('[data-testid="logout-btn"]').first();
  if (await sidebar.isVisible().catch(() => false)) {
    await logoutBtn.click();
  } else {
    // Mobile: open menu then logout
    await page.locator('[data-testid="mobile-menu-btn"]').first().click();
    await logoutBtn.click();
  }
  await expect(page).toHaveURL(/\/(login)?/);
};

const setLocalStorageToken = async (page, token) => {
  await page.evaluate((t) => {
    localStorage.setItem('auth_token', t);
  }, token);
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
  registerDirect,
  loginDirect,
  createTrustDirect,
  getTrustsDirect,
  getTrustDirect,
  provisionAccountViaAdmin,
  uiLogin,
  uiLogout,
  setLocalStorageToken,
  getLocalStorageToken,
};
