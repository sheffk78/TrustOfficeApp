/**
 * Regression: public-page auth check must NOT log out valid users.
 * JOB-20261214-WP-TO-BRANDON (session loss on /pricing).
 *
 * Prior bug: AuthContext.useAuthCheck lines 587-594 removed auth_token
 * unconditionally on any PUBLIC_PAGES route, including /pricing.  This meant
 * a hard navigation or in-app nav to /pricing wiped the session even for a
 * perfectly valid WingPoint member, causing PricingPage to render as anonymous
 * and hide member pricing.
 *
 * Fix: remove the unconditional public-page early-return; call /auth/me
 * normally, letting valid sessions survive and stale ones fall through to the
 * existing 401 handler.  On public pages the 401 is cleared silently with NO
 * backend report.
 *
 * Run: cd frontend && npx craco test --testPathPattern=auth-public-page-session
 */
import React from 'react';
import { render, waitFor } from '@testing-library/react';
import { AuthProvider, useAuth } from '@/context/AuthContext';

jest.mock('sonner', () => ({
  toast: { error: jest.fn(), success: jest.fn(), info: jest.fn() },
}));

const stubLocation = (pathname, search = '') => {
  const orig = window.location;
  delete window.location;
  window.location = { pathname, search, href: '', hash: '' };
  return () => {
    delete window.location;
    window.location = orig;
  };
};

// Wait on the condition, not a fixed sleep. A 40ms sleep was enough in
// isolation but starved under 115 parallel suites, so the gate failed
// intermittently on a real assertion. waitFor gives the same assertion a real
// timeout and fails for the right reason.

beforeEach(() => {
  jest.clearAllMocks();
  localStorage.clear();
});

afterEach(() => {
  delete global.fetch;
});

describe('public-page auth check regression', () => {
  const renderProvider = () => {
    let captured = null;
    const Probe = () => {
      captured = useAuth();
      return null;
    };
    render(React.createElement(AuthProvider, null, React.createElement(Probe, null)));
    return () => captured;
  };

  test('valid token on /pricing → token preserved, user hydrated, is_wingpoint available', async () => {
    let meCalls = 0;
    global.fetch = jest.fn((url) => {
      const u = String(url);
      if (u.includes('/auth/refresh')) {
        return Promise.resolve(new Response(JSON.stringify({ token: 'fresh-token' }), { status: 200 }));
      }
      if (u.includes('/auth/me')) {
        meCalls += 1;
        return Promise.resolve(new Response(JSON.stringify({
          user_id: 'u_wp',
          email: 'kit-e2e-pathway@wingpointtrust.com',
          is_wingpoint: true,
        }), { status: 200 }));
      }
      if (u.includes('/trusts')) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }));
      }
      return Promise.resolve(new Response('{"is_active":true}', { status: 200 }));
    });

    localStorage.setItem('auth_token', 'valid-token');
    const restoreLocation = stubLocation('/pricing');

    const getCtx = renderProvider();
    await waitFor(() => expect(getCtx().user).toBeTruthy());

    // Token must survive the public-page auth check.
    expect(localStorage.getItem('auth_token')).toBe('valid-token');
    expect(getCtx().user.is_wingpoint).toBe(true);
    expect(meCalls).toBe(1);
    restoreLocation();
  });

  test('stale token on /pricing → token removed silently, no backend report', async () => {
    global.fetch = jest.fn((url) => {
      const u = String(url);
      if (u.includes('/auth/refresh')) {
        return Promise.resolve(new Response('{"detail":"Invalid token"}', { status: 401 }));
      }
      if (u.includes('/auth/me')) {
        return Promise.resolve(new Response('{"detail":"Invalid token"}', { status: 401 }));
      }
      return Promise.resolve(new Response('{}', { status: 404 }));
    });

    localStorage.setItem('auth_token', 'stale-token');
    const restoreLocation = stubLocation('/pricing');

    renderProvider();
    await waitFor(() => expect(localStorage.getItem('auth_token')).toBeNull());
    // No report-error fetch must have been sent.
    const reportCalls = global.fetch.mock.calls.filter((c) =>
      String(c[0]).includes('/report-error')
    );
    expect(reportCalls.length).toBe(0);
    restoreLocation();
  });

  test('login flow → protected page /dashboard still works (no clobber)', async () => {
    let meCalls = 0;
    global.fetch = jest.fn((url) => {
      const u = String(url);
      if (u.includes('/auth/refresh')) {
        return Promise.resolve(new Response(JSON.stringify({ token: 'fresh-token' }), { status: 200 }));
      }
      if (u.includes('/auth/me')) {
        meCalls += 1;
        return Promise.resolve(new Response(JSON.stringify({
          user_id: 'u1',
          email: 'a@b.com',
        }), { status: 200 }));
      }
      if (u.includes('/trusts')) {
        return Promise.resolve(new Response(JSON.stringify([{ trust_id: 't1', name: 'T1' }]), { status: 200 }));
      }
      return Promise.resolve(new Response('{"is_active":true}', { status: 200 }));
    });

    localStorage.setItem('auth_token', 'post-login-token');
    const restoreLocation = stubLocation('/dashboard');

    const getCtx = renderProvider();
    await waitFor(() => expect(getCtx().user?.user_id).toBe('u1'));

    expect(localStorage.getItem('auth_token')).toBe('post-login-token');
    restoreLocation();
  });
});
