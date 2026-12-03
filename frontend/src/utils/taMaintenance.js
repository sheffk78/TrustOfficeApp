/**
 * Trust Assistant maintenance state (owner decision 2026-12-02).
 *
 * Single source of truth for the Trust Assistant maintenance flag published
 * by the backend at GET /api/config/public:
 *   { "trust_assistant": { "maintenance": bool, "message": string } }
 *
 * FALLBACK POLICY (documented choice): when the endpoint is unreachable,
 * times out, returns a non-2xx status, is malformed, or the flag is absent,
 * maintenance is FALSE and the UI keeps current behavior. Rationale: until
 * the backend lane ships /api/config/public a maintenance=TRUE default would
 * wall off a healthy product. Only an explicit `"maintenance": true` turns
 * maintenance on; the message falls back to TA_FALLBACK_MESSAGE when the
 * endpoint sends an empty/absent message.
 *
 * Consumers:
 *  - React components: useTrustAssistantMaintenance() from
 *    context/TrustAssistantMaintenanceContext (safe default = normal UI).
 *  - Non-React modules (utils/actions.js): synchronous isTaMaintenanceActive().
 */
import { API } from './api';

export const TA_FALLBACK_MESSAGE =
  "Trust Assistant is under maintenance — we're making it smarter and safer. Back shortly.";
export const TA_FALLBACK_BYLINE = '— The TrustOffice Team';

// maintenance=false + resolved=false until the first fetch settles; resolved
// is what gates auto-send paths that must never race the config fetch.
const INITIAL_STATE = { maintenance: false, message: '', resolved: false };
let state = INITIAL_STATE;
let fetchPromise = null;
const listeners = new Set();

/** Current state snapshot: { maintenance, message, resolved }. */
export const getTaMaintenance = () => state;

/** Synchronous check for non-React consumers. */
export const isTaMaintenanceActive = () => state.maintenance;

/** Subscribe to state changes; returns an unsubscribe function. */
export function subscribeTaMaintenance(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function setState(next) {
  state = next;
  listeners.forEach((listener) => listener(next));
}

/**
 * Normalize a GET /api/config/public payload. Pure and total:
 * anything missing/malformed => { maintenance: false, message: '' }.
 */
export function normalizeTaConfig(data) {
  const ta = data && typeof data === 'object' ? data.trust_assistant : null;
  if (!ta || typeof ta !== 'object') return { maintenance: false, message: '' };
  // Strict === true so absent/"false"/gibberish never enables maintenance.
  const maintenance = ta.maintenance === true;
  const message = typeof ta.message === 'string' && ta.message.trim()
    ? ta.message.trim()
    : '';
  return { maintenance, message };
}

/**
 * Fetch (once per successful load) the public config and update the store.
 * Failure path is cached as maintenance=false for this settled promise, but
 * the memoized promise is cleared so a later consumer mount retries — the
 * backend lane may ship the endpoint after the SPA has already loaded.
 */
export function fetchTaMaintenance() {
  if (fetchPromise) return fetchPromise;
  fetchPromise = fetch(`${API}/config/public`)
    .then((res) => {
      if (!res || !res.ok) {
        throw new Error(`config/public HTTP ${res ? res.status : 'no response'}`);
      }
      return res.json();
    })
    .then((data) => {
      const next = { ...normalizeTaConfig(data), resolved: true };
      setState(next);
      return next;
    })
    .catch(() => {
      // Graceful fallback (documented above): unreachable/malformed endpoint
      // keeps the current UI — maintenance stays false, nothing changes.
      const next = { maintenance: false, message: '', resolved: true };
      setState(next);
      fetchPromise = null; // allow a retry on a later mount
      return next;
    });
  return fetchPromise;
}

/** Test-only: restore the pre-fetch state between test cases. */
export function resetTaMaintenanceState() {
  state = INITIAL_STATE;
  fetchPromise = null;
  listeners.clear();
}
