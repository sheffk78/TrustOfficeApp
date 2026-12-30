import { createContext, useContext, useState, useCallback, useEffect, useRef } from 'react';
import { reportErrorToBackend } from '@/utils/errors';
// Single-flight 401 recovery (2026-11-01 session-kickout fix): checkAuth and
// loadTrustsInternal share the ONE refresh promise from api.js — two parallel
// 401s must produce exactly ONE POST /auth/refresh. Retry headers must be
// FRESHLY BUILT after the refresh (council F9): the pre-refresh token is
// expired — a cached/stale closure of getAuthHeaders() would retry with the
// same dead token.
import { attemptSessionRefresh } from '@/utils/api';

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL || 'https://api.trustoffice.app';
const API = `${BACKEND_URL}/api`;

const AuthContext = createContext(null);
export { AuthContext };

const PRIMARY_ADMIN_EMAIL = 'contact@trustoffice.app';

// ==================== Auth helpers ====================

// Helper to get auth headers including localStorage token as fallback
const getAuthHeaders = () => {
  const token = localStorage.getItem('auth_token');
  if (token) {
    return { 'Authorization': `Bearer ${token}` };
  }
  return {};
};

// Check if we have a token to validate (synchronous check)
const hasStoredToken = () => {
  return localStorage.getItem('auth_token') !== null;
};

// Public routes that don't require authentication (mirrors App.js routes
// that are NOT wrapped in ProtectedRoute / SubscriptionProtectedRoute).
// A 401 from /auth/me on these pages is expected (visitor with a stale token)
// and must NOT be reported as a 'major' auth_check error.
const PUBLIC_PAGES = [
  '/',
  '/login',
  '/signup',
  '/register',
  '/wingpoint',
  '/connect/wingpoint',
  '/pricing',
  '/affiliate',
  '/help',
  '/about',
  '/forgot-password',
  '/reset-password',
  '/successor-access',
  '/trust-governance-offer',
  '/auth/callback',
  '/auth/google/callback',
];

const isPublicPage = (pathname) => {
  return PUBLIC_PAGES.some(p => {
    if (p === '/') return pathname === '/';
    // /successor-access has a :token param, so use startsWith
    return pathname === p || pathname.startsWith(p + '/') || pathname.startsWith(p);
  });
};

// Named predicate: is the given email the primary admin?
const isPrimaryAdmin = (email) => {
  return Boolean(email) && email.toLowerCase() === PRIMARY_ADMIN_EMAIL;
};

// Named predicate: are we currently on an OAuth callback route?
const isOAuthCallbackRoute = () => {
  const hash = window.location.hash;
  const pathname = window.location.pathname;
  return (
    (hash && hash.includes('session_id=')) ||
    pathname === '/auth/callback' ||
    pathname === '/auth/google/callback'
  );
};

// Named predicate: has the auth check already completed with a known user?
const isAuthCheckAlreadyDone = (authCheckComplete, user) => {
  return authCheckComplete && Boolean(user);
};

// Canonical admin override subscription state
const buildAdminSubscriptionState = () => ({
  is_active: true,
  is_read_only: false,
  status: 'active',
  plan_type: 'forever_free',
  is_trial: false,
  trust_count: 0,
  trust_limit: 999,
  needs_upgrade: false,
});

// Default subscription state used on API error so the app doesn't hang
const DEFAULT_ERROR_SUBSCRIPTION = Object.freeze({
  is_active: false,
  is_read_only: true,
  trust_count: 0,
  trust_limit: 0,
  needs_upgrade: false,
});

// Apply the error subscription state to the setters
const applyErrorSubscriptionState = (setSubscription, setSubscriptionExpired, setIsReadOnly) => {
  setSubscription({ ...DEFAULT_ERROR_SUBSCRIPTION });
  setSubscriptionExpired(true);
  setIsReadOnly(true);
};

// Parse a fetch response as JSON, tolerant of empty bodies (mobile-friendly).
// Returns `{}` for empty bodies; throws Error('Invalid server response') on bad JSON.
const parseJsonResponse = async (response) => {
  const responseText = await response.text();
  if (!responseText) {
    return {};
  }
  try {
    return JSON.parse(responseText);
  } catch (e) {
    throw new Error('Invalid server response');
  }
};

// ==================== useAuthActions hook ====================
// Encapsulates the auth action callbacks (login/register/logout/exchange/seed)
// so the AuthProvider component body stays flat and readable.

