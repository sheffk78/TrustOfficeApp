import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import AuthCallback from '@/pages/AuthCallback';
import { useAuth } from '@/context/AuthContext';

const mockNavigate = jest.fn();
let mockSearchParams = '';
jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
  useSearchParams: () => [new URLSearchParams(mockSearchParams)],
}));
jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('@/utils/analytics', () => ({ trackSignupConversion: jest.fn(), trackTrialStarted: jest.fn() }));
jest.mock('@/components/Spinner', () => () => <div>Loading</div>);

const auth = { setUser: jest.fn(), setLoading: jest.fn(), loadTrusts: jest.fn().mockResolvedValue(), loadSubscriptionState: jest.fn().mockResolvedValue() };

beforeEach(() => {
  mockNavigate.mockReset();
  sessionStorage.clear();
  localStorage.clear();
  useAuth.mockReturnValue(auth);
  auth.setUser.mockClear(); auth.setLoading.mockClear(); auth.loadTrusts.mockClear(); auth.loadSubscriptionState.mockClear();
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ token: 'token-oauth', user: { email: 'member@example.com' } }) });
});
afterEach(() => { delete global.fetch; });

test.each([['wingpoint_trustee', 'monthly'], ['wingpoint_trustee', 'annual'], ['wingpoint', 'monthly'], ['wingpoint', 'annual']])('OAuth returns to selected %s/%s checkout', async (plan, billing) => {
  const redirect = `/pricing?wp=1&action=subscribe&plan=${plan}&billing=${billing}&wp_ref=WP-20261124-0001`;
  mockSearchParams = `code=one-time-code&redirect=${encodeURIComponent(redirect)}`;
  render(<AuthCallback />);
  await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
  const target = mockNavigate.mock.calls.at(-1)[0];
  const params = new URLSearchParams(target.split('?')[1]);
  expect(target).toMatch(/^\/pricing\?/);
  expect(Object.fromEntries(params)).toMatchObject({ wp: '1', action: 'subscribe', plan, billing, wp_ref: 'WP-20261124-0001' });
  expect(global.fetch).toHaveBeenCalledWith(expect.stringContaining('/api/auth/session'), expect.objectContaining({ method: 'POST', body: JSON.stringify({ code: 'one-time-code' }) }));
});

test('OAuth recovers a selected plan from validated connect return without session storage', async () => {
  const redirect = '/connect/wingpoint?wp=1&wp_ref=WP-20261124-0001&plan=wingpoint_trustee&billing=annual&action=subscribe';
  mockSearchParams = `code=one-time-code&redirect=${encodeURIComponent(redirect)}`;
  render(<AuthCallback />);
  await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
  const target = mockNavigate.mock.calls.at(-1)[0];
  expect(target).toContain('/pricing?');
  expect(target).toContain('plan=wingpoint_trustee');
  expect(target).toContain('billing=annual');
});

test('OAuth connect-only return does not force a checkout with empty session storage', async () => {
  const redirect = '/connect/wingpoint?wp_ref=WP-20261124-0001&email=member%40example.com&app_id=app_abc';
  mockSearchParams = `code=one-time-code&redirect=${encodeURIComponent(redirect)}`;
  render(<AuthCallback />);
  await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith(redirect, { replace: true }));
  expect(sessionStorage.getItem('wp_purchase_resume')).toBeNull();
});

test('OAuth ignores an unsafe callback redirect target', async () => {
  mockSearchParams = `code=one-time-code&redirect=${encodeURIComponent('https://evil.example/phishing')}`;
  render(<AuthCallback />);
  await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith('/dashboard', { replace: true }));
});

test('OAuth failure returns to scoped login and preserves the selected plan', async () => {
  const redirect = '/pricing?wp=1&action=subscribe&plan=wingpoint&billing=annual&wp_ref=WP-20261124-0001';
  mockSearchParams = `error=oauth_failed&redirect=${encodeURIComponent(redirect)}`;
  render(<AuthCallback />);
  await waitFor(() => expect(mockNavigate).toHaveBeenCalledWith(expect.stringContaining('/login?'), { replace: true }));
  expect(mockNavigate.mock.calls[0][0]).toContain('plan=wingpoint');
  expect(mockNavigate.mock.calls[0][0]).toContain('billing=annual');
  expect(screen.getByText('Completing Sign In')).toBeInTheDocument();
});
