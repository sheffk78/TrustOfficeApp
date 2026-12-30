// P2a stale-RESPONSE guard — TrustAdminKitsPage.loadKits.
//
// Before P2a, loadKits had no guard: a slow kits-list response for trust A
// arriving after the user switched to trust B replaced the list with A's
// documents while the shell named B — no error shown. Clicking one would
// then open A's legal document under B's trust.
//
// Scenario: start request for A -> switch to B -> B resolves -> A resolves
// LATE -> assert B's kits are what remain rendered.
import { render, screen, act } from '@testing-library/react';
import '@testing-library/jest-dom';

let mockAuthState;
jest.mock('@/context/AuthContext', () => ({ useAuth: () => mockAuthState }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
// TrustAdminKitsPage imports showError as '../utils/errors' from src/pages/,
// which resolves to src/utils/errors — so from src/pages/__tests__/ it is
// ../../utils/errors.
jest.mock('../../utils/errors', () => ({ showError: jest.fn() }));
jest.mock('@/components/PageHelpButton', () => () => null);
jest.mock('@/components/Spinner', () => () => null);
jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  useNavigate: () => jest.fn(),
  useLocation: () => ({ pathname: '/trust-admin-kits', search: '' }),
}));
jest.mock('@/components/ui/card', () => {
  const React = require('react');
  const passthrough = (tag) => ({ children, ...rest }) => React.createElement(tag, rest, children);
  return { Card: passthrough('div'), CardContent: passthrough('div'), CardHeader: passthrough('div'), CardTitle: passthrough('div') };
});
jest.mock('@/components/ui/badge', () => ({ Badge: ({ children }) => <span>{children}</span> }));
jest.mock('@/components/ui/button', () => {
  const React = require('react');
  return { Button: ({ children, ...rest }) => <button {...rest}>{children}</button> };
});
jest.mock('@/components/ui/alert-dialog', () => {
  const React = require('react');
  const passthrough = (tag) => ({ children, ...rest }) => React.createElement(tag, rest, children);
  return {
    AlertDialog: passthrough('div'), AlertDialogAction: passthrough('button'), AlertDialogCancel: passthrough('button'),
    AlertDialogContent: passthrough('div'), AlertDialogDescription: passthrough('div'),
    AlertDialogFooter: passthrough('div'), AlertDialogHeader: passthrough('div'), AlertDialogTitle: passthrough('div'),
  };
});
jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

import TrustAdminKitsPage from '../TrustAdminKitsPage';
import { fetchWithAuth } from '@/utils/api';

const TRUST_A = { trust_id: 'trust_family', name: 'Williams Family Trust' };
const TRUST_B = { trust_id: 'trust_children', name: "Williams Children's Trust" };

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
function ok(body) { return { ok: true, status: 200, json: async () => body }; }
const kit = (id, title) => ({ kit_id: id, kit_title: title, kit_type: 'vehicle_title', status: 'generated', created_at: '2025-01-01' });

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('TrustAdminKitsPage — late response for trust A must not overwrite trust B', () => {
  test('kits list: A resolves late, B remains', async () => {
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      const u = String(url);
      if (u === '/trust-admin-kits/types') return Promise.resolve(ok({ kit_types: [{ kit_type: 'vehicle_title', icon: 'Car' }] }));
      if (u.includes('trust_id=trust_family')) return aReq.promise;
      if (u.includes('trust_id=trust_children')) return bReq.promise;
      return Promise.resolve(ok({ kits: [] }));
    });

    mockAuthState = { user: { user_id: 'u1' }, trusts: [TRUST_A, TRUST_B], selectedTrust: TRUST_A, isReadOnly: false };
    const { rerender } = render(<TrustAdminKitsPage />);
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/trust-admin-kits?trust_id=trust_family');

    // Switch to B.
    mockAuthState = { user: { user_id: 'u1' }, trusts: [TRUST_A, TRUST_B], selectedTrust: TRUST_B, isReadOnly: false };
    rerender(<TrustAdminKitsPage />);
    await act(async () => {});
    expect(fetchWithAuth).toHaveBeenCalledWith('/trust-admin-kits?trust_id=trust_children');

    // B resolves first — its kit is rendered.
    await act(async () => { bReq.resolve(ok({ kits: [kit('k-b', 'Children Trust Vehicle Title')] })); });
    await act(async () => {});
    expect(screen.getByText('Children Trust Vehicle Title')).toBeInTheDocument();

    // A resolves LATE.
    await act(async () => { aReq.resolve(ok({ kits: [kit('k-a', 'Family Trust Vehicle Title')] })); });
    await act(async () => {});

    // B's kits are what remain; A's are not shown.
    expect(screen.getByText('Children Trust Vehicle Title')).toBeInTheDocument();
    expect(screen.queryByText('Family Trust Vehicle Title')).not.toBeInTheDocument();
  });

  test('a late kits-list ERROR for A does not log or toggle loading under B', async () => {
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => {});
    const aReq = deferred();
    const bReq = deferred();
    fetchWithAuth.mockImplementation((url) => {
      const u = String(url);
      if (u === '/trust-admin-kits/types') return Promise.resolve(ok({ kit_types: [] }));
      if (u.includes('trust_id=trust_family')) return aReq.promise;
      if (u.includes('trust_id=trust_children')) return bReq.promise;
      return Promise.resolve(ok({ kits: [] }));
    });

    mockAuthState = { user: { user_id: 'u1' }, trusts: [TRUST_A, TRUST_B], selectedTrust: TRUST_A, isReadOnly: false };
    const { rerender } = render(<TrustAdminKitsPage />);
    await act(async () => {});

    mockAuthState = { user: { user_id: 'u1' }, trusts: [TRUST_A, TRUST_B], selectedTrust: TRUST_B, isReadOnly: false };
    rerender(<TrustAdminKitsPage />);
    await act(async () => {});

    // A rejects LATE while B is still in flight.
    await act(async () => { aReq.reject(new Error('A failed late')); });
    await act(async () => {});
    expect(consoleError).not.toHaveBeenCalledWith('Failed to load kits', expect.anything());

    await act(async () => { bReq.resolve(ok({ kits: [kit('k-b', 'Children Trust Vehicle Title')] })); });
    await act(async () => {});
    expect(screen.getByText('Children Trust Vehicle Title')).toBeInTheDocument();
    consoleError.mockRestore();
  });
});