const useAuthActions = ({
  setUser,
  setTrusts,
  setSelectedTrust,
  setActiveTrustId,
  user,
  loadTrustsInternal,
  resetExplicitSelection,
}) => {
  const login = useCallback(async (email, password) => {
    // Use a simple fetch approach that works reliably on mobile
    const url = `${API}/auth/login`;
    const body = JSON.stringify({ email, password });

    try {
      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Accept': 'application/json'
        },
        credentials: 'include',
        body: body
      });

      const data = await parseJsonResponse(response);

      if (!response.ok) {
        throw new Error(data.detail || 'Login failed');
      }

      // Store token in localStorage
      if (data.token) {
        localStorage.setItem('auth_token', data.token);
      }
      // Session hygiene (2026-10-02): a previous user's org-view session
      // (banner + trust selection keyed on sessionStorage) must never leak
      // into a fresh login in the same tab.
      sessionStorage.removeItem('org_view_data');
      setUser(data.user);
      return data;
    } catch (error) {
      reportErrorToBackend(error, { operation: 'auth_login', page: window.location.pathname, severity: 'major' });
      throw error;
    }
  }, [setUser]);

  const register = useCallback(async (email, password, name) => {
    // DISABLED (checkout-first model): free account registration is gone.
    // Kept as a hard stop so any stale caller fails loudly instead of
    // silently re-opening a free-registration path.
    throw new Error('Direct signup is disabled. TrustOffice is subscribe-first — please choose a plan at /pricing.');
  }, []);

  const logout = useCallback(async () => {
    try {
      await fetch(`${API}/auth/logout`, {
        method: 'POST',
        credentials: 'include',
        headers: getAuthHeaders()
      });
    } catch (error) {
      console.error('Logout error:', error);
    }

    localStorage.removeItem('auth_token');
    localStorage.removeItem('selected_trust_id');
    const userId = user?.id || user?.user_id || user?.email;
    if (userId) {
      localStorage.removeItem(`activeTrustId_${userId}`);
    }
    // Session hygiene (2026-10-02): an org-view session (banner + selection)
    // must not survive logout in this tab.
    sessionStorage.removeItem('org_view_data');
    setUser(null);
    setTrusts([]);
    setSelectedTrust(null);
    setActiveTrustId(null);
    // P2a: logout clears both persisted keys, so nothing of this user's
    // selection is "explicit" anymore — reset the provenance flag so it
    // cannot leak into the next user who logs in within this same tab and
    // outrank THEIR persisted active trust.
    if (resetExplicitSelection) resetExplicitSelection();
  }, [setUser, setTrusts, setSelectedTrust, setActiveTrustId, user, resetExplicitSelection]);

  const exchangeAuthCode = useCallback(async (code) => {
    // Security: Exchange one-time authorization code for JWT.
    // This replaces the old JWT-in-URL OAuth flow and the session_id (Emergent) flow.
    const response = await fetch(`${API}/auth/session`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ code })
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.detail || 'Auth code exchange failed');
    }

    const data = await response.json();

    // Security: Store token in localStorage for Authorization header fallback.
    // The HttpOnly session_cookie is also set by the backend response.
    if (data.token) {
      localStorage.setItem('auth_token', data.token);
    }

    setUser(data.user);
    return data;
  }, [setUser]);

  const seedDemoData = useCallback(async () => {
    try {
      const response = await fetch(`${API}/demo/seed`, {
        method: 'POST',
        credentials: 'include',
        headers: getAuthHeaders()
      });

      if (response.ok) {
        const result = await response.json();
        await loadTrustsInternal();
        return result;
      }
      return { seeded: false, message: 'Request failed' };
    } catch (error) {
      console.error('Failed to seed demo data:', error);
      return { seeded: false, message: error.message };
    }
  }, [loadTrustsInternal]);

  return { login, register, logout, exchangeAuthCode, seedDemoData };
};

// ─── useSubscriptionState: extracted from AuthProvider ──────────────
// Encapsulates subscription state loading + admin override logic.
//
// Resilience: A paid user with an active subscription should NEVER be locked
// out of saving because of a transient network issue. To that end:
//   1. Transient API failures (non-401/403) are retried up to 2 times with
//      a 1.5s delay before falling back.
//   2. On retry exhaustion, if we have a previously-cached active subscription
//      state, we keep it instead of forcing read-only mode (soft fallback).
//      Only the very first load (no cached state) falls back to read-only.
//   3. If the user ends up read-only due to an API error (not a genuine
//      expired/inactive subscription), a 60s periodic re-check timer keeps
//      retrying. When it succeeds and shows the user is active, write access
//      is automatically restored.

const SUBSCRIPTION_MAX_RETRIES = 2;
const SUBSCRIPTION_RETRY_DELAY_MS = 1500;
const SUBSCRIPTION_RECHECK_INTERVAL_MS = 60000;

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Fetch the subscription state once. Returns { state, status } where:
//   - status: 'ok' (200 response) | 'auth' (401/403) | 'error' (anything else)
//   - state:  parsed JSON body on 'ok', null otherwise
const fetchSubscriptionStateOnce = async () => {
  const response = await fetch(`${API}/subscription/state`, {
    credentials: 'include',
    headers: getAuthHeaders(),
  });

  if (response.ok) {
    const state = await response.json();
    return { state, status: 'ok' };
  }

  if (response.status === 401 || response.status === 403) {
    return { state: null, status: 'auth' };
  }

  // Any other non-ok status (500, 502, 503, timeout-as-500, etc.) is transient.
  return { state: null, status: 'error' };
};

