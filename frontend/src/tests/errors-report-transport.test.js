import { reportErrorToBackend } from '../utils/errors';

// Production-only transport contract: navigator.sendBeacon cannot attach the
// Authorization header that /api/report-error uses to attribute a user.
describe('reportErrorToBackend authenticated transport', () => {
  let nodeEnv;
  let sendBeacon;
  let originalFetch;
  let originalLocation;

  beforeEach(() => {
    nodeEnv = process.env.NODE_ENV;
    process.env.NODE_ENV = 'production';
    originalLocation = window.location;
    delete window.location;
    window.location = { ...originalLocation, hostname: 'app.trustoffice.app', pathname: '/settings/billing' };
    localStorage.clear();
    localStorage.setItem('auth_token', 'header.payload.signature');
    sendBeacon = jest.fn(() => true);
    Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: sendBeacon });
    originalFetch = global.fetch;
    global.fetch = jest.fn(() => Promise.resolve({ ok: true }));
  });

  afterEach(() => {
    process.env.NODE_ENV = nodeEnv;
    localStorage.clear();
    delete navigator.sendBeacon;
    global.fetch = originalFetch;
    window.location = originalLocation;
  });

  test('uses fetch with Authorization instead of anonymous beacon', async () => {
    await reportErrorToBackend(new Error('Failed to fetch'), {
      operation: 'cancel_subscription',
      page: '/settings/billing',
      severity: 'major',
    });
    expect(sendBeacon).not.toHaveBeenCalled();
    expect(global.fetch).toHaveBeenCalledTimes(1);
    const [, options] = global.fetch.mock.calls[0];
    expect(options.headers.Authorization).toBe('Bearer header.payload.signature');
    expect(options.keepalive).toBe(true);
  });

  test('keeps beacon for reports without a token', async () => {
    localStorage.removeItem('auth_token');
    await reportErrorToBackend(new Error('Failed to fetch'), {
      operation: 'cancel_subscription',
      page: '/settings/billing',
    });
    expect(sendBeacon).toHaveBeenCalledTimes(1);
    expect(global.fetch).not.toHaveBeenCalled();
  });
});
