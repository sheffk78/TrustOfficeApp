import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import DeadlineInboxCard from '@/components/DeadlineInboxCard';

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({
    selectedTrust: { trust_id: 't_1', trust_name: 'Test Trust' },
    user: { user_id: 'u_1' },
    trusts: [],
  }),
}));

jest.mock('@/utils/api', () => ({
  fetchWithAuth: jest.fn(),
}));
import { fetchWithAuth } from '@/utils/api';

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('DeadlineInboxCard', () => {
  beforeEach(() => {
    fetchWithAuth.mockReset();
  });

  it('shows loading state initially', () => {
    fetchWithAuth.mockImplementation(() => new Promise(() => {}));
    render(<DeadlineInboxCard />);
    expect(screen.getByTestId('deadline-inbox-loading')).toBeInTheDocument();
  });

  it('fetches and renders deadlines from upcoming and overdue endpoints', async () => {
    fetchWithAuth.mockImplementation((url) => {
      if (url.includes('/deadlines/upcoming')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([{ id: 'dl_1', title: 'File taxes', due_date: '2026-12-10', category: 'tax', priority: 'high' }]) });
      }
      if (url.includes('/deadlines/overdue')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
      }
      return Promise.resolve({ ok: false });
    });

    render(<DeadlineInboxCard />);
    await waitFor(() => expect(screen.getByText(/File taxes/i)).toBeInTheDocument());
  });

  it('handles fetch errors gracefully', async () => {
    fetchWithAuth.mockRejectedValue(new Error('network'));
    render(<DeadlineInboxCard />);
    // Should render something - loading or error, but not crash
    await waitFor(() => {
      const card = screen.queryByTestId('deadline-inbox-loading') || screen.queryByTestId('deadline-inbox');
      expect(card).toBeNull(); // Error state uses inline render
    });
  });
});