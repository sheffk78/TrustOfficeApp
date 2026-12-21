import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';

const mockFetchWithAuth = jest.fn();
jest.mock('@/utils/api', () => ({ fetchWithAuth: (...args) => mockFetchWithAuth(...args) }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

import ProtonConnectModal from '../ProtonConnectModal';

function mockResponse(ok, body, status = ok ? 200 : 503) {
  return { ok, status, json: jest.fn(async () => body) };
}

describe('ProtonConnectModal', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    mockFetchWithAuth.mockReset();
    window.open = jest.fn(() => ({ close: jest.fn(), closed: false }));
  });
  afterEach(() => {
    // RTL cleanup unmounts the dialog and clears its polling timers.
    jest.clearAllTimers();
    jest.useRealTimers();
  });

  test('has a named modal and announces progress', async () => {
    mockFetchWithAuth.mockResolvedValue(mockResponse(true, { sign_in_url: 'https://proton.example/sign-in' }));
    render(<ProtonConnectModal open onClose={jest.fn()} onConnected={jest.fn()} />);
    expect(screen.getByRole('dialog', { name: 'Connect Proton Drive' })).toHaveAttribute('data-state', 'open');
    expect(screen.getByRole('dialog')).toHaveAttribute('aria-describedby');
    await act(async () => { fireEvent.click(screen.getByTestId('proton-start-connect')); });
    expect(await screen.findByTestId('proton-progress')).toHaveAttribute('aria-live', 'polite');
    expect(screen.getByTestId('proton-progress')).toHaveTextContent('Waiting for you to finish signing in');
  });

  test('parses a terminal failed response once, exposes safe failure, and supports retry', async () => {
    const start = mockResponse(true, { sign_in_url: 'https://proton.example/sign-in' });
    const poll = mockResponse(true, { status: 'failed', message: 'secret /tmp/provider-token raw details' });
    mockFetchWithAuth.mockResolvedValueOnce(start).mockResolvedValueOnce(poll);
    render(<ProtonConnectModal open onClose={jest.fn()} onConnected={jest.fn()} />);
    await act(async () => { fireEvent.click(screen.getByTestId('proton-start-connect')); });
    await act(async () => { jest.advanceTimersByTime(3000); });
    expect(poll.json).toHaveBeenCalledTimes(1);
    const error = await screen.findByTestId('proton-terminal-error');
    expect(error).toHaveAttribute('role', 'alert');
    expect(error).not.toHaveTextContent('secret /tmp/provider-token');
    expect(error).toHaveTextContent('Proton sign-in could not be completed');
    expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
    expect(window.open).toHaveBeenCalledTimes(1);
  });

  test('shows a visible, accessible terminal error when start returns a provider detail code', async () => {
    const start = mockResponse(false, { detail: 'proton_bridge_secret_raw_detail' });
    mockFetchWithAuth.mockResolvedValueOnce(start);
    render(<ProtonConnectModal open onClose={jest.fn()} />);
    await act(async () => { fireEvent.click(screen.getByTestId('proton-start-connect')); });
    expect(start.json).toHaveBeenCalledTimes(1);
    const error = await screen.findByRole('alert');
    expect(error).toHaveTextContent('Proton sign-in could not be completed');
    expect(error).not.toHaveTextContent('proton_bridge_secret_raw_detail');
  });
});
