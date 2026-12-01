/**
 * Tests for extension-interference detection and warning banner.
 */
import '@testing-library/jest-dom';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import {
  detectExtensionInterference,
  resetExtensionNoiseFlag,
} from '../utils/extensionDetect';
import {
  ExtensionWarningBanner,
  BLOCK_ON_EXTENSION,
} from '../components/ExtensionWarningBanner';

const originalFetch = global.fetch;

afterEach(() => {
  cleanup();
  window.__kitExtensionNoiseSeen = false;
  if (global.fetch !== originalFetch) {
    global.fetch = originalFetch;
  }
});

beforeEach(() => {
  window.__kitExtensionNoiseSeen = false;
});

describe('detectExtensionInterference', () => {
  test('returns false on a clean window', () => {
    expect(detectExtensionInterference()).toBe(false);
  });

  test('returns true when window.__kitExtensionNoiseSeen is true', () => {
    window.__kitExtensionNoiseSeen = true;
    expect(detectExtensionInterference()).toBe(true);
  });

  test('returns true when window.fetch is patched with chrome-extension://', () => {
    const patched = () => {};
    patched.toString = () => 'function fetch() { /* chrome-extension://abc123/content.js */ }';
    global.fetch = patched;
    expect(detectExtensionInterference()).toBe(true);
  });

  test('returns true for moz-extension:// and safari-web-extension:// patch strings', () => {
    const patchedMoz = () => {};
    patchedMoz.toString = () => 'function fetch() { /* moz-extension://abc123/content.js */ }';
    global.fetch = patchedMoz;
    expect(detectExtensionInterference()).toBe(true);

    const patchedSafari = () => {};
    patchedSafari.toString = () => 'function fetch() { /* safari-web-extension://abc123/content.js */ }';
    global.fetch = patchedSafari;
    expect(detectExtensionInterference()).toBe(true);
  });

  test('returns false when fetch looks native', () => {
    const nativeLike = () => {};
    nativeLike.toString = () => 'function fetch() { [native code] }';
    global.fetch = nativeLike;
    expect(detectExtensionInterference()).toBe(false);
  });

  test('does not throw and returns false on unexpected input', () => {
    const brokenFetch = () => {};
    brokenFetch.toString = () => {
      throw new Error('toString boom');
    };
    global.fetch = brokenFetch;
    expect(detectExtensionInterference()).toBe(false);
  });
});

describe('resetExtensionNoiseFlag', () => {
  test('clears the global flag', () => {
    window.__kitExtensionNoiseSeen = true;
    resetExtensionNoiseFlag();
    expect(window.__kitExtensionNoiseSeen).toBe(false);
    expect(detectExtensionInterference()).toBe(false);
  });
});

describe('BLOCK_ON_EXTENSION constant', () => {
  test('warn-only flag is exported as false', () => {
    expect(BLOCK_ON_EXTENSION).toBe(false);
  });
});

describe('ExtensionWarningBanner', () => {
  test('renders null when no interference is detected', () => {
    const { container } = render(<ExtensionWarningBanner />);
    expect(container.firstChild).toBeNull();
  });

  test('renders banner when flag is set', () => {
    window.__kitExtensionNoiseSeen = true;
    render(<ExtensionWarningBanner />);
    expect(screen.getByTestId('extension-warning-banner')).toBeInTheDocument();
    expect(screen.getByText('Browser extension interference detected')).toBeInTheDocument();
  });

  test('Re-check click after flag is cleared hides banner', () => {
    window.__kitExtensionNoiseSeen = true;
    const { container } = render(<ExtensionWarningBanner />);
    expect(screen.getByTestId('extension-warning-banner')).toBeInTheDocument();

    window.__kitExtensionNoiseSeen = false;
    fireEvent.click(screen.getByTestId('extension-recheck-btn'));

    expect(screen.queryByTestId('extension-warning-banner')).not.toBeInTheDocument();
    expect(container.firstChild).toBeNull();
  });

  test('Re-check click when interference remains shows still-detecting copy', () => {
    const patched = () => {};
    patched.toString = () => 'function fetch() { /* chrome-extension://abc123/content.js */ }';
    global.fetch = patched;

    window.__kitExtensionNoiseSeen = true;
    render(<ExtensionWarningBanner />);
    fireEvent.click(screen.getByTestId('extension-recheck-btn'));

    expect(screen.getByTestId('extension-warning-banner')).toBeInTheDocument();
    expect(
      screen.getByText(/Still detecting interference/)
    ).toBeInTheDocument();
  });
});
