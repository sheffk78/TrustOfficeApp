/**
 * Regression tests for extension-originated promise-rejection noise.
 *
 * err_1130_ext_fetch: browser extensions (Instant Data Scraper, etc.) patch
 * window.fetch and their 'TypeError: Failed to fetch' rejections leak into the
 * page. These were reported as false 'Network error' Discord alerts. Stacks
 * containing chrome-extension:// / moz-extension:// / safari-web-extension://
 * frames should be treated as noise, while genuine app-origin network errors
 * keep being reported.
 */
import '@testing-library/jest-dom';
import { installGlobalErrorHandlers, _isNoiseRejection } from '../utils/errors';

describe('_isNoiseRejection stack-based extension filter', () => {
  test('extension stack with generic failure message IS noise (Instant Data Scraper fingerprint)', () => {
    const reason = {
      message: 'TypeError: Failed to fetch',
      stack:
        "TypeError: Failed to fetch\n    at HTMLIFrameElement.<anonymous> (chrome-extension://ofaokhiedipichpaobibbnahnkdoiiah/src/frames_handler.js:45:3)\n    at Array.forEach (<anonymous>)",
    };
    expect(_isNoiseRejection(reason, reason.stack)).toBe(true);
  });

  test('moz-extension:// stack is noise', () => {
    const reason = {
      message: 'TypeError: Failed to fetch',
      stack:
        'TypeError: Failed to fetch\n    at fetchWrapper (moz-extension://abc123/content.js:10:5)',
    };
    expect(_isNoiseRejection(reason, reason.stack)).toBe(true);
  });

  test('safari-web-extension:// stack is noise', () => {
    const reason = {
      message: 'TypeError: Failed to fetch',
      stack:
        'TypeError: Failed to fetch\n    at proxyFetch (safari-web-extension://abc123/content.js:20:1)',
    };
    expect(_isNoiseRejection(reason, reason.stack)).toBe(true);
  });

  test('genuine app network error stays reportable', () => {
    const reason = {
      message: 'TypeError: Failed to fetch',
      stack:
        'TypeError: Failed to fetch\n    at fetchTrustData (http://app.trustoffice.app/static/js/main.a780e0a3.js:120:1)',
    };
    expect(_isNoiseRejection(reason, reason.stack)).toBe(false);
  });

  test('message-only legacy extension pattern still works', () => {
    expect(
      _isNoiseRejection({
        message: 'chrome.runtime.sendMessage not a registered extension',
      })
    ).toBe(true);
  });

  test('string "Error: loading script" reason still works', () => {
    expect(_isNoiseRejection('Error: loading script')).toBe(true);
  });

  test('null reason does not crash and returns false', () => {
    expect(_isNoiseRejection(null)).toBe(false);
  });

  test('string reason with no stack is not filtered as extension noise', () => {
    expect(_isNoiseRejection('Failed to fetch')).toBe(false);
  });

  test('bot UA branch treats any rejection as noise', () => {
    const originalUA = navigator.userAgent;
    Object.defineProperty(navigator, 'userAgent', {
      value: 'Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)',
      configurable: true,
    });
    expect(_isNoiseRejection({ message: 'anything' })).toBe(true);
    Object.defineProperty(navigator, 'userAgent', {
      value: originalUA,
      configurable: true,
    });
  });
});

describe('installGlobalErrorHandlers smoke', () => {
  test('is a function and can be called twice safely', () => {
    expect(typeof installGlobalErrorHandlers).toBe('function');
    expect(() => installGlobalErrorHandlers()).not.toThrow();
    expect(() => installGlobalErrorHandlers()).not.toThrow();
  });
});
