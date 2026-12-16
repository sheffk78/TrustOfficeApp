import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';

const mockFetchWithAuth = jest.fn();
jest.mock('@/utils/api', () => ({ fetchWithAuth: (...args) => mockFetchWithAuth(...args) }));

import AnalysisStatusBadge from '../AnalysisStatusBadge';
import AnalyzingStep from '../onboarding/AnalyzingStep';

const response = (ok, payload) => ({ ok, json: jest.fn(async () => payload) });

describe('declaration analysis UI', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockFetchWithAuth.mockReset();
  });
  afterEach(() => {
    jest.runOnlyPendingTimers();
    jest.useRealTimers();
  });

  test('filters stored provider internals and announces a visible retry failure', async () => {
    mockFetchWithAuth
      .mockResolvedValueOnce(response(true, { status: 'failed', error_message: 'openrouter provider secret /tmp/error' }))
      .mockResolvedValueOnce(response(false, { detail: 'provider_internal_error' }));
    render(<AnalysisStatusBadge trustId="t1" docId="d1" category="trust_instrument" />);
    const initial = await screen.findByRole('alert');
    expect(initial).not.toHaveTextContent('openrouter');
    expect(initial).toHaveTextContent('Document analysis could not be completed');
    const retry = screen.getByRole('button', { name: 'Retry document analysis' });
    await act(async () => { fireEvent.click(retry); });
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('Analysis could not be restarted'));
    expect(mockFetchWithAuth).toHaveBeenCalledWith('/trusts/t1/document-analysis/reanalyze', { method: 'POST' });
    expect(screen.getByRole('button', { name: 'Retry document analysis' })).toBeEnabled();
  });

  test('announces progress and failure with accessible retry alternatives', () => {
    const { rerender } = render(<AnalyzingStep hintIndex={0} progressHints={['Reading the document']} onBack={jest.fn()} onRetry={jest.fn()} onEnterManually={jest.fn()} />);
    expect(screen.getByRole('status')).toHaveAttribute('aria-live', 'polite');
    expect(screen.getByRole('status')).toHaveTextContent('Reading the document');
    rerender(<AnalyzingStep analysisError="We could not read this document." hintIndex={0} progressHints={['Reading']} onBack={jest.fn()} onRetry={jest.fn()} onEnterManually={jest.fn()} />);
    expect(screen.getByRole('alert')).toHaveAttribute('aria-live', 'assertive');
    expect(screen.getByRole('alert')).toHaveTextContent('We could not read this document.');
    expect(screen.getByRole('button', { name: 'Try Again - Re-upload' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Enter Manually' })).toBeEnabled();
  });
});
