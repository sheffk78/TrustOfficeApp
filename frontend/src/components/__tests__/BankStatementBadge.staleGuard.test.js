import React from 'react';
import { render, screen, waitFor, act } from '@testing-library/react';
import BankStatementBadge from '../BankStatementBadge';

/**
 * These tests exist to prove the guard DROPS a response for a trust the user
 * is no longer viewing. Without the guard, trust A's balance renders under
 * trust B's documents — wrong money against the wrong trust, silently.
 */
jest.mock('@/utils/api', () => ({
  fetchWithAuth: jest.fn(),
}));
jest.mock('@/utils/errors', () => ({
  showError: jest.fn(),
}));
jest.mock('sonner', () => ({
  toast: { error: jest.fn(), success: jest.fn() },
}));

const { fetchWithAuth } = require('@/utils/api');

const statementFor = (trustId) => ({
  statements: [
    {
      statement_id: `stmt_${trustId}`,
      extraction_status: 'extracted',
      bank_name: `Bank of ${trustId}`,
      account_last_four: '1111',
      beginning_balance: 100,
      ending_balance: 900,
      bank_account_id: 'acct_1',
    },
  ],
});

describe('BankStatementBadge stale-response guard', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('renders the statement for the trust being viewed', async () => {
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/bank-statements')) {
        return Promise.resolve({ ok: true, json: async () => statementFor('t_1') });
      }
      return Promise.resolve({ ok: true, json: async () => [] });
    });

    render(<BankStatementBadge trustId="t_1" vaultDocId="doc_1" />);

    await waitFor(() => {
      expect(screen.getByText('Bank of t_1')).toBeInTheDocument();
    });
  });

  it('does not paint trust A data after switching to trust B (slow A response)', async () => {
    // A resolves LATE and with A's data; B resolves fast. If the guard is
    // absent, A lands last and overwrites B.
    let releaseA;
    const slowA = new Promise((resolve) => {
      releaseA = resolve;
    });

    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/bank-statements')) {
        if (url.includes('t_1')) {
          return slowA.then(() => ({ ok: true, json: async () => statementFor('t_1') }));
        }
        return Promise.resolve({ ok: true, json: async () => statementFor('t_2') });
      }
      return Promise.resolve({ ok: true, json: async () => [] });
    });

    const { rerender } = render(<BankStatementBadge trustId="t_1" vaultDocId="doc_1" />);

    // User switches trust before A comes back.
    rerender(<BankStatementBadge trustId="t_2" vaultDocId="doc_1" />);

    await waitFor(() => {
      expect(screen.getByText('Bank of t_2')).toBeInTheDocument();
    });

    // A's response finally arrives. Flush it properly: without act + a real
    // tick, A's setState never runs before the assertion and the test passes
    // even with the guard deleted (proven by negative control).
    await act(async () => {
      releaseA();
    });
    await act(async () => {
      await new Promise((r) => setTimeout(r, 50));
    });

    // THE assertion: A's stale data must never appear.
    expect(screen.queryByText('Bank of t_1')).not.toBeInTheDocument();
    expect(screen.getByText('Bank of t_2')).toBeInTheDocument();
  });
});
