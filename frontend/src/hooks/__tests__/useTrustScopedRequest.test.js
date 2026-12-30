import { renderHook, act } from '@testing-library/react';
import useTrustScopedRequest from '../useTrustScopedRequest';

/**
 * These tests assert the guard DROPS stale work. Each one fails if the guard
 * is removed, which is the only thing that makes a guard test worth having.
 */
describe('useTrustScopedRequest', () => {
  it('keeps the newest request current and supersedes the older one', () => {
    const { result } = renderHook(() => useTrustScopedRequest('t_1'));
    const begin = result.current;

    const first = begin('load');
    expect(first()).toBe(true);

    const second = begin('load');
    expect(second()).toBe(true);
    // The defining assertion: the earlier request is no longer current.
    expect(first()).toBe(false);
  });

  it('keeps independent kinds independent (two loaders do not evict each other)', () => {
    const { result } = renderHook(() => useTrustScopedRequest('t_1'));
    const begin = result.current;

    const dash = begin('dashboard');
    const tax = begin('tax');

    // Both are the newest of their own kind, so both stay current.
    expect(dash()).toBe(true);
    expect(tax()).toBe(true);

    // Superseding one kind must not invalidate the other.
    begin('dashboard');
    expect(dash()).toBe(false);
    expect(tax()).toBe(true);
  });

  it('invalidates every in-flight request when the trust changes', () => {
    const { result, rerender } = renderHook(({ id }) => useTrustScopedRequest(id), {
      initialProps: { id: 't_1' },
    });

    const beforeSwitch = result.current('dashboard');
    expect(beforeSwitch()).toBe(true);

    // User switches trust while the request is still in flight.
    rerender({ id: 't_2' });

    // THIS is the record-integrity assertion: t_1's late response must not
    // paint over the t_2 view.
    expect(beforeSwitch()).toBe(false);
  });

  it('does not invalidate in-flight work on an unrelated re-render', () => {
    const { result, rerender } = renderHook(({ id, tick }) => {
      // tick is unused by the hook; it only forces a re-render with the same trust
      return useTrustScopedRequest(id);
    }, { initialProps: { id: 't_1', tick: 0 } });

    const inflight = result.current('load');
    rerender({ id: 't_1', tick: 1 });

    expect(inflight()).toBe(true);
  });
});
