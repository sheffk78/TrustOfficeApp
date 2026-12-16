import React from 'react';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import PricingPage from '@/pages/PricingPage';
import { useAuth } from '@/context/AuthContext';

const mockNavigate = jest.fn();
jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock('@/utils/utm', () => ({ getUtmParams: () => ({}) }));
jest.mock('@/utils/analytics', () => ({ trackCheckoutInitiated: jest.fn() }));
jest.mock('react-router-dom', () => ({
  useSearchParams: () => [new URLSearchParams(mockSearchParams), jest.fn()],
  useNavigate: () => mockNavigate,
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  Navigate: ({ to }) => <span data-testid="navigate">{to}</span>,
  useParams: () => ({}), useLocation: () => ({ pathname: '/', search: '' }),
  Routes: ({ children }) => <>{children}</>, Route: () => null,
}));
let mockSearchParams = '';

const connectQuery = (plan = 'wingpoint', billing = 'monthly') =>
  `wp=1&action=subscribe&plan=${plan}&billing=${billing}&wp_ref=WP-20261124-0001` +
  '&email=member%40example.com&coupon=WPSPECIAL&trust_name=Family%20Trust' +
  `&redirect_url=${encodeURIComponent('https://wingpointtrust.com/cb?app_id=app_abc')}&app_id=app_abc`;

