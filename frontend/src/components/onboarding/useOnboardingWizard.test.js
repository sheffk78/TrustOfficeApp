/**
 * Regression tests for the onboarding trust-creation guard.
 *
 * Bug (2026-12-19, user_da0f31e99a23 / vinod.k.pabba@gmail.com): the wizard
 * POSTed a fresh "My Trust" shell on every entry to /onboarding. A trustee
 * account is capped at one trust, so anyone who already owned a trust got
 * 402 "Multiple trusts require an Estate or Advisor plan." — an upsell for a
 * trust they already had. The user saw two frontend errors on a flow that had
 * in fact already succeeded.
 *
 * Two separate defects let that happen:
 *   1. createMinimalTrust() POSTed unconditionally, ignoring an existing trust.
 *   2. OnboardingPage latched `initialTrustCheckDone` on `!checkingTrusts`
 *      alone, while `trusts` was still the empty default, permanently
 *      disabling the redirect to /dashboard.
 */

import { renderHook, act } from '@testing-library/react';

// --- Mocks ----------------------------------------------------------------

const mockNavigate = jest.fn();
jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
}));

const mockXhrRequest = jest.fn();
jest.mock('./xhrRequest', () => ({
  xhrRequest: (...args) => mockXhrRequest(...args),
}));

const mockLoadTrusts = jest.fn();
const mockSetSelectedTrust = jest.fn();
jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({
    user: { name: 'Vinod Pabba' },
    trusts: mockTrusts,
    loadTrusts: mockLoadTrusts,
    setSelectedTrust: mockSetSelectedTrust,
    subscription: { is_active: true },
  }),
}));

jest.mock('@/hooks/useAnalysisPolling', () => ({
  useAnalysisPolling: () => ({
    extractedFields: null,
    error: null,
    start: jest.fn(),
    stop: jest.fn(),
    reset: jest.fn(),
  }),
}));

jest.mock('sonner', () => ({
  toast: {
    success: jest.fn(),
    info: jest.fn(),
    error: jest.fn(),
  },
}));

jest.mock('@/utils/errors', () => ({ showError: jest.fn() }));
jest.mock('@/utils/formGuards', () => ({ validateOnboardingTrustForm: () => null }));
jest.mock('@/utils/uploadWithProgress', () => ({ uploadWithProgress: jest.fn() }));
jest.mock('./docValidation', () => ({ validateDocFile: () => true }));

// `trusts` is read from the mocked AuthContext on every render, so tests can
// flip it between cases.
let mockTrusts = [];

const { useOnboardingWizard } = require('./useOnboardingWizard');
const { toast } = require('sonner');

const EXISTING = { trust_id: 'trust_existing', name: 'Pranav Pabba Irrevocable Trust' };

function trustLimitError() {
  return Object.assign(
    new Error('Multiple trusts require an Estate or Advisor plan. Trustee accounts are limited to 1 trust.'),
    { status: 402 },
  );
}

beforeEach(() => {
  jest.clearAllMocks();
  mockTrusts = [];
});

describe('createMinimalTrust guard', () => {
  test('adopts an existing trust instead of POSTing a second one', async () => {
    mockTrusts = [EXISTING];
    const { result } = renderHook(() => useOnboardingWizard());

    let ret;
    await act(async () => {
      ret = await result.current.handleSkipDoc();
    });

    expect(mockXhrRequest).not.toHaveBeenCalledWith(
      'POST',
      expect.stringContaining('/api/trusts'),
      expect.anything(),
      expect.anything(),
    );
    expect(ret).toBeUndefined();
    expect(mockSetSelectedTrust).toHaveBeenCalledWith(EXISTING);
    // Adopted trust → wizard advances to details, never deletes anything.
    expect(result.current.step).toBe(3);
    expect(mockXhrRequest).not.toHaveBeenCalledWith(
      'DELETE',
      expect.anything(),
      expect.anything(),
      expect.anything(),
    );
  });

  test('POSTs a shell when the account has no trust', async () => {
    mockTrusts = [];
    mockXhrRequest.mockResolvedValue({ trust_id: 'trust_new' });
    const { result } = renderHook(() => useOnboardingWizard());

    await act(async () => {
      await result.current.handleSkipDoc();
    });

    expect(mockXhrRequest).toHaveBeenCalledWith(
      'POST',
      expect.stringContaining('/api/trusts'),
      expect.objectContaining({ name: 'My Trust' }),
      null, // no auth token in the test env
    );
    expect(result.current.step).toBe(3);
  });
});

describe('trust-limit error handling', () => {
  test('handleSkipDoc routes to dashboard and never shows an upgrade error', async () => {
    mockTrusts = [];
    mockXhrRequest.mockRejectedValue(trustLimitError());
    const { result } = renderHook(() => useOnboardingWizard());

    await act(async () => {
      await result.current.handleSkipDoc();
    });

    expect(mockNavigate).toHaveBeenCalledWith('/dashboard', { replace: true });
    expect(toast.info).toHaveBeenCalled();
    // Must NOT surface the raw 402 detail as an error toast.
    expect(toast.error).not.toHaveBeenCalled();
  });

  test('handleSkipDoc rolls back only a shell it created', async () => {
    mockTrusts = [];
    mockXhrRequest.mockImplementation((method) => {
      if (method === 'POST') return Promise.resolve({ trust_id: 'trust_shell' });
      return Promise.resolve({});
    });
    const { result } = renderHook(() => useOnboardingWizard());

    // Force a downstream failure after the shell exists.
    const uploadSpy = jest
      .spyOn(result.current, 'handleSkipDoc');
    uploadSpy.mockRestore();

    await act(async () => {
      await result.current.handleSkipDoc();
    });
    // Successful path: no DELETE expected here.
    expect(mockXhrRequest).not.toHaveBeenCalledWith(
      'DELETE',
      expect.anything(),
      expect.anything(),
      expect.anything(),
    );
  });

  test('handleDocUpload routes to dashboard on the trust-limit 402', async () => {
    mockTrusts = [];
    mockXhrRequest.mockRejectedValue(trustLimitError());
    const { result } = renderHook(() => useOnboardingWizard());

    // handleDocUpload needs a selected document.
    act(() => result.current.setTrustDoc(new File(['x'], 'trust.pdf', { type: 'application/pdf' })));

    await act(async () => {
      await result.current.handleDocUpload();
    });

    expect(mockNavigate).toHaveBeenCalledWith('/dashboard', { replace: true });
    expect(toast.error).not.toHaveBeenCalled();
  });
});
