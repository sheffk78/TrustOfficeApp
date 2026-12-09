/**
 * legalFacts — isolated service module for the legal-facts confirm-chip API.
 *
 * Contract:
 *   GET  /api/trusts/{trust_id}/legal-facts
 *   POST /api/trusts/{trust_id}/legal-facts/{field_key}/confirm
 *   POST /api/trusts/{trust_id}/legal-facts/{field_key}/reject
 *
 * Behavior:
 *   - 404/absence returns null (chips don't render → FE can merge before BE).
 *   - In-memory cache with 60-second TTL.
 *   - Errors are swallowed to console; callers see null so UI stays intact.
 */
import { fetchWithAuth } from '@/utils/api';

const _cache = new Map();
const CACHE_TTL_MS = 60_000;

function cacheKey(trustId) {
  return `legal-facts-${trustId}`;
}

export async function fetchLegalFacts(trustId) {
  if (!trustId) return null;
  const key = cacheKey(trustId);
  const cached = _cache.get(key);
  if (cached && Date.now() - cached.ts < CACHE_TTL_MS) {
    return cached.data;
  }
  try {
    const res = await fetchWithAuth(`/trusts/${trustId}/legal-facts`);
    if (res.status === 404) {
      _cache.set(key, { ts: Date.now(), data: null });
      return null;
    }
    if (!res.ok) {
      // eslint-disable-next-line no-console
      console.error('Legal facts fetch failed:', res.status);
      _cache.set(key, { ts: Date.now(), data: null });
      return null;
    }
    const data = await res.json();
    _cache.set(key, { ts: Date.now(), data });
    return data;
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('Legal facts fetch error:', err);
    return null;
  }
}

export function getLegalFact(data, fieldKey) {
  if (!data?.facts) return null;
  return data.facts.find((f) => f.field_key === fieldKey) || null;
}

export async function confirmLegalFact(trustId, fieldKey) {
  if (!trustId || !fieldKey) return null;
  try {
    const res = await fetchWithAuth(`/trusts/${trustId}/legal-facts/${fieldKey}/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });
    _cache.delete(cacheKey(trustId));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || `Confirm failed (${res.status})`);
    }
    return await res.json();
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('Confirm legal fact error:', err);
    throw err;
  }
}

export async function rejectLegalFact(trustId, fieldKey) {
  if (!trustId || !fieldKey) return null;
  try {
    const res = await fetchWithAuth(`/trusts/${trustId}/legal-facts/${fieldKey}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
    });
    _cache.delete(cacheKey(trustId));
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || `Reject failed (${res.status})`);
    }
    return await res.json();
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('Reject legal fact error:', err);
    throw err;
  }
}

export function invalidateLegalFactsCache(trustId) {
  if (trustId) _cache.delete(cacheKey(trustId));
}
