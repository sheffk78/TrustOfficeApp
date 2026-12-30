/**
 * Sidebar trust switcher → shared active-trust writer (BEHAVIOR).
 *
 * History: this file previously asserted on Sidebar's SOURCE TEXT (that the
 * literal `setActiveTrust(trust.trust_id)` appeared within 120 chars of
 * `onSelect={(trust) =>`). That pinned an implementation detail and broke on
 * any correct re-wiring. It now mounts the real Sidebar, picks a trust in the
 * switcher, and asserts the resulting calls — the contract, not the spelling.
 *
 * Contract (P2a): selecting a trust in the sidebar writes the shared active
 * trust through AuthContext's canonical switch (both halves + both keys),
 * and never leaves selectedTrust and activeTrustId pointing at different trusts.
 */
import React from 'react';
import { render, screen, fireEvent, within } from '@testing-library/react';
import { Sidebar } from '@/components/Sidebar';

const mockNavigate = jest.fn();
const mockUseLocation = jest.fn();

jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
  useLocation: () => mockUseLocation(),
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
}));

// Radix's dropdown opens on pointer events and renders items in a Portal —
// neither is reliable in jsdom. Radix is NOT what's under test here; the
// Sidebar's onSelect wiring is. Render the primitives as plain elements that
// expose items in-place so the wiring can be exercised.
jest.mock('@/components/ui/dropdown-menu', () => {
  const R = require('react');
  const passthrough = (tag) => R.forwardRef(({ children, ...props }, ref) =>
    R.createElement(tag, { ...props, ref }, children));
  return {
    DropdownMenu: passthrough('div'),
    DropdownMenuTrigger: passthrough('button'),
    DropdownMenuContent: passthrough('div'),
    DropdownMenuItem: passthrough('div'),
    DropdownMenuSeparator: passthrough('hr'),
  };
});

const TRUST_A = { trust_id: 't_1', name: 'Alpha Trust', trust_type: 'revocable_living' };
const TRUST_B = { trust_id: 't_2', name: 'Beta Trust', trust_type: 'family' };

let mockAuth;
jest.mock('@/context/AuthContext', () => ({
  useAuth: () => mockAuth,
}));
jest.mock('@/context/TrustAssistantMaintenanceContext', () => ({
  useTrustAssistantMaintenance: () => ({ maintenance: false, message: '' }),
}));
jest.mock('@/context/ThemeContext', () => ({
  useTheme: () => ({ theme: 'light', toggleTheme: jest.fn() }),
}));
jest.mock('@/components/ThemeToggle', () => ({
  ThemeToggle: (props) => <button data-testid="theme-toggle" {...props}>Toggle</button>,
}));
jest.mock('lucide-react', () => new Proxy({}, {
  get: (_target, name) => (props) => (
    <span data-testid={`icon-${String(name)}`} {...props} />
  ),
}));

describe('Sidebar trust switcher writes the shared active trust', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockUseLocation.mockReturnValue({ pathname: '/dashboard', search: '' });
    mockAuth = {
      user: { id: 'u_1', name: 'Test User', email: 'test@example.com', picture: null },
      trusts: [TRUST_A, TRUST_B],
      activeTrust: TRUST_A,
      activeTrustId: 't_1',
      switchActiveTrust: jest.fn(),
      setActiveTrust: jest.fn(),
      setSelectedTrust: jest.fn(),
      logout: jest.fn(),
    };
  });

  it('feeds the switcher the current active trust (name rendered)', () => {
    render(<Sidebar />);
    const trigger = screen.getByTestId('trust-selector');
    expect(within(trigger).getByText('Alpha Trust')).toBeInTheDocument();
  });

  it('lists every trust the user holds', () => {
    render(<Sidebar />);
    expect(screen.getByTestId('trust-option-t_1')).toBeInTheDocument();
    expect(screen.getByTestId('trust-option-t_2')).toBeInTheDocument();
  });

  it('selecting a trust routes through the canonical switchActiveTrust with that trust', () => {
    render(<Sidebar />);
    fireEvent.click(screen.getByTestId('trust-option-t_2'));
    expect(mockAuth.switchActiveTrust).toHaveBeenCalledTimes(1);
    expect(mockAuth.switchActiveTrust).toHaveBeenCalledWith(
      expect.objectContaining({ trust_id: 't_2', name: 'Beta Trust' }),
    );
    // Canonical path taken → no parallel legacy writes that could drift.
    expect(mockAuth.setActiveTrust).not.toHaveBeenCalled();
    expect(mockAuth.setSelectedTrust).not.toHaveBeenCalled();
  });

  it('without the canonical switch (legacy context) still writes BOTH halves with the same trust', () => {
    // Back-compat path: an AuthContext that predates switchActiveTrust must
    // still end up with selectedTrust and activeTrustId agreeing on one trust.
    mockAuth.switchActiveTrust = undefined;
    render(<Sidebar />);
    fireEvent.click(screen.getByTestId('trust-option-t_2'));
    expect(mockAuth.setActiveTrust).toHaveBeenCalledTimes(1);
    expect(mockAuth.setActiveTrust).toHaveBeenCalledWith('t_2');
    expect(mockAuth.setSelectedTrust).toHaveBeenCalledTimes(1);
    expect(mockAuth.setSelectedTrust).toHaveBeenCalledWith(
      expect.objectContaining({ trust_id: 't_2' }),
    );
  });

  it('never lists a client trust entered via the Org Console (grant metadata)', () => {
    mockAuth.trusts = [TRUST_A, { ...TRUST_B, org_grant_level: 'full' }];
    render(<Sidebar />);
    expect(screen.getByTestId('trust-option-t_1')).toBeInTheDocument();
    expect(screen.queryByTestId('trust-option-t_2')).toBeNull();
  });
});
