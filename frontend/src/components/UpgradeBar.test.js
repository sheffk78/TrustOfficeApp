import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { UpgradeBar } from './UpgradeBar';

let mockAuth = {};
jest.mock('@/context/AuthContext', () => ({ useAuth: () => mockAuth }));

const subscription = { status: 'expired', is_active: false };

describe('UpgradeBar WingPoint purchase state', () => {
  it('offers the connected WingPoint member plan instead of claiming a free trial ended', () => {
    mockAuth = {
      user: { email: 'member@example.com', wp_ref: 'wp-synthetic-123' },
      subscription,
      subscriptionExpired: true,
      isReadOnly: true,
      loading: false,
    };
    render(<MemoryRouter><UpgradeBar /></MemoryRouter>);
    expect(screen.getByText('Choose a plan to activate your trust workspace')).toBeInTheDocument();
    expect(screen.queryByText('Your free access has ended')).not.toBeInTheDocument();
    const link = screen.getByRole('link');
    const params = new URLSearchParams(link.getAttribute('href').split('?')[1]);
    expect(params.get('wp_ref')).toBe('wp-synthetic-123');
    expect(params.get('plan')).toBe('wingpoint_trustee');
    expect(params.get('billing')).toBe('annual');
  });

  it('keeps the ordinary expired-account behavior unchanged', () => {
    mockAuth = {
      user: { email: 'ordinary@example.com' },
      subscription,
      subscriptionExpired: true,
      isReadOnly: true,
      loading: false,
    };
    render(<MemoryRouter><UpgradeBar /></MemoryRouter>);
    expect(screen.getByText('Your free access has ended')).toBeInTheDocument();
    expect(screen.getByRole('link')).toHaveAttribute('href', '/settings/billing');
  });
});
