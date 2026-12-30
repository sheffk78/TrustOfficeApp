/**
 * useLegalFacts — React hook that loads legal facts for the selected trust.
 *
 * Returns:
 *   { data, loading, error, getFact, confirmFact, rejectFact, refresh }
 *
 * 404 or missing endpoint → data === null (chips don't render).
 */
import { useState, useEffect, useCallback } from 'react';
import {
  fetchLegalFacts,
  confirmLegalFact,
  rejectLegalFact,
  getLegalFact,
} from '@/services/legalFacts';
import useTrustScopedRequest from '@/hooks/useTrustScopedRequest';

export function useLegalFacts(trustId) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const beginRequest = useTrustScopedRequest(trustId);

  const refresh = useCallback(async () => {
    if (!trustId) {
      setData(null);
      setLoading(false);
      return;
    }
    // Guarded: switching A → B fires a second load, and A's response may land
    // last. Without this, A's facts paint under B's trust — the same race the
    // pages fixed, one level up. This hook is the only trust-scoped read
    // SettingsPage performs, so it carried the risk for that whole page.
    const isCurrent = beginRequest('legal-facts');
    setLoading(true);
    setError(null);
    try {
      const result = await fetchLegalFacts(trustId);
      if (!isCurrent()) return;
      setData(result);
    } catch (e) {
      if (!isCurrent()) return;
      setError(e.message || 'Failed to load legal facts');
      setData(null);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  }, [trustId, beginRequest]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const getFact = useCallback(
    (fieldKey) => getLegalFact(data, fieldKey),
    [data]
  );

  const confirmFact = useCallback(
    async (fieldKey) => {
      if (!trustId || !fieldKey) return;
      const result = await confirmLegalFact(trustId, fieldKey);
      await refresh();
      return result;
    },
    [trustId, refresh]
  );

  const rejectFact = useCallback(
    async (fieldKey) => {
      if (!trustId || !fieldKey) return;
      const result = await rejectLegalFact(trustId, fieldKey);
      await refresh();
      return result;
    },
    [trustId, refresh]
  );

  return { data, loading, error, getFact, confirmFact, rejectFact, refresh };
}
