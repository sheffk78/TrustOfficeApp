// P2a stale-RESPONSE guard — useDashboardData.
//
// Distinct from useDashboardData.stale-trust.test.js (stale SELECTION: the
// selected trust no longer exists -> self-heal). Here the selection is valid
// at all times; the failure is a slow response for trust A that arrives AFTER
// the user switched to trust B. Before P2a the late A payload overwrote B's
// dashboard / deadlines / briefing with no error — the user saw another
// trust's numbers under B's name.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's data is what remains.
import { renderHook, act } from '@testing-library/react';

// The hook reads useAuth(); we drive `selectedTrust` through a mutable
// variable (mock-prefixed: Jest hoists jest.mock above this `let`, and the
// factory may only reference mock* names) so rerender() simulates the user
// switching trusts.
let mockAuthState;
jest.mock('@/context/AuthContext', () => ({
  useAuth: () => mockAuthState,
}));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('@/utils/errors', () => ({ showError: jest.fn() }));
jest.mock('@/utils/analytics', () => ({ trackPurchaseConversion: jest.fn() }));
jest.mock('react-router-dom', () => ({
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
}));

import { fetchWithAuth } from '@/utils/api';
import { useDashboardData } from '../useDashboardData';

const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust" };

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}

function ok(body) { return { ok: true, status: 200, json: async () => body }; }

const authFor = (selectedTrust) => ({
  user: { user_id: 'u1' },
  selectedTrust,
  trusts: [TRUST_A, TRUST_B],
  trustsLoading: false,
  loadTrusts: jest.fn(),
  seedDemoData: jest.fn(),
  subscription: { is_active: true },
});

beforeEach(() => {
  jest.clearAllMocks();
  fetchWithAuth.mockReset();
});

describe('useDashboardData — late response for trust A must not overwrite trust B', () => {
  test('dashboard payload: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.startsWith('/dashboard?trust_id=trust_family')) return aReq.promise;
      if (url.startsWith('/dashboard?trust_id=trust_children')) return bReq.promise;
      return Promise.resolve(ok({ upcoming: [], briefing: [] }));
    });

    mockAuthState = authFor(TRUST_A);
    const { result, rerender } = renderHook(() => useDashboardData());

    // A's dashboard request is in flight.
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/dashboard?trust_id=trust_family');

    // User switches to trust B; B's request goes out.
    mockAuthState = authFor(TRUST_B);
    rerender();
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/dashboard?trust_id=trust_children');

    // B resolves first.
    await act(async () => { bReq.resolve(ok({ trust_name: "Williams Children's Trust", kpi: { children: 1 } })); });
    await act(async () => {});
    expect(result.current.dashboard.trust_name).toBe("Williams Children's Trust");

    // A resolves LATE.
    await act(async () => { aReq.resolve(ok({ trust_name: 'Williams Family Trust', kpi: { family: 1 } })); });
    await act(async () => {});

    // B's data is what remains.
    expect(result.current.dashboard.trust_name).toBe("Williams Children's Trust");
    expect(result.current.dashboard.kpi).toEqual({ children: 1 });
  });

  test('tax deadlines: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/tax-calendar/upcoming') && url.includes('trust_family')) return aReq.promise;
      if (url.includes('/tax-calendar/upcoming') && url.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({ briefing: [], upcoming: [] }));
    });

    mockAuthState = authFor(TRUST_A);
    const { result, rerender } = renderHook(() => useDashboardData());
    await act(async () => {});

    mockAuthState = authFor(TRUST_B);
    rerender();
    await act(async () => {});

    await act(async () => { bReq.resolve(ok({ upcoming: [{ id: 'b1', title: 'Children Q1' }] })); });
    await act(async () => {});
    expect(result.current.taxDeadlines.map(d => d.id)).toEqual(['b1']);

    await act(async () => { aReq.resolve(ok({ upcoming: [{ id: 'a1', title: 'Family Q1' }] })); });
    await act(async () => {});

    expect(result.current.taxDeadlines.map(d => d.id)).toEqual(['b1']);
  });

  test('weekly briefing: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/ai/weekly-briefing') && url.includes('trust_family')) return aReq.promise;
      if (url.includes('/ai/weekly-briefing') && url.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({ upcoming: [] }));
    });

    mockAuthState = authFor(TRUST_A);
    const { result, rerender } = renderHook(() => useDashboardData());
    await act(async () => {});

    mockAuthState = authFor(TRUST_B);
    rerender();
    await act(async () => {});

    await act(async () => { bReq.resolve(ok({ briefing: [{ id: 'b-brief' }] })); });
    await act(async () => {});
    expect(result.current.weeklyBriefing.map(x => x.id)).toEqual(['b-brief']);

    await act(async () => { aReq.resolve(ok({ briefing: [{ id: 'a-brief' }] })); });
    await act(async () => {});

    expect(result.current.weeklyBriefing.map(x => x.id)).toEqual(['b-brief']);
  });

  test('a late 404 for A does not trigger stale-selection reconcile against B', async () => {
    // The late-response guard must sit BEFORE reconcileStaleTrust, otherwise a
    // late A 404 could fire trust_selection_invalidated while B is active.
    const aReq = deferred();
    const realDispatch = window.dispatchEvent;
    const dispatched = [];
    window.dispatchEvent = (evt) => { dispatched.push(evt); return true; };

    try {
      fetchWithAuth.mockImplementation((url) => {
        if (url.startsWith('/dashboard?trust_id=trust_family')) return aReq.promise;
        return Promise.resolve(ok({}));
      });

      mockAuthState = authFor(TRUST_A);
      const { rerender } = renderHook(() => useDashboardData());
      await act(async () => {});

      mockAuthState = authFor(TRUST_B);
      rerender();
      await act(async () => {});

      await act(async () => { aReq.resolve({ ok: false, status: 404, json: async () => ({}) }); });
      await act(async () => {});

      expect(dispatched.filter(e => e && e.type === 'trust_selection_invalidated')).toHaveLength(0);
    } finally {
      window.dispatchEvent = realDispatch;
    }
  });
});
