// Connect Flow v2 — the WingPoint-known email reaches the pricing flow.
//
// The connect handoff passes the member's known email as &email=
// so the pricing page can prefill the checkout form (and the WP-plan login
// redirect) instead of making the member retype the address.
/* global Storage */
import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import PricingPage from '@/pages/PricingPage';
import { useAuth } from '@/context/AuthContext';

const mockNavigate = jest.fn();

jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('sonner', () => ({
  toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() },
}));
jest.mock('@/utils/utm', () => ({ getUtmParams: () => ({}) }));
jest.mock('@/utils/analytics', () => ({ trackCheckoutInitiated: jest.fn() }));
jest.mock('@/utils/wingpointConnect', () => {
  const actual = jest.requireActual('@/utils/wingpointConnect');
  return { ...actual, pickWpRef: () => null };
});
jest.mock('react-router-dom', () => ({
  useSearchParams: () => [new URLSearchParams(mockSearchParams), jest.fn()],
  useNavigate: () => mockNavigate,
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  Navigate: ({ to }) => <span data-testid="navigate">{to}</span>,
  useParams: () => ({}),
  useLocation: () => ({ pathname: '/', search: '' }),
  Routes: ({ children }) => <>{children}</>,
  Route: () => null,
}));

let mockSearchParams = '';

beforeEach(() => {
  jest.clearAllMocks();
  mockSearchParams = '';
  useAuth.mockReturnValue({ user: null });
});

describe('PricingPage — WingPoint email prefill', () => {
  test('prefills the guest-checkout email from the ?email= param', async () => {
    mockSearchParams = 'email=member@example.com&wp=1&plan=wingpoint';
    render(<PricingPage />);

    fireEvent.click(screen.getByTestId('wp-confirm-plan-btn'));
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expect(mockNavigate.mock.calls[0][0]).toContain('email=member%40example.com');
  });

  test('carries the email into the WingPoint-plan login redirect', async () => {
    mockSearchParams = 'email=member@example.com&wp=1';
    render(<PricingPage />);

    fireEvent.click(screen.getByTestId('wp-confirm-plan-btn'));

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalled();
    });
    const target = mockNavigate.mock.calls[0][0];
    expect(target).toContain('/login?');
    expect(target).toContain('email=member%40example.com');
    expect(target).toContain('wp=1');
  });

  test('leaves the email empty when no ?email= param is present', async () => {
    mockSearchParams = 'wp=1';
    render(<PricingPage />);

    fireEvent.click(screen.getByTestId('wp-confirm-plan-btn'));
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expect(new URLSearchParams(mockNavigate.mock.calls[0][0].split('?')[1]).get('email')).toBeNull();
  });
});

// ========================================================================
// Regression tests for account-aware WingPoint pricing fix
// JOB-20261214-WP-TO-BRANDON
// Scope: signed-in is_wingpoint member without ?wp=1 must see member cards
// and member pricing, and checkout payload must be correct.
// ========================================================================

function createMockXhr(response = { checkout_url: 'https://stripe.com/checkout-mock' }, status = 200) {
  return jest.fn().mockImplementation(() => {
    const instance = {
      open: jest.fn(),
      setRequestHeader: jest.fn(),
      send: jest.fn((data) => {
        instance._sentData = data;
        // Resolve asynchronously so the Promise in xhrPost settles
        Promise.resolve().then(() => {
          Object.assign(instance, { readyState: 4, status, responseText: JSON.stringify(response) });
          if (typeof instance.onreadystatechange === 'function') {
            instance.onreadystatechange();
          }
        });
      }),
      onreadystatechange: null,
      onerror: null,
    };
    return instance;
  });
}

describe('PricingPage — account-aware WingPoint regression (JOB-20261214)', () => {
  let mockXHR;
  let origLocation;

  beforeEach(() => {
    mockXHR = createMockXhr();
    global.XMLHttpRequest = mockXHR;
    origLocation = window.location;
    delete window.location;
    window.location = { href: '' };
    jest.spyOn(Storage.prototype, 'getItem').mockImplementation(() => 'mock-token');
  });

  afterEach(() => {
    jest.restoreAllMocks();
    window.location = origLocation;
  });

  test('(1) signed-in is_wingpoint member with NO wp=1 sees member cards and member pricing', async () => {
    mockSearchParams = ''; // no wp=1 in URL
    useAuth.mockReturnValue({
      user: { id: 42, email: 'wp@example.com', is_wingpoint: true, subscription: { is_active: false } },
    });

    render(<PricingPage />);

    await waitFor(() => {
      expect(screen.getByTestId('wp-preselected-card')).toBeInTheDocument();
    });

    // WP preselected cards section visible
    const wpSection = screen.getByTestId('wp-preselected-card');
    expect(wpSection).toBeInTheDocument();

    expect(wpSection).toHaveTextContent('Trustee — One Trust');
    expect(wpSection).toHaveTextContent('WingPoint Special — Unlimited Trusts');
    expect(wpSection).toHaveTextContent('$79/month or $780/year');
    expect(within(wpSection).getAllByText('$99/month or $948/year')).toHaveLength(1);
  });

  test('(2) clicking WingPoint annual sends plan_type=wingpoint + billing_period=annual, never estate', async () => {
    mockSearchParams = '';
    useAuth.mockReturnValue({
      user: { id: 42, email: 'wp@example.com', is_wingpoint: true, subscription: { is_active: false } },
    });

    const { rerender } = render(<PricingPage />);

    let wpSection = screen.getByTestId('wp-preselected-card');
    fireEvent.click(within(wpSection).getByTestId('wp-cadence-annual'));
    mockSearchParams = new URLSearchParams(mockNavigate.mock.calls.at(-1)[0].split('?')[1]).toString();
    rerender(<PricingPage />);
    wpSection = screen.getByTestId('wp-preselected-card');
    fireEvent.click(within(wpSection).getByTestId('wp-confirm-plan-btn'));

    await waitFor(() => {
      expect(mockXHR).toHaveBeenCalled();
    });

    const xhrInstance = mockXHR.mock.results[0].value;
    expect(xhrInstance.open).toHaveBeenCalledWith(
      'POST',
      expect.stringContaining('/api/subscription/create-checkout'),
      true
    );

    const sent = JSON.parse(xhrInstance._sentData);
    expect(sent).toMatchObject({
      plan_type: 'wingpoint',
      billing_period: 'annual',
    });
    expect(sent.plan_type).not.toBe('estate');
  });

  test('(3) unauthenticated no-wp public visitor retains public pricing', async () => {
    mockSearchParams = '';
    useAuth.mockReturnValue({ user: null });

    render(<PricingPage />);

    // WP banner should NOT appear
    expect(screen.queryByTestId('wp-welcome-banner')).not.toBeInTheDocument();

    // Public pricing tiers visible
    expect(screen.getByTestId('tier-card-trustee')).toBeInTheDocument();
    expect(screen.getByTestId('tier-card-estate')).toBeInTheDocument();
    expect(screen.getByTestId('tier-card-advisor')).toBeInTheDocument();

    // Public Estate price ($189) inside the public Estate card
    const estateCard = screen.getByTestId('tier-card-estate');
    expect(within(estateCard).getByText(/189/)).toBeInTheDocument();
  });

  test('(4) WP-flagged direct URL (?wp=1) behavior remains intact', async () => {
    mockSearchParams = 'wp=1';
    useAuth.mockReturnValue({ user: null });

    render(<PricingPage />);

    await waitFor(() => {
      expect(screen.getByTestId('wp-preselected-card')).toBeInTheDocument();
    });
  });
});
