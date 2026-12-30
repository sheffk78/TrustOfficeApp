/**
 * useLegalFacts — stale-response guard.
 *
 * The bug: switching trust A → B fires a second load. If A's fetch resolves
 * AFTER B's, the unguarded hook calls setData(A) and A's legal facts render
 * under B's trust. Legal facts are EIN / trustee / date fields, so this is the
 * kind of stale cross-trust leak that looks like a data-entry error.
 *
 * Proven non-vacuous: against the pre-fix hook these tests fail (A's payload
 * lands on B). Against the guarded hook they pass.
 */
import { renderHook, waitFor, act } from '@testing-library/react';
import { useLegalFacts } from '@/hooks/useLegalFacts';
import { fetchLegalFacts } from '@/services/legalFacts';

jest.mock('@/services/legalFacts', () => ({
  fetchLegalFacts: jest.fn(),
  confirmLegalFact: jest.fn(),
  rejectLegalFact: jest.fn(),
  getLegalFact: jest.fn(),
}));

/** A promise you resolve or reject by hand, so ordering is fully controlled. */
function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('useLegalFacts — stale response guard', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('ignores trust A payload that resolves after trust B', async () => {
    const a = deferred();
    const b = deferred();

    fetchLegalFacts.mockImplementation((trustId) =>
      trustId === 'trust_A' ? a.promise : b.promise
    );

    const { result, rerender } = renderHook(
      ({ trustId }) => useLegalFacts(trustId),
      { initialProps: { trustId: 'trust_A' } }
    );

    // Switch to B while A is still in flight.
    rerender({ trustId: 'trust_B' });

    // B lands first...
    await act(async () => {
      b.resolve({ trust_id: 'trust_B', ein: 'B-EIN' });
      await b.promise;
    });
    await waitFor(() => {
      expect(result.current.data).toEqual({ trust_id: 'trust_B', ein: 'B-EIN' });
    });

    // ...then A's stale payload arrives. It must NOT overwrite B.
    await act(async () => {
      a.resolve({ trust_id: 'trust_A', ein: 'A-EIN' });
      await a.promise;
    });

    expect(result.current.data).toEqual({ trust_id: 'trust_B', ein: 'B-EIN' });
    expect(result.current.data).not.toEqual({ trust_id: 'trust_A', ein: 'A-EIN' });
  });

  it('does not surface a stale error after the trust changed', async () => {
    const a = deferred();
    const b = deferred();

    fetchLegalFacts.mockImplementation((trustId) =>
      trustId === 'trust_A' ? a.promise : b.promise
    );

    const { result, rerender } = renderHook(
      ({ trustId }) => useLegalFacts(trustId),
      { initialProps: { trustId: 'trust_A' } }
    );

    rerender({ trustId: 'trust_B' });

    await act(async () => {
      b.resolve({ trust_id: 'trust_B', ein: 'B-EIN' });
      await b.promise;
    });
    await waitFor(() => expect(result.current.data).not.toBeNull());

    // A now fails, late. Its error belongs to a trust no longer displayed.
    await act(async () => {
      a.reject(new Error('network died for trust A'));
      await a.promise.catch(() => {});
    });

    expect(result.current.error).toBeNull();
    expect(result.current.data).toEqual({ trust_id: 'trust_B', ein: 'B-EIN' });
  });

  it('still loads normally for a single trust', async () => {
    fetchLegalFacts.mockResolvedValue({ trust_id: 'trust_A', ein: 'A-EIN' });

    const { result } = renderHook(() => useLegalFacts('trust_A'));

    await waitFor(() => {
      expect(result.current.data).toEqual({ trust_id: 'trust_A', ein: 'A-EIN' });
    });
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBeNull();
  });
});
