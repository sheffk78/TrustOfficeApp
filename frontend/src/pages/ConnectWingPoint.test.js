// Connect Flow v2 — component tests for the three connect branches.
// Spec: Kit/life/brands/TrustOffice/specs/2026-10-22-connect-flow-v2.md
import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import ConnectWingPoint from '@/pages/ConnectWingPoint';

const mockNavigate = jest.fn();
import { useAuth } from '@/context/AuthContext';

jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock('@/utils/errors', () => ({
  showError: jest.fn(),
  reportErrorToBackend: jest.fn(),
}));
jest.mock('@/utils/twoFactor', () => ({
  is2faChallenge: jest.fn(() => false),
  login2fa: jest.fn(),
  get2faRateLimitMessage: jest.fn(() => null),
  get2faAttemptsRemaining: jest.fn(() => null),
}));
jest.mock('@/hooks/use2faLockout', () => ({
  use2faLockout: () => ({ active: false, secondsLeft: 0, trigger: jest.fn(), clear: jest.fn() }),
  formatLockout: (s) => `${s}s`,
}));
jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

// The page talks to the API over XMLHttpRequest — stub it so we can drive
// each branch deterministically without a live backend.
const xhrState = { handlers: null, sent: [] };

class MockXHR {
  constructor() {
    this.readyState = 0;
    this.status = 0;
    this.responseText = '';
    xhrState.sent.push(this);
  }

  open(method, url) {
    this.method = method;
    this.url = url;
  }

  setRequestHeader() {}

  withCredentials = false;

  send(body) {
    this.body = body;
  }

  /** Drive a response back into the component. */
  respond(status, payload) {
    this.status = status;
    this.responseText = JSON.stringify(payload);
    this.readyState = 4;
    this.onreadystatechange();
  }
}

const WP_QUERY =
  'redirect_url=' + encodeURIComponent('https://wingpointtrust.com/trustoffice/callback?app_id=app_abc123')
  + '&wp_ref=WP-20260904-2517'
  + '&trust_name=' + encodeURIComponent('Lookout Point 5B Ministries')
  + '&email=member@example.com';

let mockSearchParams;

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

const authUser = {
  email: 'member@example.com',
  name: 'John Matthews',
  setUser: jest.fn(),
  loadTrusts: jest.fn().mockResolvedValue(undefined),
  loadSubscriptionState: jest.fn().mockResolvedValue(undefined),
  loading: false,
  user: null,
};

beforeEach(() => {
  jest.clearAllMocks();
  xhrState.sent = [];
  mockSearchParams = WP_QUERY;
  useAuth.mockReturnValue({ ...authUser });
  localStorage.clear();
  sessionStorage.clear();
  global.XMLHttpRequest = MockXHR;
});

/** Respond to the resolve call with a given branch state. */
async function resolveTo(state) {
  await waitFor(() => {
    expect(xhrState.sent.some((x) => x.url.includes('/api/wingpoint-connect/resolve'))).toBe(true);
  });
  const resolveReq = xhrState.sent.find((x) => x.url.includes('/api/wingpoint-connect/resolve'));
  await act(async () => {
    resolveReq.respond(200, { state, email_locked: state !== 'activated', verification_required: state === 'needs_activation' });
  });
}