const useSubscriptionState = ({ setSubscription, setSubscriptionExpired, setIsReadOnly }) => {
  // Refs survive re-renders without being stale inside async callbacks.
  const lastGoodStateRef = useRef(null);   // most recent successful state
  const recheckTimerRef = useRef(null);      // 60s periodic re-check interval id
  const isReadOnlyDueToErrorRef = useRef(false); // true only when read-only is from API failure, not genuine expiry

  // Apply a successful subscription state to all setters + cache it.
  const applyGoodSubscriptionState = useCallback((state) => {
    lastGoodStateRef.current = state;
    isReadOnlyDueToErrorRef.current = false;
    setSubscription(state);
    setSubscriptionExpired(!state.is_active);
    setIsReadOnly(state.is_read_only);
    // A successful load means any periodic re-check can stop.
    if (recheckTimerRef.current) {
      clearInterval(recheckTimerRef.current);
      recheckTimerRef.current = null;
    }
  }, [setSubscription, setSubscriptionExpired, setIsReadOnly]);

  // Start (or restart) the 60s periodic re-check timer. Used only when the
  // user has been forced into read-only mode by an API error.
  const startPeriodicRecheck = useCallback((userEmail) => {
    // Don't stack timers
    if (recheckTimerRef.current) return;
    recheckTimerRef.current = setInterval(() => {
      // Fire-and-forget; loadSubscriptionState handles the retry/fallback logic
      loadSubscriptionStateRef.current(userEmail);
    }, SUBSCRIPTION_RECHECK_INTERVAL_MS);
  }, []);

  // Keep a ref to loadSubscriptionState so the interval always calls the latest
  // version without re-creating the interval on every render.
  const loadSubscriptionStateRef = useRef(null);

  const loadSubscriptionState = useCallback(async (userEmail = null) => {
    // ADMIN OVERRIDE: If user is primary admin, always grant full access
    if (isPrimaryAdmin(userEmail)) {
      const adminState = buildAdminSubscriptionState();
      applyGoodSubscriptionState(adminState);
      return adminState;
    }

    let lastError = null;
    let lastStatus = null;

    // Retry loop: try up to (1 + SUBSCRIPTION_MAX_RETRIES) attempts.
    for (let attempt = 0; attempt <= SUBSCRIPTION_MAX_RETRIES; attempt++) {
      try {
        const { state, status } = await fetchSubscriptionStateOnce();

        if (status === 'ok') {
          // Success — apply the real state and stop any re-check timer.
          applyGoodSubscriptionState(state);
          return state;
        }

        if (status === 'auth') {
          // 401/403 — auth failure, not transient. Don't retry, don't re-check.
          // Apply the error state directly (existing behavior for auth failures).
          lastStatus = 'auth';
          lastError = new Error(`Subscription API returned ${status === 'auth' ? '401/403' : 'error'}`);
          break; // out of retry loop
        }

        // status === 'error' — transient failure, retry if attempts remain
        lastStatus = 'error';
        lastError = new Error('Subscription API transient failure');
        if (attempt < SUBSCRIPTION_MAX_RETRIES) {
          await delay(SUBSCRIPTION_RETRY_DELAY_MS);
        }
      } catch (error) {
        // Network error / timeout — transient, retry if attempts remain
        lastStatus = 'error';
        lastError = error;
        if (attempt < SUBSCRIPTION_MAX_RETRIES) {
          await delay(SUBSCRIPTION_RETRY_DELAY_MS);
        }
      }
    }

    // ── Retry exhaustion / non-retriable failure — apply fallback ──

    // Auth failures (401/403) always fall back to the hard error state.
    if (lastStatus === 'auth') {
      reportErrorToBackend(lastError, { operation: 'load_subscription', page: window.location.pathname, severity: 'major' });
      console.error('[AuthContext] Subscription API returned auth failure (401/403)');
      applyErrorSubscriptionState(setSubscription, setSubscriptionExpired, setIsReadOnly);
      return null;
    }

    // Transient failure after all retries: report once, then soft-fallback.
    reportErrorToBackend(lastError, { operation: 'load_subscription', page: window.location.pathname, severity: 'major' });
    console.warn('[AuthContext] Subscription state fetch failed after retries, using fallback');

    // Soft fallback: if we have a previously-cached active state, keep it so
    // the user isn't locked out by a transient blip. Only fall back to
    // read-only if there's no previous good state (first load).
    const cached = lastGoodStateRef.current;
    if (cached && cached.is_active && !cached.is_read_only) {
      // Keep the user's previous active state — don't lock them out.
      // Mark that we're in an error-induced state so the re-check timer kicks in.
      isReadOnlyDueToErrorRef.current = false; // user is NOT read-only, so no timer needed
      setSubscription({ ...cached });
      setSubscriptionExpired(false);
      setIsReadOnly(false);
      // Still start a background re-check so we pick up real changes eventually.
      startPeriodicRecheck(userEmail);
      return { ...cached };
    }

    // No cached active state (first load) — fall back to read-only error state
    // and start the periodic re-check so we can recover when the API comes back.
    applyErrorSubscriptionState(setSubscription, setSubscriptionExpired, setIsReadOnly);
    isReadOnlyDueToErrorRef.current = true;
    startPeriodicRecheck(userEmail);
    return null;
  }, [setSubscription, setSubscriptionExpired, setIsReadOnly, applyGoodSubscriptionState, startPeriodicRecheck]);

  // Keep the ref in sync so the periodic re-check calls the latest closure.
  loadSubscriptionStateRef.current = loadSubscriptionState;

  // Clean up the periodic re-check timer on unmount.
  useEffect(() => {
    return () => {
      if (recheckTimerRef.current) {
        clearInterval(recheckTimerRef.current);
        recheckTimerRef.current = null;
      }
    };
  }, []);

  return { loadSubscriptionState };
};

