// P2a stale-RESPONSE guard — SettingsPage EinConflictBanner.handleConfirm.
//
// Before P2a, handleConfirm had no guard. If the user clicked Confirm on
// trust A's "document shows a different EIN" banner and switched to trust B
// before the PUT resolved, the late response called onApplied(A's EIN), which
// paints that EIN into B's trust form and B's selectedTrust object — the
// wrong trust's tax identifier on a legal record, with a success toast.
//
// Scenario: Confirm under A (PUT pending) -> switch to B (B has its own
// banner) -> resolve A's PUT LATE -> assert B's EIN field still shows B's
// value and A's EIN never appears.
//
// Only EinConflictBanner is under test here. SettingsPage's other
// trust-scoped calls are writes (save/create/delete/protector notice), not
// loaders, and are out of scope for stale-RESPONSE guards by design.
import React from 'react';
import { render, screen, fireEvent, act } from '@testing-library/react';
import '@testing-library/jest-dom';
import SettingsPage from '@/pages/SettingsPage';
import { ThemeProvider } from '@/context/ThemeContext';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';
import { useLegalFacts } from '@/hooks/useLegalFacts';

jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock('@/components/MobileBottomNav', () => ({ MobileBottomNav: () => <nav data-testid="mobile-nav" /> }));
jest.mock('@/components/PageHelpButton', () => () => <div data-testid="page-help" />);
jest.mock('@/components/EmailArchiveCard', () => () => <div data-testid="email-archive" />);
jest.mock('@/components/DevicesSessionsCard', () => () => <div data-testid="devices" />);
jest.mock('@/components/TwoFactorCard', () => () => <div data-testid="twofa" />);
jest.mock('@/components/KeyCustodySuggestionCard', () => () => <div data-testid="key-custody" />);
jest.mock('@/components/Sidebar', () => ({ Sidebar: () => <aside data-testid="sidebar" /> }));
jest.mock('@/components/AgentTokensCard', () => () => <div data-testid="agent-tokens" />);
jest.mock('@/components/ui/button', () => { const Btn = ({ children, ...rest }) => <button {...rest}>{children}</button>; return { Button: Btn, __esModule: true }; });
jest.mock('@/components/ui/input', () => { const Inp = (props) => <input {...props} />; return { Input: Inp, __esModule: true }; });
jest.mock('@/components/ui/label', () => { const Lbl = ({ children, ...rest }) => <label {...rest}>{children}</label>; return { Label: Lbl, __esModule: true }; });
jest.mock('@/components/ui/textarea', () => { const Ta = (props) => <textarea {...props} />; return { Textarea: Ta, __esModule: true }; });
jest.mock('@/components/ui/switch', () => { const Sw = (props) => <input type="checkbox" {...props} />; return { Switch: Sw, __esModule: true }; });
jest.mock('@/components/ui/tabs', () => { const Tabs = ({ children }) => <div data-testid="tabs">{children}</div>; const TabsList = ({ children }) => <div>{children}</div>; const TabsTrigger = (props) => <div {...props} />; const TabsContent = ({ value, children }) => <div data-testid={`tab-${value}`}>{children}</div>; return { Tabs, TabsList, TabsTrigger, TabsContent, __esModule: true }; });
jest.mock('@/components/ui/select', () => { const Select = ({ children }) => <div>{children}</div>; const SelectContent = ({ children }) => <div>{children}</div>; const SelectItem = (props) => <div {...props} />; const SelectTrigger = ({ children, ...rest }) => <div {...rest}>{children}</div>; const SelectValue = () => null; return { Select, SelectContent, SelectItem, SelectTrigger, SelectValue, __esModule: true }; });
jest.mock('@/components/ui/dialog', () => { const Dialog = ({ children }) => <div>{children}</div>; const DialogContent = ({ children }) => <div>{children}</div>; const DialogHeader = ({ children }) => <div>{children}</div>; const DialogTitle = ({ children }) => <div>{children}</div>; const DialogTrigger = ({ children }) => <div>{children}</div>; const DialogFooter = ({ children }) => <div>{children}</div>; const DialogDescription = ({ children }) => <div>{children}</div>; return { Dialog, DialogContent, DialogHeader, DialogTitle, DialogTrigger, DialogFooter, DialogDescription, __esModule: true }; });
jest.mock('@/utils/errors', () => ({ showError: jest.fn() }));
jest.mock('@/utils/formatters', () => ({ formatEIN: (v) => v }));
jest.mock('@/hooks/useLegalFacts', () => ({ useLegalFacts: jest.fn() }));

const mockLocation = { pathname: '/settings', hash: '', search: '' };
jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  Navigate: ({ to }) => <span data-testid="navigate">{to}</span>,
  useNavigate: () => jest.fn(),
  useParams: () => ({}),
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
  useLocation: () => mockLocation,
  Routes: ({ children }) => <>{children}</>,
  Route: () => null,
  default: {},
}));