describe('ConnectWingPoint — Connect Flow v2 branches', () => {
  test('branch (a): no account shows the prefilled, locked signup', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('new');

    expect(await screen.findByTestId('connect-wp-signup')).toBeInTheDocument();
    const emailInput = screen.getByTestId('connect-wp-signup-email');
    expect(emailInput).toHaveValue('member@example.com');
    // The WP-known email is locked.
    expect(emailInput).toHaveAttribute('readonly');
    expect(screen.getByTestId('connect-wp-signup-submit')).toHaveTextContent(/Create account & pay/i);
  });

  test('the fallback login Sign up opens the scoped account form instead of the generic pricing redirect', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('activated');

    fireEvent.click(screen.getByTestId('connect-wp-signup-link'));

    expect(await screen.findByTestId('connect-wp-signup')).toBeInTheDocument();
    expect(screen.getByTestId('connect-wp-signup-email')).toHaveValue('member@example.com');
    expect(mockNavigate).not.toHaveBeenCalled();
  });

  test('branch (a) puts the password field at the top of the form', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('new');

    const form = (await screen.findByTestId('connect-wp-signup')).querySelector('form');
    const fields = Array.from(form.querySelectorAll('input[data-testid]'));
    expect(fields.map((f) => f.getAttribute('data-testid'))).toEqual([
      'connect-wp-signup-password',
      'connect-wp-signup-email',
      'connect-wp-signup-name',
    ]);
  });

  test('branch (a) offers "Use a different email"', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('new');

    const escape = await screen.findByTestId('connect-wp-use-different-email');
    fireEvent.click(escape);

    // The escape is on the SIGNUP screen too — it must be reachable there.
    expect(screen.getByTestId('connect-wp-signup-email')).toHaveValue('');
    expect(screen.getByTestId('connect-wp-signup-email')).not.toHaveAttribute('readonly');
  });

  test('branch (b): never-activated account shows the set-a-password screen', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('needs_activation');

    expect(await screen.findByTestId('connect-wp-activate')).toBeInTheDocument();
    expect(screen.getByText(/Finish setting up your account/i)).toBeInTheDocument();
    const emailInput = screen.getByTestId('connect-wp-claim-email');
    expect(emailInput).toHaveValue('member@example.com');
    expect(emailInput).toHaveAttribute('readonly');
    expect(screen.getByTestId('connect-wp-request-code')).toBeInTheDocument();
  });

  test('branch (b) requests a verification code, then verifies it', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('needs_activation');

    fireEvent.click(await screen.findByTestId('connect-wp-request-code'));
    await waitFor(() => {
      expect(xhrState.sent.some((x) => x.url.includes('/api/wingpoint-connect/claim/request-code'))).toBe(true);
    });
    const codeReq = xhrState.sent.find((x) => x.url.includes('/claim/request-code'));
    expect(JSON.parse(codeReq.body).email).toBe('member@example.com');
    await act(async () => {
      codeReq.respond(200, { sent: true });
    });

    // The code + password form appears.
    const codeInput = await screen.findByTestId('connect-wp-claim-code');
    fireEvent.change(codeInput, { target: { value: '123456' } });
    fireEvent.change(screen.getByTestId('connect-wp-claim-password'), { target: { value: 'BrandNewPass1' } });
    fireEvent.click(screen.getByTestId('connect-wp-claim-submit'));

    await waitFor(() => {
      expect(xhrState.sent.some((x) => x.url.includes('/api/wingpoint-connect/claim/verify'))).toBe(true);
    });
    const verifyReq = xhrState.sent.find((x) => x.url.includes('/claim/verify'));
    const payload = JSON.parse(verifyReq.body);
    expect(payload.code).toBe('123456');
    expect(payload.new_password).toBe('BrandNewPass1');
    expect(payload.wp_ref).toBe('WP-20260904-2517');
  });

  test('branch (c): activated account shows the prefilled login', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('activated');

    expect(await screen.findByTestId('connect-wp-login')).toBeInTheDocument();
    const emailInput = screen.getByTestId('connect-wp-login-email');
    expect(emailInput).toHaveValue('member@example.com');
    expect(emailInput).toHaveAttribute('readonly');
  });

  test('branch (c) login posts to the normal login endpoint', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('activated');

    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'MyPassword1' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign In & Connect/i }));

    await waitFor(() => {
      expect(xhrState.sent.some((x) => x.url.includes('/api/auth/login'))).toBe(true);
    });
    const loginReq = xhrState.sent.find((x) => x.url.includes('/api/auth/login'));
    expect(JSON.parse(loginReq.body).email).toBe('member@example.com');
  });

  test('the login branch also offers "Use a different email"', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('activated');

    fireEvent.click(await screen.findByTestId('connect-wp-use-different-email'));
    const emailInput = screen.getByTestId('connect-wp-login-email');
    expect(emailInput).toHaveValue('');
    expect(emailInput).not.toHaveAttribute('readonly');
  });

  test('a resolve failure falls back to the login screen instead of dead-ending', async () => {
    render(<ConnectWingPoint />);
    await waitFor(() => {
      expect(xhrState.sent.some((x) => x.url.includes('/api/wingpoint-connect/resolve'))).toBe(true);
    });
    const resolveReq = xhrState.sent.find((x) => x.url.includes('/api/wingpoint-connect/resolve'));
    await act(async () => {
      resolveReq.respond(500, { detail: 'boom' });
    });

    expect(await screen.findByTestId('connect-wp-login')).toBeInTheDocument();
  });

  test('the resolve request carries the scoped WP connect context', async () => {
    render(<ConnectWingPoint />);
    await resolveTo('new');

    const resolveReq = xhrState.sent.find((x) => x.url.includes('/api/wingpoint-connect/resolve'));
    const payload = JSON.parse(resolveReq.body);
    expect(payload.wp_ref).toBe('WP-20260904-2517');
    expect(payload.app_id).toBe('app_abc123');
    expect(payload.email).toBe('member@example.com');
    expect(payload.redirect_url).toContain('wingpointtrust.com');
  });
});

