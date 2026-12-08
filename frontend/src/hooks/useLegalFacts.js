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

export function useLegalFacts(trustId) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const refresh = useCallback(async () => {
    if (!trustId) {
      setData(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const result = await fetchLegalFacts(trustId);
      setData(result);
    } catch (e) {
      setError(e.message || 'Failed to load legal facts');
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [trustId]);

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