// ─── useTrustsLoader: extracted from AuthProvider ───────────────────
// Encapsulates trust loading + selection persistence.

const useTrustsLoader = ({ setTrusts, setTrustsLoading, setSelectedTrust, selectedTrust, user }) => {
  const loadTrustsInternal = useCallback(async (forceSelectNew = false) => {
    setTrustsLoading(true);

    // Shared 401-recovery (2026-11-01 session-kickout fix, council F1): the
    // raw fetch below previously swallowed any 401 as a console.error, leaving
    // the app rendering an EMPTY trusts list after an access-token expiry —
    // the silent blank-app failure mode. Now: on 401, join the ONE single-flight
    // refresh, then retry ONCE with freshly built headers (F9), before giving up.
    const doLoad = () => fetch(`${API}/trusts`, {
      credentials: 'include',
      headers: getAuthHeaders()
    });

    try {
      let response = await doLoad();

      if (response.status === 401) {
        try {
          await attemptSessionRefresh();
          response = await doLoad(); // fresh getAuthHeaders() — new token after refresh
        } catch (_refreshErr) {
          // refresh failed → fall through to the console.error path below,
          // mirroring the pre-fix swallow-failure behavior on REFRESH FAILURE.
        }
      }

      if (response.ok) {
        const data = await response.json();
        setTrusts(data);

        // Reconcile selection against the fresh list (2026-09-11 demo-remnant fix):
        // a previously-selected trust that no longer exists in the returned list
        // (e.g. a demo trust deleted since the last session, or demo data cleaned
        // server-side) must NEVER keep rendering as the active trust in the
        // sidebar dropdown. Validate current selection first, then fall back to
        // the stored id, then the first real (non-demo) trust, then the first
        // trust (demo-only accounts still need a selection for the demo
        // experience).
        //
        // 2026-10-02 (org-console QA): client trusts entered from the Org
        // Console (enter-trust) never appear in the member's own /trusts list,
        // so this reconcile used to CULL the org-view selection seconds after
        // entry — Minutes/Distributions then rendered empty. A selection that
        // matches the ACTIVE org-view session is VALID even though it isn't in
        // /trusts: it short-circuits to true via isOrgViewTrust, so the normal
        // path simply skips the fallback chain. Only an explicit user pick
        // (forceSelectNew) overrides an org-view selection.
        let orgView = null;
        try { orgView = JSON.parse(sessionStorage.getItem('org_view_data') || 'null'); } catch (_e) { orgView = null; }
        const isOrgViewTrust = selectedTrust && orgView
          && orgView.trust_id === selectedTrust.trust_id;
        // 2026-10-02: an org-view session that survives a page reload must keep
        // its selected trust — client trusts aren't in /trusts, and the
        // auto-pick below would silently swap the viewer onto their own first
        // trust mid-view.
        if (!selectedTrust && orgView?.trust_id && !forceSelectNew) {
          const ovTrust = data.find(t => t.trust_id === orgView.trust_id)
            || { trust_id: orgView.trust_id, name: orgView.trust_name };
          setSelectedTrust(ovTrust);
          return;
        }
        const isSelectedValid = selectedTrust && (isOrgViewTrust || data.some(t => t.trust_id === selectedTrust.trust_id));
        if (forceSelectNew || !isSelectedValid) {
          if (selectedTrust && !isSelectedValid) {
            // Stale selection pointing at a deleted/filtered trust — clear it.
            setSelectedTrust(null);
            localStorage.removeItem('selected_trust_id');
          }
          if (data.length > 0) {
            const userId = user?.id || user?.user_id || user?.email;
            const storedTrustId = localStorage.getItem('selected_trust_id');
            const storedTrust = data.find(t => t.trust_id === storedTrustId);
            // P2a: the user's last ACTIVE trust (activeTrustId_<userId>) is the
            // same source of truth the shell and sidebar use, so the
            // auto-pick honours it before any fallback. Previously this
            // ignored it, auto-picked the first real trust as selectedTrust,
            // and the reconcile then snapped activeTrustId back to that first
            // trust — the two halves disagreed on the very first load whenever
            // only one of the two persisted keys was present.
            const activeStoredId = userId ? localStorage.getItem(`activeTrustId_${userId}`) : null;
            const activeStored = activeStoredId
              ? data.find(t => t.trust_id === activeStoredId) || null
              : null;
            const firstReal = data.find(t => t.is_demo !== true && t.isDemo !== true);
            // An explicit selection (either persisted key names a listed
            // trust) is AUTHORITATIVE. Everything after it is only a DEFAULT:
            // `firstReal` / `data[0]` exist so a non-empty list always lands on
            // SOME trust — they must never be allowed to pose as a choice.
            // The per-user active id (P2a) is a layer ABOVE the demo-skipping
            // fallback chain, which is otherwise unchanged.
            const explicit = storedTrust || activeStored || null;
            const fallback = firstReal || data[0];
            const picked = explicit || fallback;

            // A DEFAULT picked while `user` is still unresolved cannot know
            // whether `activeTrustId_<userId>` names a different trust (the
            // loader races checkAuth, which sets `user` only after /auth/me
            // resolves). Promoting that default to `selectedTrust` here would
            // let the reconcile effect — which keys off selectedTrust — treat
            // the default as the user's choice and overwrite the persisted id.
            // So when no explicit selection applies AND a persisted per-user key
            // could still apply once user resolves, defer the pick entirely: the
            // reconcile effect re-derives it with the real userId.
            const deferred = !explicit && !userId
              && !localStorage.getItem('selected_trust_id')
              && Object.keys(localStorage).some(k => k.startsWith('activeTrustId_'));

            if (!deferred) {
              setSelectedTrust(picked);
              // Persist the selection key so the two halves start in agreement
              // (previously only one key was written here and the other was
              // reconciled separately).
              if (picked) localStorage.setItem('selected_trust_id', picked.trust_id);
              else localStorage.removeItem('selected_trust_id');

              // Sync multi-trust active id to the chosen selection — but ONLY
              // when it is an explicit selection. A fallback default must not
              // write `activeTrustId_<userId>`: that is how a default becomes
              // persisted "authority" and silently replaces the user's real
              // last-active trust. (When no per-user key exists at all, the
              // reconcile effect seeds it from the resolved default.)
              if (userId && picked && explicit) {
                localStorage.setItem(`activeTrustId_${userId}`, picked.trust_id);
              }
            }
          }
        }
      } else {
        console.error('[AuthContext] Trusts API returned:', response.status);
      }
    } catch (error) {
      // Transient network errors (Failed to fetch) are NOT application bugs.
      // Don't report them to the backend error pipeline.
      const isNetworkError = error && error.message && (
        error.message.includes('Failed to fetch') ||
        error.message.includes('NetworkError') ||
        error.message.includes('network')
      );
      if (!isNetworkError) {
        reportErrorToBackend(error, { operation: 'load_trusts', page: window.location.pathname, severity: 'major' });
      }
      console.error('[AuthContext] Failed to load trusts:', error);
    } finally {
      setTrustsLoading(false);
    }
  }, [setTrusts, setTrustsLoading, setSelectedTrust, selectedTrust]);

  const loadTrusts = useCallback(async () => {
    await loadTrustsInternal();
  }, [loadTrustsInternal]);

  return { loadTrustsInternal, loadTrusts };
};