describe('ConnectWingPoint — purchase resume', () => {
  const purchaseQuery = (plan, billing) => `wp=1&action=subscribe&plan=${plan}&billing=${billing}&email=member%40example.com&wp_ref=WP-20261124-0001&trust_name=Family%20Trust&app_id=app_abc&redirect_url=${encodeURIComponent('https://app.wingpointtrust.com/cb?app_id=app_abc')}`;
  const expectPurchase = (plan, billing) => {
    const target = mockNavigate.mock.calls.at(-1)[0];
    expect(target).toMatch(/^\/pricing\?/);
    expect(Object.fromEntries(new URLSearchParams(target.split('?')[1]))).toMatchObject({ wp: '1', action: 'subscribe', plan, billing, wp_ref: 'WP-20261124-0001', app_id: 'app_abc', trust_name: 'Family Trust' });
    expect(sessionStorage.getItem('wp_purchase_resume')).toContain(`plan=${plan}`);
    expect(sessionStorage.getItem('wp_purchase_resume')).toContain(`billing=${billing}`);
  };
  test.each([['wingpoint_trustee', 'monthly'], ['wingpoint_trustee', 'annual'], ['wingpoint', 'monthly'], ['wingpoint', 'annual']])('new account returns to selected %s/%s purchase', async (plan, billing) => {
    mockSearchParams = purchaseQuery(plan, billing);
    render(<ConnectWingPoint />);
    await resolveTo('new');
    fireEvent.change(screen.getByTestId('connect-wp-signup-password'), { target: { value: 'password123' } });
    fireEvent.change(screen.getByTestId('connect-wp-signup-name'), { target: { value: 'Member Example' } });
    fireEvent.submit(screen.getByTestId('connect-wp-signup-submit').closest('form'));
    const req = xhrState.sent.find((x) => x.url.includes('/api/wingpoint-connect/signup'));
    await act(async () => { req.respond(200, { token: 'token-new', user: { email: 'member@example.com' } }); });
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expectPurchase(plan, billing);
  });
  test('new member with no preselected plan defaults to one trust, with unlimited still available', async () => {
    mockSearchParams = WP_QUERY;
    render(<ConnectWingPoint />);
    await resolveTo('new');
    fireEvent.change(screen.getByTestId('connect-wp-signup-password'), { target: { value: 'password123' } });
    fireEvent.change(screen.getByTestId('connect-wp-signup-name'), { target: { value: 'Member Example' } });
    fireEvent.submit(screen.getByTestId('connect-wp-signup-submit').closest('form'));
    const req = xhrState.sent.find((x) => x.url.includes('/api/wingpoint-connect/signup'));
    await act(async () => { req.respond(200, { token: 'token-new', user: { email: 'member@example.com' } }); });
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    const target = mockNavigate.mock.calls.at(-1)[0];
    expect(target).toMatch(/^\/pricing\?/);
    expect(Object.fromEntries(new URLSearchParams(target.split('?')[1]))).toMatchObject({
      wp: '1', action: 'subscribe', plan: 'wingpoint_trustee', billing: 'monthly',
      wp_ref: 'WP-20260904-2517', trust_name: 'Lookout Point 5B Ministries',
    });
    expect(sessionStorage.getItem('wp_purchase_resume')).toContain('plan=wingpoint_trustee');
    expect(sessionStorage.getItem('wp_purchase_resume')).toContain('billing=monthly');
  });

  test.each([['wingpoint_trustee', 'monthly'], ['wingpoint_trustee', 'annual'], ['wingpoint', 'monthly'], ['wingpoint', 'annual']])('returning account returns to selected %s/%s purchase', async (plan, billing) => {
    mockSearchParams = purchaseQuery(plan, billing);
    render(<ConnectWingPoint />);
    await resolveTo('activated');
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password123' } });
    fireEvent.submit(screen.getByLabelText('Password').closest('form'));
    const req = xhrState.sent.find((x) => x.url.includes('/api/auth/login'));
    await act(async () => { req.respond(200, { token: 'token-login', user: { email: 'member@example.com' } }); });
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expectPurchase(plan, billing);
  });
  test('wrong password leaves selection intact and does not confirm early', async () => {
    mockSearchParams = purchaseQuery('wingpoint_trustee', 'annual');
    render(<ConnectWingPoint />);
    await resolveTo('activated');
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong-password' } });
    fireEvent.submit(screen.getByLabelText('Password').closest('form'));
    const req = xhrState.sent.find((x) => x.url.includes('/api/auth/login'));
    await act(async () => { req.respond(401, { detail: 'Invalid credentials' }); });
    await screen.findByText(/Incorrect email or password/);
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('wp_purchase_resume')).toContain('plan=wingpoint_trustee');
    expect(sessionStorage.getItem('wp_purchase_resume')).toContain('billing=annual');
  });
  test.each(['http', 'javascript'])('rejects a %s connection return link before account lookup', async (protocol) => {
    mockSearchParams = WP_QUERY.replace(encodeURIComponent('https://'), encodeURIComponent(`${protocol}://`));
    render(<ConnectWingPoint />);
    expect(await screen.findByTestId('connect-wp-login')).toBeInTheDocument();
    expect(xhrState.sent).toHaveLength(0);
  });

  test('post-checkout return rejects a forged offsite callback before confirmation', async () => {
    mockSearchParams = `${purchaseQuery('wingpoint', 'annual')}&from_checkout=1`.replace(encodeURIComponent('https://app.wingpointtrust.com/cb?app_id=app_abc'), encodeURIComponent('https://attacker.invalid/steal'));
    useAuth.mockReturnValue({ ...authUser, user: { email: 'member@example.com' } });
    localStorage.setItem('auth_token', 'token-forged-return');
    render(<ConnectWingPoint />);
    fireEvent.click(await screen.findByTestId('confirm-connection-btn'));
    expect(await screen.findByText(/connection link is invalid/i)).toBeInTheDocument();
    expect(xhrState.sent).toHaveLength(0);
  });

  test('existing authenticated post-checkout return reaches connection confirmation', async () => {
    mockSearchParams = `${purchaseQuery('wingpoint', 'annual')}&from_checkout=1`;
    localStorage.setItem('auth_token', 'token-paid');
    useAuth.mockReturnValue({ ...authUser, user: { email: 'member@example.com' } });
    sessionStorage.clear();
    render(<ConnectWingPoint />);
    expect(await screen.findByTestId('connect-wp-confirm')).toBeInTheDocument();
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(xhrState.sent).toHaveLength(0);
    expect(screen.getByText('Confirm account connection')).toBeInTheDocument();
  });

  test('duplicate trust connection shows the backend error and does not redirect', async () => {
    localStorage.setItem('auth_token', 'token-existing');
    useAuth.mockReturnValue({ ...authUser, user: { email: 'member@example.com' } });
    render(<ConnectWingPoint />);
    fireEvent.click(await screen.findByTestId('confirm-connection-btn'));

    const confirmReq = xhrState.sent.find((x) => x.url.includes('/api/auth/connect/wingpoint/confirm'));
    await act(async () => {
      confirmReq.respond(409, { detail: 'This trust is already connected to your TrustOffice account.' });
    });

    expect(await screen.findByText('This trust is already connected to your TrustOffice account.')).toBeInTheDocument();
    expect(screen.getByTestId('connect-wp-confirm')).toBeInTheDocument();
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(window.location.href).not.toContain('wingpointtrust.com/trustoffice/callback');
  });

  test('unknown Google identity shows account guidance while resolving the WP email', async () => {
    mockSearchParams = `${purchaseQuery('wingpoint', 'annual')}&error=google_account_not_found`;
    render(<ConnectWingPoint />);
    await resolveTo('new');
    expect(await screen.findByTestId('connect-wp-signup')).toBeInTheDocument();
    expect(screen.getByTestId('connect-wp-google-account-note')).toHaveTextContent(/create your account or recover an existing one/i);
    expect(screen.getByTestId('connect-wp-signup-email')).toHaveValue('member@example.com');
    expect(screen.getByTestId('connect-wp-signup')).toHaveTextContent('unlimited-trust');
  });

  test('existing authenticated purchase entry goes to pricing, not confirm', async () => {
    mockSearchParams = purchaseQuery('wingpoint', 'annual');
    localStorage.setItem('auth_token', 'token-existing');
    useAuth.mockReturnValue({ ...authUser, user: { email: 'member@example.com' } });
    render(<ConnectWingPoint />);
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expectPurchase('wingpoint', 'annual');
    expect(xhrState.sent).toHaveLength(0);
  });

  // 2026-12-30 (John Matthews): a paying member with a LIVE subscription who
  // arrived carrying WingPoint purchase intent was routed to /pricing — i.e.
  // shown a payment page for a plan he already owned — instead of having his
  // trust attached. Intent may only force a checkout when nothing is active.
  test.each([
    [{ is_active: true, plan_type: 'estate' }],
    [{ is_active: false, status: 'active', plan_type: 'estate' }],
  ])('authenticated purchase entry with an active subscription confirms instead of charging (%o)', async (subscription) => {
    mockSearchParams = purchaseQuery('wingpoint', 'annual');
    localStorage.setItem('auth_token', 'token-paid');
    useAuth.mockReturnValue({
      ...authUser,
      user: { email: 'member@example.com', subscription },
    });
    render(<ConnectWingPoint />);
    expect(await screen.findByTestId('connect-wp-confirm')).toBeInTheDocument();
    // No pricing detour, and no resolve round-trip needed to attach.
    expect(mockNavigate).not.toHaveBeenCalled();
    expect(screen.queryByTestId('connect-wp-signup')).not.toBeInTheDocument();
  });

  test('authenticated purchase entry with a lapsed subscription still goes to pricing', async () => {
    mockSearchParams = purchaseQuery('wingpoint', 'annual');
    localStorage.setItem('auth_token', 'token-lapsed');
    useAuth.mockReturnValue({
      ...authUser,
      user: { email: 'member@example.com', subscription: { is_active: false, status: 'canceled' } },
    });
    render(<ConnectWingPoint />);
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expectPurchase('wingpoint', 'annual');
  });
  test('account claim returns to purchase instead of confirming early', async () => {
    mockSearchParams = purchaseQuery('wingpoint_trustee', 'annual');
    render(<ConnectWingPoint />);
    await resolveTo('needs_activation');
    fireEvent.click(screen.getByTestId('connect-wp-request-code'));
    const codeReq = xhrState.sent.find((x) => x.url.includes('/claim/request-code'));
    await act(async () => { codeReq.respond(200, { sent: true }); });
    await screen.findByTestId('connect-wp-claim-code');
    fireEvent.change(screen.getByTestId('connect-wp-claim-code'), { target: { value: '123456' } });
    fireEvent.change(screen.getByTestId('connect-wp-claim-password'), { target: { value: 'password123' } });
    fireEvent.submit(screen.getByTestId('connect-wp-claim-submit').closest('form'));
    const verifyReq = xhrState.sent.find((x) => x.url.includes('/claim/verify'));
    await act(async () => { verifyReq.respond(200, { token: 'token-claim', user: { email: 'member@example.com' } }); });
    await waitFor(() => expect(mockNavigate).toHaveBeenCalled());
    expectPurchase('wingpoint_trustee', 'annual');
  });
});
