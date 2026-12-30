// P2a stale-RESPONSE guard — useStructuresData (Entities & Relationships).
//
// Before P2a, loadData / loadSeparationData / handleLoadMoreEntities had no
// guard: a slow entities/relationships response for trust A arriving after
// the user switched to trust B overwrote the page with A's people while the
// shell named B — no error shown.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's data is what remains.
import { renderHook, act } from '@testing-library/react';

jest.mock('@/utils/sharedImports', () => ({
  fetchWithAuth: jest.fn(),
  toast: { success: jest.fn(), error: jest.fn() },
  showError: jest.fn(),
}));

import { fetchWithAuth } from '@/utils/sharedImports';
import { useStructuresData } from '../useStructuresData';

const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust" };

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
function ok(body) { return { ok: true, status: 200, json: async () => body }; }

const renderStructures = (initial) => renderHook(
  ({ t }) => useStructuresData({
    selectedTrust: t, trusts: [TRUST_A, TRUST_B], viewMode: 'per-trust',
    activeTab: 'entities', setSearchParams: jest.fn(),
  }),
  { initialProps: { t: initial } }
);

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('useStructuresData — late response for trust A must not overwrite trust B', () => {
  test('entities + relationships: A resolves late, B remains', async () => {
    const aEnt = deferred(); const aRel = deferred();
    const bEnt = deferred(); const bRel = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.startsWith('/entities?') && url.includes('trust_family')) return aEnt.promise;
      if (url.startsWith('/entity-relationships?') && url.includes('trust_family')) return aRel.promise;
      if (url.startsWith('/entities?') && url.includes('trust_children')) return bEnt.promise;
      if (url.startsWith('/entity-relationships?') && url.includes('trust_children')) return bRel.promise;
      return Promise.resolve(ok({ items: [] }));
    });

    const { result, rerender } = renderStructures(TRUST_A);
    await act(async () => {});

    rerender({ t: TRUST_B });
    await act(async () => {});

    await act(async () => {
      bEnt.resolve(ok({ items: [{ id: 'kid', name: 'Child' }], total: 1 }));
      bRel.resolve(ok({ items: [{ id: 'rel-b' }] }));
    });
    await act(async () => {});
    expect(result.current.entities.map(e => e.id)).toEqual(['kid']);
    expect(result.current.relationships.map(r => r.id)).toEqual(['rel-b']);

    await act(async () => {
      aEnt.resolve(ok({ items: [{ id: 'parent', name: 'Parent' }], total: 1 }));
      aRel.resolve(ok({ items: [{ id: 'rel-a' }] }));
    });
    await act(async () => {});

    expect(result.current.entities.map(e => e.id)).toEqual(['kid']);
    expect(result.current.entitiesTotal).toBe(1);
    expect(result.current.relationships.map(r => r.id)).toEqual(['rel-b']);
  });

  test('separation dashboard: A resolves late, B remains', async () => {
    const aReq = deferred(); const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/transactions/separation-dashboard') && url.includes('trust_family')) return aReq.promise;
      if (url.includes('/transactions/separation-dashboard') && url.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({ items: [], total: 0 }));
    });

    const { result, rerender } = renderHook(
      ({ t, tab }) => useStructuresData({
        selectedTrust: t, trusts: [TRUST_A, TRUST_B], viewMode: 'per-trust',
        activeTab: tab, setSearchParams: jest.fn(),
      }),
      { initialProps: { t: TRUST_A, tab: 'separation' } }
    );
    await act(async () => {});

    rerender({ t: TRUST_B, tab: 'separation' });
    await act(async () => {});

    await act(async () => { bReq.resolve(ok({ trust_id: 'trust_children', window: 90 })); });
    await act(async () => {});
    expect(result.current.separationData.trust_id).toBe('trust_children');

    await act(async () => { aReq.resolve(ok({ trust_id: 'trust_family', window: 90 })); });
    await act(async () => {});

    expect(result.current.separationData.trust_id).toBe('trust_children');
    expect(result.current.sepLoading).toBe(false);
  });

  test('a late "load more" for A does not splice A\'s people into B\'s list', async () => {
    // B loads fully, then A's slow load-more resolves: B's list must be intact.
    const moreA = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('skip=') && url.includes('trust_family')) return moreA.promise;
      if (url.startsWith('/entities?') && url.includes('trust_children')) {
        return Promise.resolve(ok({ items: [{ id: 'kid', name: 'Child' }], total: 2 }));
      }
      if (url.startsWith('/entity-relationships?')) return Promise.resolve(ok({ items: [] }));
      return Promise.resolve(ok({ items: [] }));
    });

    // Start in A, trigger load-more (in flight for A), then switch to B.
    const { result, rerender } = renderStructures(TRUST_A);
    await act(async () => {});
    let morePromise;
    await act(async () => { morePromise = result.current.handleLoadMoreEntities(); });

    rerender({ t: TRUST_B });
    await act(async () => {});
    expect(result.current.entities.map(e => e.id)).toEqual(['kid']);

    await act(async () => {
      moreA.resolve(ok({ items: [{ id: 'parent-late', name: 'Parent (late)' }], total: 9 }));
      await morePromise;
    });
    await act(async () => {});

    expect(result.current.entities.map(e => e.id)).toEqual(['kid']);
    expect(result.current.entitiesTotal).toBe(2);
  });
});
