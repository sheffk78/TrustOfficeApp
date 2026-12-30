import { useCallback, useMemo, useRef } from 'react';

/**
 * useTrustScopedRequest — one guard for every trust-scoped fetch.
 *
 * THE BUG THIS EXISTS TO PREVENT
 * ------------------------------
 * The app is "one active trust, many pages". Each page fetches data for
 * whatever `activeTrustId` is at the moment the request is *sent*. When the
 * user switches trusts, two things race:
 *
 *   1. the old request is already in flight, and
 *   2. a new request starts for the new trust.
 *
 * If nothing orders the responses, the old one can land last and paint trust
 * A's figures under trust B's name — with no error anywhere in the UI. In a
 * legal product that is a record-integrity failure, not a cosmetic glitch:
 * the user believes they are reading a document about the trust they are
 * looking at, and they are not.
 *
 * Callers previously copied this logic per file (`cancelled` flags, ad-hoc
 * sequence counters). Copies drift, and a drifted guard is silently no guard.
 *
 * WHY A SEQUENCE AND NOT `cancelled` IN AN EFFECT CLEANUP
 * -------------------------------------------------------
 * Effect cleanups cannot cover loaders invoked *imperatively* (retry after a
 * dismiss, save-then-reload, "load more"). Those run outside the effect that
 * would have cleaned them up. A monotonic counter is correct for both paths
 * because it only ever asks "am I still the newest?", and the answer is
 * independent of how the request was started.
 *
 * USE
 * ---
 *   const beginRequest = useTrustScopedRequest(selectedTrust?.trust_id);
 *   const load = useCallback(async () => {
 *     const isCurrent = beginRequest();
 *     const res = await fetchWithAuth(`/thing?trust_id=${trustId}`);
 *     if (!isCurrent()) return;          // after EVERY await, including catch
 *     setData(await res.json());
 *   }, [trustId, beginRequest]);
 *
 * `isCurrent()` must be checked after each await (and in catch/finally),
 * because the trust can change during any of them — this is the single
 * mistake that makes a guard look present but do nothing.
 *
 * @param {string|null|undefined} trustId - the trust the caller is rendering.
 * @returns {(kind?: string) => () => boolean} beginRequest(kind) -> isCurrent
 */
export default function useTrustScopedRequest(trustId) {
  const reqSeq = useRef({});
  // The trust the newest committed render belongs to. Bumped whenever the
  // caller's trustId changes, so a response for a previous trust is dropped
  // even when no new request was issued (e.g. a loader short-circuits on a
  // null id or a still-loading list and returns before fetching).
  const trustSeq = useRef(0);
  const lastTrust = useRef(trustId);

  if (lastTrust.current !== trustId) {
    lastTrust.current = trustId;
    trustSeq.current += 1;
  }

  const beginRequest = useCallback((kind = 'default') => {
    const seq = (reqSeq.current[kind] || 0) + 1;
    reqSeq.current[kind] = seq;
    const tSeq = trustSeq.current;
    return () => seq === reqSeq.current[kind] && tSeq === trustSeq.current;
  }, []);

  return useMemo(() => beginRequest, [beginRequest]);
}
