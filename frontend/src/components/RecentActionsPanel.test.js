import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import RecentActionsPanel from '@/components/RecentActionsPanel';

jest.mock('@/utils/api', () => ({
  fetchWithAuth: jest.fn(),
}));

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

import { fetchWithAuth } from '@/utils/api';

const Wrapper = ({ children }) => <MemoryRouter>{children}</MemoryRouter>;

describe('RecentActionsPanel', () => {
  beforeEach(() => {
    fetchWithAuth.mockClear();
  });

  it('shows loading state while fetching', () => {
    fetchWithAuth.mockReturnValue(new Promise(() => {}));
    render(<Wrapper><RecentActionsPanel /></Wrapper>);
    expect(screen.getByText(/Loading/i)).toBeInTheDocument();
  });

  it('renders actions with status badges and deep links', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      json: async () => [
        {
          id: 'a1',
          title: 'Distribution to Maya',
          status: 'approved',
          timestamp: new Date(Date.now() - 300000).toISOString(),
          record_id: 'dist_123',
          deep_link: '/distributions',
        },
        {
          id: 'a2',
          title: 'Minutes Q4',
          status: 'pending',
          timestamp: new Date(Date.now() - 600000).toISOString(),
          record_id: 'min_456',
        },
        {
          id: 'a3',
          title: 'Asset update',
          status: 'failed',
          timestamp: new Date(Date.now() - 900000).toISOString(),
        },
      ],
    });
    render(<Wrapper><RecentActionsPanel /></Wrapper>);

    await waitFor(() => expect(screen.getByText('Distribution to Maya')).toBeInTheDocument());

    expect(screen.getByText('Distribution to Maya')).toBeInTheDocument();
    expect(screen.getByText('Minutes Q4')).toBeInTheDocument();
    expect(screen.getByText('Asset update')).toBeInTheDocument();

    // Status badges
    expect(screen.getByText('Approved')).toBeInTheDocument();
    expect(screen.getByText('Pending')).toBeInTheDocument();
    expect(screen.getByText('Failed')).toBeInTheDocument();

    // Deep link
    const link = screen.getByRole('link', { name: /Open/i });
    expect(link.getAttribute('href')).toBe('/distributions');
  });

  it('shows empty state when no actions exist', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      json: async () => [],
    });
    render(<Wrapper><RecentActionsPanel /></Wrapper>);
    await waitFor(() => expect(screen.getByText(/No recent actions/i)).toBeInTheDocument());
  });

  it('gracefully handles fetch errors', async () => {
    fetchWithAuth.mockResolvedValue({ ok: false, status: 500 });
    render(<Wrapper><RecentActionsPanel /></Wrapper>);
    await waitFor(() => expect(screen.getByText(/No recent actions/i)).toBeInTheDocument());
  });

  it('shows record id when there is no deep link', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      json: async () => [
        { id: 'a1', title: 'Add Beneficiary', status: 'approved', record_id: 'ben_789', timestamp: new Date().toISOString() },
      ],
    });
    render(<Wrapper><RecentActionsPanel /></Wrapper>);
    await waitFor(() => expect(screen.getByText('ben_789')).toBeInTheDocument());
  });
});
