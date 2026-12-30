// P2a stale-RESPONSE guard — MessagingPage.loadComms and
// TrustEmailCard.loadStatus.
//
// Before P2a, neither loader had a guard: a slow response for trust A arriving
// after the user switched to trust B painted A's communications log entries
// — or A's trust email-archive address — under trust B's name, with no error.
// An archive address is what a user BCCs real client email to; showing A's
// address under B would file B's correspondence into A's records.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's data is what remains rendered.
//
// The /messaging/conversations fetches are user-scoped (no trust param) and
// are intentionally NOT under the trust guard; they are mocked to resolve
// immediately so they never interfere.
import { render, screen, act, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';

let mockAuthState;
jest.mock('@/context/AuthContext', () => ({ useAuth: () => mockAuthState }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock('@/utils/errors', () => ({ showError: jest.fn() }));
jest.mock('@/components/Sidebar', () => ({ Sidebar: () => null }));
jest.mock('@/components/MobileBottomNav', () => ({ MobileBottomNav: () => null }));
jest.mock('@/components/PageHeader', () => ({ __esModule: true, default: ({ title }) => <h1>{title}</h1> }));
jest.mock('@/components/PageHelpButton', () => () => null);
jest.mock('@/components/Spinner', () => () => <span>spinner</span>);
jest.mock('@/components/ui/scroll-area', () => ({ ScrollArea: ({ children }) => <div>{children}</div> }));
jest.mock('@/components/ui/avatar', () => {
  const React = require('react');
  const pt = (tag) => ({ children, ...rest }) => React.createElement(tag, rest, children);
  return { Avatar: pt('div'), AvatarImage: pt('img'), AvatarFallback: pt('div') };
});
jest.mock('@/components/ui/badge', () => ({ Badge: ({ children }) => <span>{children}</span> }));
jest.mock('@/components/ui/button', () => {
  const React = require('react');
  return { Button: ({ children, ...rest }) => <button {...rest}>{children}</button> };
});
jest.mock('@/components/ui/input', () => ({ Input: (props) => <input {...props} /> }));
jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

import MessagingPage from '../MessagingPage';
import { fetchWithAuth } from '@/utils/api';

const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust" };

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
function ok(body) { return { ok: true, status: 200, json: async () => body }; }

const authFor = (trust) => ({
  user: { user_id: 'u1', name: 'Demo User' },
  selectedTrust: trust,
  subscription: { plan_type: 'estate' },
});

// Route trust-scoped URLs to deferreds; everything else (the user-scoped
// /messaging/conversations* calls) resolves immediately with empty data.
function routeComms(aReq, bReq) {
  fetchWithAuth.mockImplementation((url) => {
    const u = String(url);
    if (u.includes('/api/trusts/trust_family/')) return aReq.promise;
    if (u.includes('/api/trusts/trust_children/')) return bReq.promise;
    if (u.startsWith('/messaging/conversations')) return Promise.resolve(ok({ conversations: [] }));
    return Promise.resolve(ok({}));
  });
}

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('MessagingPage — late response for trust A must not overwrite trust B', () => {
  test('communications log: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    routeComms(aReq, bReq);

    mockAuthState = authFor(TRUST_A);
    const { rerender } = render(<MessagingPage />);
    // Open the trust-scoped Communications Log view (triggers loadComms).
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Communications Log' })); });
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith(expect.stringContaining('/api/trusts/trust_family/communications'));

    // Switch to B.
    mockAuthState = authFor(TRUST_B);
    rerender(<MessagingPage />);
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith(expect.stringContaining('/api/trusts/trust_children/communications'));

    // B resolves first — its entry is rendered.
    const commB = { comm_id: 'c-b', subject: 'Children Trust distribution letter', source: 'manual', created_at: '2025-01-01T10:00:00Z' };
    await act(async () => { bReq.resolve(ok({ items: [commB] })); });
    await act(async () => {});
    expect(screen.getByText('Children Trust distribution letter')).toBeInTheDocument();

    // A resolves LATE.
    const commA = { comm_id: 'c-a', subject: 'Family Trust distribution letter', source: 'manual', created_at: '2025-01-01T10:00:00Z' };
    await act(async () => { aReq.resolve(ok({ items: [commA] })); });
    await act(async () => {});

    // B's entries are what remain; A's are not shown.
    expect(screen.getByText('Children Trust distribution letter')).toBeInTheDocument();
    expect(screen.queryByText('Family Trust distribution letter')).not.toBeInTheDocument();
  });

  test('trust email-archive address: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    // Status + comms share the trust-scoped prefix; the card only needs the
    // status route, so resolve comms instantly for both trusts.
    fetchWithAuth.mockImplementation((url) => {
      const u = String(url);
      if (u.includes('/api/trusts/trust_family/email-archive/status')) return aReq.promise;
      if (u.includes('/api/trusts/trust_children/email-archive/status')) return bReq.promise;
      if (u.includes('/email-archive/status')) return Promise.resolve(ok({}));
      if (u.startsWith('/messaging/conversations')) return Promise.resolve(ok({ conversations: [] }));
      return Promise.resolve(ok({ items: [] }));
    });

    mockAuthState = authFor(TRUST_A);
    const { rerender } = render(<MessagingPage />);
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith(expect.stringContaining('/api/trusts/trust_family/email-archive/status'));

    mockAuthState = authFor(TRUST_B);
    rerender(<MessagingPage />);
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith(expect.stringContaining('/api/trusts/trust_children/email-archive/status'));

    // B resolves first — B's archive address is shown.
    await act(async () => { bReq.resolve(ok({ enabled: true, full_address: 'b-children@trustoffice.app' })); });
    await act(async () => {});
    expect(screen.getByText('b-children@trustoffice.app')).toBeInTheDocument();

    // A resolves LATE — A's address must NOT replace B's.
    await act(async () => { aReq.resolve(ok({ enabled: true, full_address: 'a-family@trustoffice.app' })); });
    await act(async () => {});

    expect(screen.getByText('b-children@trustoffice.app')).toBeInTheDocument();
    expect(screen.queryByText('a-family@trustoffice.app')).not.toBeInTheDocument();
  });
});
