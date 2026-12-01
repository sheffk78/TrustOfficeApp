import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { AuthProvider, useAuth } from '@/context/AuthContext';

const mockUser = { id: 'u_1', email: 'a@b.com', name: 'Alex' };

const AuthProbe = () => {
  const { activeTrust, activeTrustId, setActiveTrust, trusts, trustsLoading } = useAuth();
  return (
    <div>
      <div data-testid="trusts-loading">{trustsLoading ? 'loading' : 'ready'}</div>
      <div data-testid="trust-count">{trusts.length}</div>
      <div data-testid="active-id">{activeTrustId || 'none'}</div>
      <div data-testid="active-name">{activeTrust?.name || 'none'}</div>
      <button data-testid="set-t2" onClick={() => setActiveTrust('t_2')}>Set T2</button>
    </div>
  );
};

const fetchWithMocks = (mocks) => {
  return jest.fn((url, opts) => {
    for (const { pattern, response } of mocks) {
      if (url.includes(pattern)) {
        return Promise.resolve(response(url, opts));
      }
    }
    return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
  });
};

describe('AuthContext active trust state', () => {
  let originalPath;
  beforeEach(() => {
    localStorage.clear();
    jest.restoreAllMocks();
    originalPath = window.location.pathname;
    // Simulate a protected page so AuthProvider runs the auth check.
    window.history.replaceState({}, '', '/dashboard');
  });

  afterEach(() => {
    window.history.replaceState({}, '', originalPath || '/');
  });

  const renderProvider = () => render(
    <AuthProvider>
      <AuthProbe />
    </AuthProvider>
  );

  it('defaults to the first trust when no active id is persisted', async () => {
    localStorage.setItem('auth_token', 'tok');
    global.fetch = fetchWithMocks([
      {
        pattern: '/auth/me',
        response: () => ({ ok: true, status: 200, json: async () => mockUser }),
      },
      {
        pattern: '/trusts',
        response: () => ({
          ok: true,
          status: 200,
          json: async () => [
            { trust_id: 't_1', name: 'Alpha Trust', trust_type: 'revocable_living' },
            { trust_id: 't_2', name: 'Beta Trust', trust_type: 'family' },
          ],
        }),
      },
      {
        pattern: '/subscription/state',
        response: () => ({ ok: true, status: 200, json: async () => ({ is_active: true, is_read_only: false, status: 'active' }) }),
      },
    ]);

    renderProvider();

    await waitFor(() => expect(screen.getByTestId('trusts-loading').textContent).toBe('ready'));
    await waitFor(() => expect(screen.getByTestId('active-id').textContent).not.toBe('none'));
    expect(screen.getByTestId('active-id').textContent).toBe('t_1');
    expect(screen.getByTestId('active-name').textContent).toBe('Alpha Trust');
    expect(localStorage.getItem('activeTrustId_u_1')).toBe('t_1');
  });

  it('reads persisted activeTrustId and writes it on setActiveTrust', async () => {
    localStorage.setItem('auth_token', 'tok');
    localStorage.setItem('activeTrustId_u_1', 't_2');
    global.fetch = fetchWithMocks([
      {
        pattern: '/auth/me',
        response: () => ({ ok: true, status: 200, json: async () => mockUser }),
      },
      {
        pattern: '/trusts',
        response: () => ({
          ok: true,
          status: 200,
          json: async () => [
            { trust_id: 't_1', name: 'Alpha Trust', trust_type: 'revocable_living' },
            { trust_id: 't_2', name: 'Beta Trust', trust_type: 'family' },
          ],
        }),
      },
      {
        pattern: '/subscription/state',
        response: () => ({ ok: true, status: 200, json: async () => ({ is_active: true, is_read_only: false, status: 'active' }) }),
      },
    ]);

    renderProvider();

    await waitFor(() => expect(screen.getByTestId('trusts-loading').textContent).toBe('ready'));
    await waitFor(() => expect(screen.getByTestId('active-id').textContent).not.toBe('none'));
    expect(screen.getByTestId('active-id').textContent).toBe('t_2');

    // Switch back to t_1
    screen.getByTestId('set-t2').click();
    expect(localStorage.getItem('activeTrustId_u_1')).toBe('t_2');
  });

  it('falls back to trusts[0] when persisted id is absent from list', async () => {
    localStorage.setItem('auth_token', 'tok');
    localStorage.setItem('activeTrustId_u_1', 't_old');
    global.fetch = fetchWithMocks([
      {
        pattern: '/auth/me',
        response: () => ({ ok: true, status: 200, json: async () => mockUser }),
      },
      {
        pattern: '/trusts',
        response: () => ({
          ok: true,
          status: 200,
          json: async () => [
            { trust_id: 't_1', name: 'Alpha Trust', trust_type: 'revocable_living' },
          ],
        }),
      },
      {
        pattern: '/subscription/state',
        response: () => ({ ok: true, status: 200, json: async () => ({ is_active: true, is_read_only: false, status: 'active' }) }),
      },
    ]);

    renderProvider();

    await waitFor(() => expect(screen.getByTestId('trusts-loading').textContent).toBe('ready'));
    await waitFor(() => expect(screen.getByTestId('active-id').textContent).not.toBe('none'));
    expect(screen.getByTestId('active-id').textContent).toBe('t_1');
    expect(localStorage.getItem('activeTrustId_u_1')).toBe('t_1');
  });
});