if (typeof window !== 'undefined' && !window.matchMedia) {
  window.matchMedia = (query) => ({ matches: false, media: query, onchange: null, addListener: jest.fn(), removeListener: jest.fn(), addEventListener: jest.fn(), removeEventListener: jest.fn(), dispatchEvent: jest.fn() });
}

const baseTrust = (id, name, ein) => ({
  trust_id: id, name, ein,
  role: 'Trustee', review_cadence: 'quarterly', description: '',
  benevolence_enabled: false, tax_status: 'private', benevolence_mission: '',
  determination_letter_date: '', state_code: 'UT', start_date: '2025-01-01',
  tax_year_end_month: 12, tax_year_end_day: 31, is_fiscal_year: false,
  trustees: ['Demo User'],
  successor_trustee_name: '', successor_trustee_email: '', successor_trustee_phone: '', successor_trustee_relationship: '', successor_trustee_notes: '',
  secondary_successor_trustee_name: '', secondary_successor_trustee_email: '', secondary_successor_trustee_phone: '', secondary_successor_trustee_relationship: '',
  trust_protector_name: '', trust_protector_email: '', trust_protector_phone: '', trust_protector_relationship: '', trust_protector_powers: [], trust_protector_status: '',
  grantor_name: '', attorney_name: '', attorney_phone: '', attorney_email: '', cpa_name: '', cpa_phone: '', cpa_email: '',
  financial_advisor_name: '', financial_advisor_phone: '', financial_advisor_email: '',
  successor_instructions: '', document_location: '', minutes_slug: '', minutes_email_enabled: false,
});

const TRUST_A = baseTrust('trust_family', 'Williams Family Trust', '11-1111111');
const TRUST_B = baseTrust('trust_children', "Williams Children's Trust", '22-2222222');
const A_SUGGESTED_EIN = '48-1234567';
const B_SUGGESTED_EIN = '99-9999999';

function deferred() {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return { promise, resolve };
}
const einFactFor = (suggested) => ({ field_key: 'ein', status: 'suggested', suggested_value: suggested });
const confirmFact = jest.fn().mockResolvedValue(undefined);

function renderAt(trust) {
  useAuth.mockReturnValue({
    user: { id: 'u1', name: 'Demo User' },
    selectedTrust: trust,
    trusts: [TRUST_A, TRUST_B],
    setSelectedTrust: jest.fn(),
    loadTrusts: jest.fn().mockResolvedValue([TRUST_A, TRUST_B]),
    isReadOnly: false,
  });
  useLegalFacts.mockReturnValue({
    data: { facts: [einFactFor(trust === TRUST_A ? A_SUGGESTED_EIN : B_SUGGESTED_EIN)] },
    loading: false, error: null, confirmFact, rejectFact: jest.fn(),
  });
}

beforeEach(() => { jest.clearAllMocks(); fetchWithAuth.mockReset(); });

describe('SettingsPage EIN conflict banner — late apply for trust A must not paint under trust B', () => {
  test('Confirm under A, switch to B, A resolves late: B EIN field unchanged', async () => {
    const aPut = deferred();
    fetchWithAuth.mockImplementation((url) => {
      if (String(url) === '/trusts/trust_family') return aPut.promise;
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
    });

    renderAt(TRUST_A);
    const { rerender } = render(<ThemeProvider><SettingsPage /></ThemeProvider>);
    const banner = screen.getByTestId('ein-conflict-banner');
    expect(banner).toHaveTextContent(A_SUGGESTED_EIN);

    // Click Confirm under A — the PUT for A is now pending.
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirm' })); });
    expect(fetchWithAuth).toHaveBeenCalledWith('/trusts/trust_family', expect.objectContaining({ method: 'PUT' }));

    // Switch to B. B has its own differing suggestion, so its banner renders.
    renderAt(TRUST_B);
    rerender(<ThemeProvider><SettingsPage /></ThemeProvider>);
    await act(async () => {});
    expect(screen.getByTestId('ein-conflict-banner')).toHaveTextContent(B_SUGGESTED_EIN);
    // The EIN input reflects B's stored EIN, not anything from A.
    expect(screen.getByDisplayValue('22-2222222')).toBeInTheDocument();

    // A's PUT resolves LATE — the stale branch must NOT call onApplied.
    await act(async () => { aPut.resolve({ ok: true, status: 200, json: async () => ({ ...TRUST_A, ein: A_SUGGESTED_EIN }) }); });
    await act(async () => {});

    // B's EIN field still shows B's value; A's EIN never appears anywhere.
    expect(screen.getByDisplayValue('22-2222222')).toBeInTheDocument();
    expect(screen.queryByDisplayValue(A_SUGGESTED_EIN)).not.toBeInTheDocument();
    const { toast } = require('sonner');
    expect(toast.success).not.toHaveBeenCalledWith('EIN updated from document');
  });
});
