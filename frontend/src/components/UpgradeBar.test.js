import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { UpgradeBar, pickMessage } from './UpgradeBar';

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

describe('pickMessage — trust limit boundary', () => {
  const at = (trust_count, trust_limit, extra = {}) => ({
    user: { email: 'ordinary@example.com' },
    subscription: { plan_type: 'trustee', is_active: true, trust_count, trust_limit, ...extra },
    subscriptionExpired: false,
    isReadOnly: false,
  });

  it('speaks at the cap even when the backend has not flagged needs_upgrade', () => {
    // needs_upgrade is only true when count > limit, so gating on it alone left
    // a user sitting AT 1-of-1 with no prompt at all.
    const msg = pickMessage(at(1, 1));
    expect(msg).not.toBeNull();
    expect(msg.key).toBe('trust-limit');
    expect(msg.title).toMatch(/supports 1 trust\b/i);
    expect(msg.title).toMatch(/reached your limit/i);
    expect(msg.title).not.toMatch(/but you have/);
  });

  it('still reports overage as overage, not as "reached"', () => {
    const msg = pickMessage(at(3, 2));
    expect(msg.title).toMatch(/supports 2 trusts but you have 3/i);
    expect(msg.title).not.toMatch(/reached your limit/i);
  });

  it('stays silent below the cap', () => {
    expect(pickMessage(at(1, 8))).toBeNull();
  });

  it('never fires for forever_free, including over the cap', () => {
    expect(pickMessage(at(5, 1, { plan_type: 'forever_free' }))).toBeNull();
  });
});