function createMockXhr(response = { checkout_url: 'https://checkout.stripe.com/mock' }) {
  return jest.fn().mockImplementation(() => {
    const instance = {
      open: jest.fn(), setRequestHeader: jest.fn(),
      send: jest.fn((data) => {
        instance._sentData = data;
        Promise.resolve().then(() => {
          Object.assign(instance, { readyState: 4, status: 200, responseText: JSON.stringify(response) });
          if (instance.onreadystatechange) instance.onreadystatechange();
        });
      }), onreadystatechange: null, onerror: null,
    };
    return instance;
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  mockSearchParams = '';
  useAuth.mockReturnValue({ user: null });
  window.sessionStorage.clear();
});

describe('WingPoint activation: plan then cadence then one CTA', () => {
  test('clear activation headline, default eligible special, no public offer detour', () => {
    mockSearchParams = connectQuery();
    render(<PricingPage />);
    expect(screen.getByRole('heading', { name: 'Activate your WingPoint trust', level: 1 })).toBeInTheDocument();
    const section = screen.getByTestId('wp-preselected-card');
    expect(within(section).getByRole('radio', { name: /WingPoint Special — Unlimited Trusts/ })).toHaveAttribute('aria-checked', 'true');
    expect(within(section).getByRole('radio', { name: /Trustee — One Trust/ })).toHaveAttribute('aria-checked', 'false');
    expect(within(section).getByTestId('wp-selection-summary')).toHaveTextContent('$99/month');
    expect(screen.queryByTestId('tier-card-estate')).not.toBeInTheDocument();
    expect(screen.queryByTestId('tier-card-advisor')).not.toBeInTheDocument();
    expect(screen.queryByTestId('wp-see-other-plans-link')).not.toBeInTheDocument();
    expect(within(section).getAllByRole('button').filter((b) => /secure checkout|Create account or sign in/.test(b.textContent))).toHaveLength(1);
  });

  test.each([
    ['wingpoint_trustee', 'monthly', '$79/month'],
    ['wingpoint_trustee', 'annual', '$758/year ($63.17/month equivalent)'],
    ['wingpoint', 'monthly', '$99/month'],
    ['wingpoint', 'annual', '$948/year ($79/month equivalent)'],
  ])('anonymous %s/%s preserves plan, cadence, referral, trust and connect identity', async (plan, billing, price) => {
    mockSearchParams = connectQuery(plan, billing);
    render(<PricingPage />);
    const section = screen.getByTestId('wp-preselected-card');
    expect(within(section).getByTestId('wp-selection-summary')).toHaveTextContent(price);
    fireEvent.click(within(section).getByTestId('wp-confirm-plan-btn'));
    const target = mockNavigate.mock.calls.find(([to]) => to.startsWith('/connect/wingpoint?'))[0];
    const params = new URLSearchParams(target.split('?')[1]);
    expect(Object.fromEntries(params)).toMatchObject({
      wp: '1', action: 'subscribe', plan, billing,
      wp_ref: 'WP-20261124-0001', email: 'member@example.com', coupon: 'WPSPECIAL',
      trust_name: 'Family Trust', app_id: 'app_abc', redirect_url: 'https://wingpointtrust.com/cb?app_id=app_abc',
    });
    expect(target).not.toMatch(/password|auth_token|code=/i);
  });

  test('changing plan and cadence updates URL + resume before auth', () => {
    mockSearchParams = connectQuery();
    const { rerender } = render(<PricingPage />);
    let section = screen.getByTestId('wp-preselected-card');
    fireEvent.click(within(section).getByTestId('wp-plan-single-trust'));
    mockSearchParams = new URLSearchParams(mockNavigate.mock.calls.at(-1)[0].split('?')[1]).toString();
    rerender(<PricingPage />);
    section = screen.getByTestId('wp-preselected-card');
    fireEvent.click(within(section).getByTestId('wp-cadence-annual'));
    const selectionCall = mockNavigate.mock.calls.filter(([to]) => typeof to === 'string' && to.startsWith('/pricing?')).at(-1)[0];
    const params = new URLSearchParams(selectionCall.split('?')[1]);
    expect(params.get('plan')).toBe('wingpoint_trustee');
    expect(params.get('billing')).toBe('annual');
    expect(params.get('wp_ref')).toBe('WP-20261124-0001');
    expect(JSON.stringify(params)).not.toContain('password');
  });

  test('arrow keys move and select both package choices with roving tabindex', () => {
    mockSearchParams = connectQuery();
    const { rerender } = render(<PricingPage />);
    let unlimited = screen.getByTestId('wp-plan-unlimited');
    let single = screen.getByTestId('wp-plan-single-trust');
    expect(unlimited).toHaveAttribute('tabindex', '0');
    expect(single).toHaveAttribute('tabindex', '-1');
    unlimited.focus();
    fireEvent.keyDown(unlimited, { key: 'ArrowLeft' });
    expect(mockNavigate).toHaveBeenLastCalledWith(expect.stringContaining('plan=wingpoint_trustee'));
    mockSearchParams = new URLSearchParams(mockNavigate.mock.calls.at(-1)[0].split('?')[1]).toString();
    rerender(<PricingPage />);
    unlimited = screen.getByTestId('wp-plan-unlimited');
    single = screen.getByTestId('wp-plan-single-trust');
    expect(document.activeElement).toBe(single);
    expect(single).toHaveAttribute('aria-checked', 'true');
    expect(single).toHaveAttribute('tabindex', '0');
    fireEvent.keyDown(single, { key: 'End' });
    expect(mockNavigate).toHaveBeenLastCalledWith(expect.stringContaining('plan=wingpoint'));
    mockSearchParams = new URLSearchParams(mockNavigate.mock.calls.at(-1)[0].split('?')[1]).toString();
    rerender(<PricingPage />);
    unlimited = screen.getByTestId('wp-plan-unlimited');
    expect(document.activeElement).toBe(unlimited);
  });

  test('package selection is visibly step 1 before billing step 2', () => {
    mockSearchParams = connectQuery();
    render(<PricingPage />);
    expect(screen.getByText('1. Choose number of trusts')).toBeInTheDocument();
    expect(screen.getByText('2. Choose billing frequency')).toBeInTheDocument();
  });


  test('authenticated post-checkout path returns to connect, not guest password setup', () => {
    mockSearchParams = connectQuery('wingpoint_trustee', 'annual');
    useAuth.mockReturnValue({ user: { id: 42, email: 'wp@example.com', is_wingpoint: true, subscription: { is_active: false } } });
    render(<PricingPage />);
    expect(screen.getByTestId('wp-confirm-plan-btn')).toHaveTextContent('Continue to secure checkout');
    expect(screen.queryByTestId('guest-checkout-modal')).not.toBeInTheDocument();
  });

  test('unknown Google identity resumes the same scoped WP purchase selection', () => {
    mockSearchParams = `${connectQuery()}&error=google_account_not_found`;
    render(<PricingPage />);
    expect(screen.getByTestId('wp-plan-unlimited')).toHaveAttribute('aria-checked', 'true');
    expect(screen.getByText('Choose Trustee ($79/month or $758/year) for one trust, or WingPoint Special ($99/month or $948/year) for unlimited trusts.', { exact: false })).toBeInTheDocument();
  });

  test('incomplete connect context routes to explicit sign-in, not a signup loop', () => {
    mockSearchParams = 'wp=1&action=subscribe&plan=wingpoint_trustee&billing=annual&email=member%40example.com&wp_ref=WP-20261124-0001';
    render(<PricingPage />);
    fireEvent.click(screen.getByTestId('wp-confirm-plan-btn'));
    const target = mockNavigate.mock.calls.filter(([to]) => typeof to === 'string' && to.startsWith('/login?')).at(-1)[0];
    expect(target).toMatch(/^\/login\?/);
    expect(target).toContain('plan=wingpoint_trustee');
    expect(target).toContain('billing=annual');
  });

  test('incomplete link does not promise free account creation', () => {
    mockSearchParams = 'wp=1&action=subscribe&plan=wingpoint&wp_ref=WP-20261124-0001';
    render(<PricingPage />);
    expect(screen.getByTestId('wp-connect-context-note')).toHaveTextContent(/New to TrustOffice.*secure WingPoint activation link/i);
  });
});

describe('WingPoint authenticated checkout: all four combinations', () => {
  let mockXHR;
  let originalLocation;
  beforeEach(() => {
    mockXHR = createMockXhr();
    global.XMLHttpRequest = mockXHR;
    originalLocation = window.location;
    delete window.location;
    window.location = { href: '', origin: 'http://localhost' };
    useAuth.mockReturnValue({ user: { id: 42, email: 'wp@example.com', is_wingpoint: true, subscription: { is_active: false } } });
  });
  afterEach(() => { window.location = originalLocation; });

  test.each([
    ['wingpoint_trustee', 'monthly'], ['wingpoint_trustee', 'annual'],
    ['wingpoint', 'monthly'], ['wingpoint', 'annual'],
  ])('%s/%s posts exact selected checkout payload and preserves cancel/back', async (plan, billing) => {
    mockSearchParams = connectQuery(plan, billing);
    render(<PricingPage />);
    fireEvent.click(screen.getByTestId('wp-confirm-plan-btn'));
    await waitFor(() => expect(mockXHR).toHaveBeenCalled());
    const xhr = mockXHR.mock.results[0].value;
    const sent = JSON.parse(xhr._sentData);
    expect(sent).toMatchObject({ plan_type: plan, billing_period: billing, wp_ref: 'WP-20261124-0001', promotion_code: 'WPSPECIAL' });
    expect(decodeURIComponent(sent.cancel_url)).toContain(`plan=${plan}`);
    expect(decodeURIComponent(sent.cancel_url)).toContain(`billing=${billing}`);
    expect(decodeURIComponent(sent.cancel_url)).toContain('wp_ref=WP-20261124-0001');
    expect(decodeURIComponent(sent.success_url)).toContain('/connect/wingpoint?');
    expect(decodeURIComponent(sent.success_url)).toContain(`plan=${plan}`);
    await waitFor(() => expect(window.location.href).toBe('https://checkout.stripe.com/mock'));
  });

  test('signed-in member without wp query sees only eligible member choices', () => {
    mockSearchParams = '';
    render(<PricingPage />);
    expect(screen.getByTestId('wp-preselected-card')).toBeInTheDocument();
    expect(screen.getByTestId('wp-selection-summary')).toHaveTextContent('$99/month');
    expect(screen.queryByTestId('tier-card-estate')).not.toBeInTheDocument();
  });
});
