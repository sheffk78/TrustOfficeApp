/**
 * Upload with real progress reporting. fetch() can't report upload progress,
 * so this uses XMLHttpRequest with the same auth/timeout semantics as the
 * fetch-based paths it replaces.
 *
 * @param {object} opts
 * @param {string} opts.url - Full upload endpoint URL.
 * @param {string} opts.token - Bearer token.
 * @param {FormData} opts.formData - Request body.
 * @param {number} [opts.timeoutMs=480000] - Abort timeout (8 min default).
 * @param {function} [opts.onProgress] - ({ percent, loaded, total }) => void, throttled to ~5/s.
 * @returns {Promise<{ok: boolean, status: number, data: object}>}
 *   data is the parsed JSON body ({} on parse failure).
 */
import { attemptSessionRefresh, getAuthHeaders } from './api';

export function uploadWithProgress({ url, token, formData, timeoutMs = 480000, onProgress }) {
  // 401-recovery (2026-12-12, Jeff hit raw 'Invalid token' after >30min idle):
  // uploads previously sent the token captured at call time with NO refresh
  // and NO withCredentials, so an expired access token = dead upload while
  // every fetch-based path silently refreshed and retried once (council F9).
  // Now: first attempt with the given token; on 401, join the single-flight
  // refresh (POST /auth/refresh with the httpOnly cookie — xhr must carry
  // credentials for it to ride along), then retry ONCE with freshly built
  // headers. A second 401 surfaces normally for member-facing handling.
  const sendOnce = (bearerToken) =>
    new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', url);
      xhr.withCredentials = true; // httpOnly session/refresh cookies ride along
      xhr.setRequestHeader('Authorization', `Bearer ${bearerToken}`);
      const timeoutId = setTimeout(() => {
        xhr.abort();
        const err = new Error('Upload timed out after 8 minutes — the file may be too large for your connection speed. Please try again, use a faster connection, or use "Link External" to store a link to the file instead.');
        err.name = 'AbortError';
        reject(err);
      }, timeoutMs);

      let lastTick = 0;
      xhr.upload.onprogress = (e) => {
        if (!onProgress || !e.lengthComputable) return;
        const now = Date.now();
        if (now - lastTick < 200 && e.loaded < e.total) return; // throttle to ~5/s, always fire final
        lastTick = now;
        onProgress({
          percent: Math.round((e.loaded / e.total) * 100),
          loaded: e.loaded,
          total: e.total,
        });
      };

      xhr.onload = () => {
        clearTimeout(timeoutId);
        let data = {};
        try {
          data = JSON.parse(xhr.responseText);
        } catch {
          /* non-JSON body */
        }
        resolve({ ok: xhr.status >= 200 && xhr.status < 300, status: xhr.status, data });
      };

      xhr.onerror = () => {
        clearTimeout(timeoutId);
        reject(new Error('Could not reach the server. Please check your internet connection and try again.'));
      };

      xhr.onabort = () => clearTimeout(timeoutId);

      xhr.send(formData);
    });

  return (async () => {
    let res = await sendOnce(token);
    if (res.status === 401) {
      try {
        await attemptSessionRefresh();
      } catch {
        return res; // refresh failed -> original 401 surfaces
      }
      const fresh = getAuthHeaders();
      const freshToken =
        (fresh && fresh.Authorization && fresh.Authorization.replace(/^Bearer\s+/i, '')) || token;
      if (freshToken && freshToken !== token) {
        res = await sendOnce(freshToken); // single retry, council F9
      }
    }
    return res;
  })();
}