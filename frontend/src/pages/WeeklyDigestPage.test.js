import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import WeeklyDigestPage from '@/pages/WeeklyDigestPage';

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({
    selectedTrust: { trust_id: 't_1', trust_name: 'Test Trust' },
    user: { user_id: 'u_1' },
    // Sidebar needs trusts array
    trusts: [],
    loading: false,
  }),
}));

jest.mock('@/utils/api', () => ({
  fetchWithAuth: jest.fn(),
}));
import { fetchWithAuth } from '@/utils/api';

jest.mock('@/components/Sidebar', () => ({ Sidebar: () => <nav data-testid="sidebar" /> }));
jest.mock('@/components/MobileBottomNav', () => ({ MobileBottomNav: () => <div data-testid="mobile-nav" /> }));
jest.mock('@/components/PageHeader', () => ({ __esModule: true, default: (props) => <div data-testid="page-header">{props.title}</div> }));

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

describe('WeeklyDigestPage', () => {
  beforeEach(() => {
    fetchWithAuth.mockReset();
  });

  it('renders page header', () => {
    render(<WeeklyDigestPage />);
    expect(screen.getByText(/Weekly Digest/i)).toBeInTheDocument();
  });

  it('loads and renders digest data', async () => {
    fetchWithAuth.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({
        changed_this_week: [{ title: 'Added bank account', description: 'Chase Checking #1234', link: '/banking' }],
        due_next_week: [],
        suggested_actions: [],
        generated_at: '2026-12-04T00:00:00Z',
      }),
    });

    render(<WeeklyDigestPage />);
    await waitFor(() => expect(screen.getByTestId('weekly-digest-view')).toBeInTheDocument());
    expect(screen.getByText(/Added bank account/i)).toBeInTheDocument();
  });

  it('shows retry when fetch fails', async () => {
    fetchWithAuth.mockRejectedValue(new Error('network'));
    render(<WeeklyDigestPage />);
    await waitFor(() => expect(screen.getByText(/Unable to load weekly digest/i)).toBeInTheDocument());
  });
});