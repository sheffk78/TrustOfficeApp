/**
 * Browser-extension interference detection.
 *
 * Third-party extensions (e.g. Instant Data Scraper) patch window.fetch and
 * leak unhandled promise rejections into the page. This module provides a
 * read-only signal plus a reset helper so the warning banner can re-check after
 * a user disables the extension.
 */

/**
 * Detect whether a browser extension is currently interfering with the page.
 * Returns true if either:
 *   - the global rejection handler has observed an extension-originated stack;
 *   - window.fetch is a patched function whose source references an extension URI.
 */
export function detectExtensionInterference() {
  try {
    if (typeof window === 'undefined') return false;

    if (window.__kitExtensionNoiseSeen === true) {
      return true;
    }

    if (
      typeof window.fetch === 'function' &&
      (window.fetch.toString().indexOf('chrome-extension://') !== -1 ||
        window.fetch.toString().indexOf('moz-extension://') !== -1 ||
        window.fetch.toString().indexOf('safari-web-extension://') !== -1)
    ) {
      return true;
    }

    return false;
  } catch {
    // Detection must never break the app; default to "no interference".
    return false;
  }
}

/**
 * Reset the rejection-handler flag. Used by the warning banner's re-check
 * button so we can test whether the extension is still active.
 */
export function resetExtensionNoiseFlag() {
  try {
    if (typeof window !== 'undefined') {
      window.__kitExtensionNoiseSeen = false;
    }
  } catch {
    /* no-op */
  }
}
