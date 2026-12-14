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
jest.mock('@/utils/wingpointConnect', () => ({ pickWpRef: () => null }));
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

    // Open the guest checkout modal for a non-WP tier.
    const buttons = await screen.findAllByRole('button');
    const cta = buttons.find((b) => /get started|start|choose/i.test(b.textContent || ''));
    fireEvent.click(cta);

    await waitFor(() => {
      expect(screen.getByLabelText(/email/i)).toHaveValue('member@example.com');
    });
  });

  test('carries the email into the WingPoint-plan login redirect', async () => {
    mockSearchParams = 'email=member@example.com&wp=1';
    render(<PricingPage />);

    const buttons = await screen.findAllByRole('button');
    const wpButton = buttons.find((b) =>
      /wingpoint/i.test(b.textContent || '') && /start|connect/i.test(b.textContent || ''),
    );
    expect(wpButton).toBeTruthy();
    fireEvent.click(wpButton);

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

    const buttons = await screen.findAllByRole('button');
    const cta = buttons.find((b) => /get started|start|choose/i.test(b.textContent || ''));
    fireEvent.click(cta);

    await waitFor(() => {
      expect(screen.getByLabelText(/email/i)).toHaveValue('');
    });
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

    // WP banner should appear because user.is_wingpoint === true
    await waitFor(() => {
      expect(screen.getByTestId('wp-welcome-banner')).toBeInTheDocument();
    });

    // WP preselected cards section visible
    const wpSection = screen.getByTestId('wp-preselected-card');
    expect(wpSection).toBeInTheDocument();

    // WingPoint unlimited plan pricing (member rate) — default monthly view
    const wpPlanHeading = screen.getByRole('heading', { name: 'WingPoint Plan' });
    const wpCard = wpPlanHeading.closest('.card-trust');
    expect(within(wpCard).getByText(/\$99/)).toBeInTheDocument();           // monthly price visible
    expect(within(wpCard).getByText(/Save 20%/)).toBeInTheDocument();       // annual upsell visible

    // 1-trust Trustee plan pricing (member rate)
    const trusteeHeading = screen.getByRole('heading', { name: 'Trustee Plan' });
    const trusteeCard = trusteeHeading.closest('.card-trust');
    expect(within(trusteeCard).getByText(/\$79/)).toBeInTheDocument();       // monthly
    expect(within(trusteeCard).getByText(/billed monthly/)).toBeInTheDocument(); // monthly billing text
  });

  test('(2) clicking WingPoint annual sends plan_type=wingpoint + billing_period=annual, never estate', async () => {
    mockSearchParams = '';
    useAuth.mockReturnValue({
      user: { id: 42, email: 'wp@example.com', is_wingpoint: true, subscription: { is_active: false } },
    });

    render(<PricingPage />);

    const wpSection = screen.getByTestId('wp-preselected-card');

    // Switch the WingPoint card to Annual (second "Annual" button in the section)
    const annualBtns = within(wpSection).getAllByRole('button', { name: /Annual/i });
    expect(annualBtns.length).toBe(2); // trustee card annual + WingPoint card annual
    fireEvent.click(annualBtns[1]);    // WingPoint card annual toggle

    // Click the WingPoint plan checkout button
    const wpBtn = within(wpSection).getByTestId('wp-confirm-wingpoint-btn');
    fireEvent.click(wpBtn);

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
      expect(screen.getByTestId('wp-welcome-banner')).toBeInTheDocument();
    });

    expect(screen.getByTestId('wp-preselected-card')).toBeInTheDocument();
  });
});
