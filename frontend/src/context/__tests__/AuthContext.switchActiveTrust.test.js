// P2a multi-trust safety — canonical active-trust switch.
//
// Failure class: AuthContext held TWO independently writable active-trust
// states (selectedTrust — what ~81 pages render from — and activeTrustId —
// what the sidebar + persistence use). A writer that touched only one left the
// shell naming one trust while every page rendered another, silently.
//
// These tests mount the REAL AuthProvider (fetch stubbed at the network
// boundary only) and prove `switchActiveTrust`:
//   1. sets BOTH states from a single call,
//   2. persists BOTH localStorage keys in that same call,
//   3. keeps working when handed a bare trust_id (the assistant's card only
//      has an id), resolving the full object from the loaded collection,
//   4. and that the legacy exports setSelectedTrust / setActiveTrust are
//      routed through the canonical switch (no drift via the ~81 consumers).
import { render, act, waitFor } from '@testing-library/react';
import { AuthProvider, useAuth } from '../AuthContext';

jest.mock('@/utils/api', () => ({
  attemptSessionRefresh: jest.fn().mockResolvedValue(false),
  fetchWithAuth: jest.fn(),
}));
jest.mock('@/utils/errors', () => ({
  reportErrorToBackend: jest.fn(),
}));

const USER = { id: 'user_williams', email: 'jeff@example.com', name: 'Jeff Williams' };
const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust" };

let authApi;

// Probe component exposes the live context value to the test.
function Probe() {
  authApi = useAuth();
  return null;
}

function stubFetch() {
  global.fetch = jest.fn(async (url) => {
    if (typeof url === 'string' && url.includes('/auth/me')) {
      return { ok: true, status: 200, json: async () => USER };
    }
    if (typeof url === 'string' && url.endsWith('/trusts')) {
      return { ok: true, status: 200, json: async () => [TRUST_A, TRUST_B] };
    }
    if (typeof url === 'string' && url.includes('/subscription/state')) {
      return { ok: false, status: 404, json: async () => ({}) };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  });
}

const mount = async () => {
  localStorage.setItem('auth_token', 'test-token');
  stubFetch();
  const utils = render(
    <AuthProvider>
      <Probe />
    </AuthProvider>
  );
  await waitFor(() => {
    expect(authApi.trusts.map(t => t.trust_id)).toEqual(['trust_family', 'trust_children']);
  });
  await waitFor(() => {
    expect(authApi.trustsLoading).toBe(false);
  });
  return utils;
};

beforeEach(() => {
  jest.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
});

afterEach(() => {
  global.fetch = undefined;
});

describe('AuthContext.switchActiveTrust — canonical two-state writer', () => {
  test('one call sets BOTH selectedTrust and activeTrustId AND persists BOTH keys', async () => {
    await mount();

    // Precondition: both halves agree on A (the loader auto-picked it).
    expect(authApi.selectedTrust?.trust_id).toBe('trust_family');
    expect(authApi.activeTrustId).toBe('trust_family');

    // Precondition: B's keys are not present.
    expect(localStorage.getItem('selected_trust_id')).toBe('trust_family');
    expect(localStorage.getItem('activeTrustId_user_williams')).toBe('trust_family');

    await act(async () => {
      authApi.switchActiveTrust(TRUST_B);
    });

    // Both React states, from ONE call.
    expect(authApi.selectedTrust?.trust_id).toBe('trust_children');
    expect(authApi.selectedTrust?.name).toBe("Williams Children's Trust");
    expect(authApi.activeTrustId).toBe('trust_children');
    expect(authApi.activeTrust?.trust_id).toBe('trust_children');

    // Both persisted keys, from the SAME call.
    expect(localStorage.getItem('selected_trust_id')).toBe('trust_children');
    expect(localStorage.getItem('activeTrustId_user_williams')).toBe('trust_children');
  });

  test('accepts a bare trust_id (assistant card) and resolves the full object for selectedTrust', async () => {
    await mount();

    await act(async () => {
      authApi.switchActiveTrust('trust_children');
    });

    expect(authApi.selectedTrust?.trust_id).toBe('trust_children');
    expect(authApi.selectedTrust?.name).toBe("Williams Children's Trust");
    expect(authApi.activeTrustId).toBe('trust_children');
    expect(localStorage.getItem('selected_trust_id')).toBe('trust_children');
    expect(localStorage.getItem('activeTrustId_user_williams')).toBe('trust_children');
  });

  test('the two halves cannot drift: after a switch, a trust-list reload keeps the explicit selection', async () => {
    // Regression for the creation-flow hole: the reconcile effect used to
    // re-read the persisted id on every list change. With the switch writing
    // both keys, a reload of the SAME list must keep B active.
    await mount();
    await act(async () => {
      authApi.switchActiveTrust(TRUST_B);
    });

    await act(async () => {
      await authApi.loadTrusts();
    });

    expect(authApi.selectedTrust?.trust_id).toBe('trust_children');
    expect(authApi.activeTrustId).toBe('trust_children');
  });

  test('switching to null clears both keys and both states; reconcile then falls back to the first trust (not a stale one)', async () => {
    await mount();
    await act(async () => {
      authApi.switchActiveTrust(TRUST_B);
    });
    expect(localStorage.getItem('activeTrustId_user_williams')).toBe('trust_children');

    await act(async () => {
      authApi.switchActiveTrust(null);
    });
    // Pre-existing policy (unchanged by P2a): with a non-empty trust list the
    // app always lands on SOME trust. What P2a guarantees is the INVARIANT:
    // after any switch — including to null — the shell half and the page half
    // resolve to the SAME trust, and both persisted keys agree. Before P2a the
    // reconcile only repaired activeTrustId, leaving selectedTrust null, so
    // the sidebar named trusts[0] while every page rendered no trust.
    expect(authApi.selectedTrust?.trust_id).toBe('trust_family');
    expect(authApi.activeTrustId).toBe('trust_family');
    expect(authApi.activeTrust?.trust_id).toBe('trust_family');
    expect(localStorage.getItem('selected_trust_id')).toBe('trust_family');
    expect(localStorage.getItem('activeTrustId_user_williams')).toBe('trust_family');
    // And it fell back to the FIRST trust, not the stale second one.
    expect(authApi.activeTrustId).not.toBe('trust_children');
  });
});

describe('legacy exports are routed through the canonical switch (no drift)', () => {
  test('setActiveTrust(id) alone now ALSO moves selectedTrust', async () => {
    await mount();
    expect(authApi.selectedTrust?.trust_id).toBe('trust_family');
    await act(async () => {
      authApi.setActiveTrust('trust_children');
    });
    expect(authApi.activeTrustId).toBe('trust_children');
    expect(authApi.selectedTrust?.trust_id).toBe('trust_children');
    expect(localStorage.getItem('selected_trust_id')).toBe('trust_children');
  });

  test('setSelectedTrust(trust) alone now ALSO moves activeTrustId + its key', async () => {
    await mount();
    expect(authApi.activeTrustId).toBe('trust_family');
    await act(async () => {
      authApi.setSelectedTrust(TRUST_B);
    });
    expect(authApi.selectedTrust?.trust_id).toBe('trust_children');
    expect(authApi.activeTrustId).toBe('trust_children');
    expect(localStorage.getItem('activeTrustId_user_williams')).toBe('trust_children');
  });
});
