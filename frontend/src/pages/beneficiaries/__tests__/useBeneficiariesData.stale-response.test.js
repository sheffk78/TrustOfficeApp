// P2a stale-RESPONSE guard — beneficiaries data hook.
//
// Before P2a, useBeneficiariesData's loadOverviewData / loadCertificatesData
// were fully unguarded: a slow response for trust A arriving after the user
// switched to trust B overwrote overviewData/summary with A's beneficiaries
// while the shell named B — no error shown.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's data is what remains.
import { renderHook, act } from '@testing-library/react';

jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));
jest.mock('../../../utils/errors', () => ({ showError: jest.fn() }));

import { fetchWithAuth } from '@/utils/api';
import { useBeneficiariesData } from '../hooks';

const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust" };

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
function ok(body) { return { ok: true, status: 200, json: async () => body }; }

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('useBeneficiariesData — late response for trust A must not overwrite trust B', () => {
  test('overview: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/beneficiaries/dashboard') && url.includes('trust_family')) return aReq.promise;
      if (url.includes('/beneficiaries/dashboard') && url.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({ items: [] }));
    });

    const { result, rerender } = renderHook(({ t }) => useBeneficiariesData(t), { initialProps: { t: TRUST_A } });
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/beneficiaries/dashboard?trust_id=trust_family');

    rerender({ t: TRUST_B });
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/beneficiaries/dashboard?trust_id=trust_children');

    await act(async () => { bReq.resolve(ok({ trust_id: 'trust_children', beneficiaries: [{ id: 'kid' }] })); });
    await act(async () => {});
    expect(result.current.overviewData.beneficiaries.map(b => b.id)).toEqual(['kid']);

    await act(async () => { aReq.resolve(ok({ trust_id: 'trust_family', beneficiaries: [{ id: 'parent' }] })); });
    await act(async () => {});

    expect(result.current.overviewData.trust_id).toBe('trust_children');
    expect(result.current.overviewData.beneficiaries.map(b => b.id)).toEqual(['kid']);
  });

  test('certificates summary: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/trust-units/summary') && url.includes('trust_family')) return aReq.promise;
      if (url.includes('/trust-units/summary') && url.includes('trust_children')) return bReq.promise;
      return Promise.resolve(ok({ beneficiaries: [] }));
    });

    const onSummaryLoaded = jest.fn();
    const { result, rerender } = renderHook(
      ({ t }) => useBeneficiariesData(t, onSummaryLoaded),
      { initialProps: { t: TRUST_A } }
    );
    await act(async () => {});

    rerender({ t: TRUST_B });
    await act(async () => {});

    await act(async () => { bReq.resolve(ok({ trust_id: 'trust_children', total_units: 200 })); });
    await act(async () => {});
    expect(result.current.summary.total_units).toBe(200);

    await act(async () => { aReq.resolve(ok({ trust_id: 'trust_family', total_units: 100 })); });
    await act(async () => {});

    expect(result.current.summary.total_units).toBe(200);
    // The late A summary must not leak to the consumer via the callback either.
    expect(onSummaryLoaded).not.toHaveBeenCalledWith(expect.objectContaining({ total_units: 100 }));
  });

  test('a late error toast for A is not surfaced while B is active', async () => {
    const { showError } = require('../../../utils/errors');
    const aReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('trust_family')) return aReq.promise;
      return Promise.resolve(ok({}));
    });

    const { rerender } = renderHook(({ t }) => useBeneficiariesData(t), { initialProps: { t: TRUST_A } });
    await act(async () => {});

    rerender({ t: TRUST_B });
    await act(async () => {});

    await act(async () => { aReq.resolve({ ok: false, status: 500, json: async () => ({ detail: 'A blew up' }) }); });
    await act(async () => {});

    expect(showError).not.toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ detail: 'A blew up' }), expect.anything());
  });
});