// ─── useAuthCheck: extracted from AuthProvider ───────────────────────
// Encapsulates the initial auth-check flow (skip on callback routes, validate
// token, load trusts + subscription after success).

const useAuthCheck = ({
  user,
  setUser,
  setLoading,
  setTrustsLoading,
  authCheckComplete,
  loadTrustsInternal,
  loadSubscriptionState,
}) => {
  const checkAuth = useCallback(async () => {
    // CRITICAL: If returning from OAuth callback path, skip the /me check.
    if (isOAuthCallbackRoute()) {
      setLoading(false);
      setTrustsLoading(false);
      return;
    }

    // If no token exists, no need to call the API
    if (!hasStoredToken()) {
      setLoading(false);
      setTrustsLoading(false);
      authCheckComplete.current = true;
      return;
    }

    // On public pages we still validate the token via /auth/me so that
    // authenticated users (e.g. WingPoint members navigating to /pricing)
    // retain their session and user.is_wingpoint is hydrated.  Stale
    // tokens are cleared silently below without redirecting to login.
    const onPublicPage = isPublicPage(window.location.pathname);

    // Prevent duplicate auth checks - but allow if we have a token and no user
    if (isAuthCheckAlreadyDone(authCheckComplete.current, user)) {
      return;
    }

    // Fire trust loading in parallel with the auth check — /trusts only needs
    // the auth token (already in localStorage), not the /auth/me response body.
    // This eliminates one serial round-trip from the route hydration path.
    // loadTrustsInternal has its own try/catch and always sets trustsLoading=false
    // in its finally, so an unhandled rejection is impossible.
    const trustsPromise = loadTrustsInternal();

    try {
      const response = await fetch(`${API}/auth/me`, {
        credentials: 'include',
        headers: getAuthHeaders()
      });

      if (!response.ok) {
        // Only clear the token on 401 (unauthorized) — the token is truly invalid.
        // On 5xx or other errors, keep the token and let the user stay logged in
        // (transient backend failures should NOT wipe the session).
        if (response.status === 401) {
          // 401-recovery (2026-11-01 session-kickout fix): attempt ONE refresh
          // via the shared single-flight promise, then retry /auth/me exactly
          // once with FRESHLY built headers (council F9 — the pre-refresh
          // token is expired; a cached header object would retry it verbatim).
          // Only a failed refresh or a second 401 reaches the original kick.
          try {
            await attemptSessionRefresh();
            const retry = await fetch(`${API}/auth/me`, {
              credentials: 'include',
              headers: getAuthHeaders() // fresh build AFTER the refresh
            });
            if (retry.ok) {
              const userData = await retry.json();
              setUser(userData);
              await trustsPromise;
              loadSubscriptionState(userData.email);
              return;
            }
          } catch (_refreshErr) {
            // refresh failed → fall through to the session-clear below
          }
          throw new Error('Not authenticated');
        }
        // Server error (5xx) — don't wipe the session, just log and stop loading
        console.error('[AuthContext] Auth check returned status:', response.status, '— keeping session');
        setLoading(false);
        authCheckComplete.current = true;
        return;
      }

      const userData = await response.json();
      setUser(userData);

      // Await the parallel trusts fetch (ProtectedRoute blocks on trustsLoading).
      await trustsPromise;

      // Fire subscription state in the background — SubscriptionGate/FullSubscriptionGate
      // have their own loading spinners + 10s timeouts, so don't block route hydration
      // on it. loadSubscriptionState catches all errors internally (retries + fallback),
      // so fire-and-forget is safe.
      loadSubscriptionState(userData.email);
    } catch (error) {
      // Network errors (fetch throws) should NOT wipe the token — the backend may
      // be temporarily unreachable. Only wipe on explicit 401 (caught above).
      if (error.message === 'Not authenticated') {
        // On protected pages an expired session is a normal user flow;
        // report at 'info' severity so we don't page on every expiry.
        // On public pages a stale token is expected — clear silently
        // with no backend report.
        if (!onPublicPage) {
          reportErrorToBackend(error, { operation: 'auth_check', page: window.location.pathname, severity: 'info' });
        }
        console.info('[AuthContext] Auth check failed: token invalid' + (onPublicPage ? ' (public page — silent)' : ''));
        setUser(null);
        localStorage.removeItem('auth_token');
      } else {
        // Network error — keep token, user stays logged in with cached data
        console.error('[AuthContext] Auth check network error (keeping session):', error.message);
      }
    } finally {
      setLoading(false);
      authCheckComplete.current = true;
    }
  }, [user, setUser, setLoading, setTrustsLoading, authCheckComplete, loadTrustsInternal, loadSubscriptionState]);

  return { checkAuth };
};

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  // Start loading as true ONLY if we have a token to validate
  const [loading, setLoading] = useState(hasStoredToken());
  const [trusts, setTrusts] = useState([]);
  const [trustsLoading, setTrustsLoading] = useState(true);
  const [selectedTrust, setSelectedTrust] = useState(null);
  const [activeTrustId, setActiveTrustId] = useState(null);
  const [subscription, setSubscription] = useState(null);
  const [subscriptionExpired, setSubscriptionExpired] = useState(false);
  const [isReadOnly, setIsReadOnly] = useState(false);
  const authCheckComplete = useRef(false);
  // P2a: tracks whether the CURRENT selection came from an explicit user
  // action (sidebar pick, assistant switch_trust card, trust creation, legacy
  // setActiveTrust/setSelectedTrust) as opposed to the loader's fallback
  // auto-pick. The reconcile effect reads this INSTEAD of inferring intent from
  // `selectedTrust` — a default auto-pick also populates selectedTrust, so
  // selectedTrust alone cannot tell "the user chose this" from "nothing better
  // was available". Only switchActiveTrust sets it; a cleared/deleted trust or
  // logout resets it. It is deliberately NOT state: it records provenance, not
  // something to render from.
  const explicitSelectionRef = useRef(false);

  // Subscription state loader
  const { loadSubscriptionState } = useSubscriptionState({
    setSubscription, setSubscriptionExpired, setIsReadOnly,
  });

  // Trusts loader (depends on selectedTrust)
  const { loadTrustsInternal, loadTrusts } = useTrustsLoader({
    setTrusts, setTrustsLoading, setSelectedTrust, selectedTrust, user,
  });

  // Auth check (depends on user + loaders)
  const { checkAuth } = useAuthCheck({
    user, setUser, setLoading, setTrustsLoading, authCheckComplete,
    loadTrustsInternal, loadSubscriptionState,
  });

  // P2a: logout path resets the provenance flag (see useAuthActions).
  const resetExplicitSelection = useCallback(() => { explicitSelectionRef.current = false; }, []);

  // Auth actions (login/register/logout/etc.)
  const { login, register, logout, exchangeAuthCode, seedDemoData } = useAuthActions({
    setUser,
    setTrusts,
    setSelectedTrust,
    setActiveTrustId,
    user,
    loadTrustsInternal,
    resetExplicitSelection,
  });

  // Legacy method for backward compatibility
  const loadSubscription = useCallback(async () => {
    return loadSubscriptionState();
  }, [loadSubscriptionState]);

  // 2026-10-12 (demo-battery defect D1): OrgViewBanner exit clears the sticky
  // selection and fires this event; re-run the reconcile so the active trust
  // drops back to the advisor's OWN trust immediately (no hard reload needed).
  // With org_view_data gone, the previously-selected client trust is no longer
  // valid via isOrgViewTrust and the stale branch clears it + falls back.
  useEffect(() => {
    const reReconcile = () => { loadTrustsInternal(false); };
    window.addEventListener('trust_selection_invalidated', reReconcile);
    return () => window.removeEventListener('trust_selection_invalidated', reReconcile);
  }, [loadTrustsInternal]);

  // Initial auth check on mount
  useEffect(() => {
    checkAuth();
  }, [checkAuth]);

  // Listen for session-expired events from fetchWithAuth (401 on API calls)
  // This catches expired JWTs mid-session — clears the token and redirects to login
  useEffect(() => {
    const handleSessionExpired = () => {
      // Clear the stale token
      localStorage.removeItem('auth_token');
      localStorage.removeItem('selected_trust_id');
      setUser(null);
      setTrusts([]);
      setSelectedTrust(null);
      setLoading(false);
      // Redirect to login (only if not already there), combining the expiry
      // reason with the current path so post-login returns to the form
      // (dedupe of the two former listeners — council F2).
      const currentPath = window.location.pathname;
      if (currentPath !== '/login' && currentPath !== '/signup') {
        window.location.href = `/login?reason=session-expired&redirect=${encodeURIComponent(currentPath)}`;
      }
    };

    window.addEventListener('session-expired', handleSessionExpired);

    return () => {
      window.removeEventListener('session-expired', handleSessionExpired);
    };
  }, [setUser, setTrusts, setSelectedTrust, setLoading]);

  // Listen for subscription expired events from API calls
  useEffect(() => {
    const handleSubscriptionExpired = () => {
      if (isPrimaryAdmin(user?.email)) return;
      setSubscriptionExpired(true);
      setIsReadOnly(true);
      loadSubscriptionState(user?.email);
    };

    const handleSubscriptionReadOnly = () => {
      if (isPrimaryAdmin(user?.email)) return;
      setIsReadOnly(true);
      loadSubscriptionState(user?.email);
    };

    window.addEventListener('subscription-expired', handleSubscriptionExpired);
    window.addEventListener('subscription-readonly', handleSubscriptionReadOnly);

    return () => {
      window.removeEventListener('subscription-expired', handleSubscriptionExpired);
      window.removeEventListener('subscription-readonly', handleSubscriptionReadOnly);
    };
  }, [loadSubscriptionState, user?.email]);

  // ─── P2a multi-trust safety: ONE canonical active-trust switch ─────────
  // Before this, `selectedTrust` (what ~81 pages render from) and
  // `activeTrustId` (what the sidebar + ~7 consumers read, persisted as
  // `activeTrustId_${userId}`) had INDEPENDENT writers. A write to only one
  // of them — the assistant's switch_trust card, the Settings "create trust"
  // flow, the sidebar dropdown — left the shell naming one trust while every
  // page still rendered another, with no error. In a legal document product
  // that is a record-integrity failure (a deed files under the wrong trust).
  //
  // `switchActiveTrust` is the single writer for both halves: it sets both
  // React states in one batched update and persists BOTH localStorage keys in
  // the same call. Every internal writer routes through it; the legacy
  // `setSelectedTrust` / `setActiveTrust` exports are preserved as thin
  // wrappers over it so the ~81 existing consumers are unified without edits.
  const resolveUserId = () => user?.id || user?.user_id || user?.email;

  const switchActiveTrust = useCallback((trustOrId) => {
    const trustId = typeof trustOrId === 'object' && trustOrId !== null
      ? trustOrId.trust_id
      : trustOrId;
    // Prefer the object we were handed; otherwise look it up in the loaded
    // collection so `selectedTrust` carries the same shape pages expect.
    const trustObj = (typeof trustOrId === 'object' && trustOrId !== null)
      ? trustOrId
      : (trustId ? trusts.find(t => t && t.trust_id === trustId) || null : null);

    // One batched commit for both halves — React 18 auto-batches these
    // setState calls inside the same event/callback tick, so no render can
    // observe one state updated and the other not.
    setSelectedTrust(trustObj || (trustId ? { trust_id: trustId } : null));
    setActiveTrustId(trustId || null);
    // Record provenance: this selection came from the user, not a fallback.
    // (null is explicit too — the user cleared the selection, and both keys
    // are removed below so the reconcile falls back to the first trust.)
    explicitSelectionRef.current = true;

    // Persist both keys together so a reload / new tab lands on the SAME
    // trust both states agree on.
    const userId = resolveUserId();
    if (trustId) {
      localStorage.setItem('selected_trust_id', trustId);
    } else {
      localStorage.removeItem('selected_trust_id');
    }
    if (userId) {
      if (trustId) localStorage.setItem(`activeTrustId_${userId}`, trustId);
      else localStorage.removeItem(`activeTrustId_${userId}`);
    }
  }, [trusts, user]);

  // Wrapper to persist trust selection. P2a: routes through the canonical
  // switch so writing `selectedTrust` ALSO writes `activeTrustId` + its
  // storage key (the two halves can no longer drift apart via this export).
  const selectTrust = useCallback((trust) => {
    switchActiveTrust(trust);
  }, [switchActiveTrust]);

  // Multi-trust active trust ID: persisted per user so refreshes / new tabs
  // return to the same working trust. P2a: routes through the canonical
  // switch so writing the id ALSO writes the full `selectedTrust` object
  // pages render from — this is what fixes the assistant's switch_trust card,
  // which previously changed only the sidebar label.
  const setActiveTrust = useCallback((id) => {
    switchActiveTrust(id);
  }, [switchActiveTrust]);

  // Reconcile active trust when trust list loads / changes.
  useEffect(() => {
    if (!trusts.length) {
      setActiveTrustId(null);
      return;
    }
    const userId = user?.id || user?.user_id || user?.email;
    // P2a: an explicit selection (sidebar pick, assistant switch, trust
    // creation) is authoritative over whatever the persisted id says.
    // Previously this effect re-read `activeTrustId_${userId}` on every
    // trust-list change and would silently snap `activeTrustId` back to the
    // OLD trust right after a creation flow set the NEW `selectedTrust`.
    //
    // "Explicit" is read from the provenance flag set by switchActiveTrust —
    // NOT inferred from `selectedTrust` being populated. The loader's
    // fallback auto-pick also populates `selectedTrust`, and that default used
    // to win here merely by being set first (the loader races checkAuth, so it
    // auto-picks while `user` is still unresolved and cannot see the persisted
    // `activeTrustId_<userId>`). Treating that default as a choice is exactly
    // what overwrote a user's real last-active trust with trusts[0].
    const selectedListed = (explicitSelectionRef.current && selectedTrust)
      ? trusts.find(t => t && t.trust_id === selectedTrust.trust_id)
      : null;
    const storedActiveId = userId ? localStorage.getItem(`activeTrustId_${userId}`) : null;
    const storedActive = storedActiveId ? trusts.find(t => t.trust_id === storedActiveId) : null;
    // Default = the FIRST REAL (non-demo) trust, then the first trust — the
    // exact demo-skipping fallback the loader uses. Using trusts[0] here would
    // overwrite the loader's correct firstReal pick with a demo trust listed
    // first, and the shell would name a different trust than the pages do.
    const firstReal = trusts.find(t => t.is_demo !== true && t.isDemo !== true);
    const defaultTrust = firstReal || trusts[0] || null;
    // P2a: the two halves are kept in agreement in ONE place. Precedence is
    // strict and a DEFAULT can never outrank a persisted or explicit choice:
    //   1. an EXPLICIT selection that is listed (user's intent this session)
    //   2. the persisted per-user active id, when it names a listed trust
    //   3. the first REAL trust (then the first trust) — only a default, never
    //      written back over 1 or 2
    // Whichever trust is resolved becomes BOTH activeTrustId AND
    // selectedTrust, so the shell (activeTrust.name) and every page
    // (selectedTrust) always name the same trust — including after
    // switchActiveTrust(null) and a stale selection cleared by the loader.
    const resolved = selectedListed || storedActive || defaultTrust;
    if (resolved) {
      setActiveTrustId(resolved.trust_id);
      if (!selectedListed) setSelectedTrust(resolved);
      if (localStorage.getItem('selected_trust_id') !== resolved.trust_id) {
        localStorage.setItem('selected_trust_id', resolved.trust_id);
      }
      if (userId && storedActiveId !== resolved.trust_id) {
        localStorage.setItem(`activeTrustId_${userId}`, resolved.trust_id);
      }
    } else {
      // No trust can be resolved from an empty list.
      setActiveTrustId(null);
    }
  }, [trusts, user, selectedTrust]);

  const activeTrust = trusts.find(t => t.trust_id === activeTrustId) || trusts[0] || null;

  const value = {
    user,
    setUser,
    loading,
    setLoading,
    trusts,
    setTrusts,
    trustsLoading,
    selectedTrust,
    setSelectedTrust: selectTrust,
    activeTrustId,
    activeTrust,
    setActiveTrust,
    // P2a: the canonical active-trust switch — writes selectedTrust +
    // activeTrustId + both storage keys in one call. Prefer this over
    // setSelectedTrust / setActiveTrust in any NEW multi-trust code.
    switchActiveTrust,
    subscription,
    subscriptionExpired,
    isReadOnly,
    loadSubscription,
    loadSubscriptionState,
    checkAuth,
    loadTrusts,
    login,
    register,
    logout,
    exchangeAuthCode,
    seedDemoData,
    isStatsUser: user?.is_stats_user || false,
    isLeadsUser: user?.is_leads_user || user?.is_admin || false,
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within AuthProvider');
  }
  return context;
};