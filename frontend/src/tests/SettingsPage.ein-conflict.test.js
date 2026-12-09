import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import SettingsPage from '@/pages/SettingsPage';
import { ThemeProvider } from '@/context/ThemeContext';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';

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

// Mock useLegalFacts so the conflict banner is testable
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

const TRUST = {
  trust_id: 't1',
  name: 'Test Trust',
  role: 'Trustee',
  review_cadence: 'quarterly',
  description: '',
  benevolence_enabled: false,
  tax_status: 'private',
  benevolence_mission: '',
  determination_letter_date: '',
  ein: '12-3456789',
  state_code: 'UT',
  start_date: '2025-01-01',
  tax_year_end_month: 12,
  tax_year_end_day: 31,
  is_fiscal_year: false,
  trustees: ['Demo User'],
  successor_trustee_name: '',
  successor_trustee_email: '',
  successor_trustee_phone: '',
  successor_trustee_relationship: '',
  successor_trustee_notes: '',
  secondary_successor_trustee_name: '',
  secondary_successor_trustee_email: '',
  secondary_successor_trustee_phone: '',
  secondary_successor_trustee_relationship: '',
  trust_protector_name: '',
  trust_protector_email: '',
  trust_protector_phone: '',
  trust_protector_relationship: '',
  trust_protector_powers: [],
  trust_protector_status: '',
  grantor_name: '',
  attorney_name: '', attorney_phone: '', attorney_email: '',
  cpa_name: '', cpa_phone: '', cpa_email: '',
  financial_advisor_name: '', financial_advisor_phone: '', financial_advisor_email: '',
  successor_instructions: '',
  document_location: '',
  minutes_slug: '',
  minutes_email_enabled: false,
};

import { useLegalFacts } from '@/hooks/useLegalFacts';

function renderWithEINFact(einFact) {
  useAuth.mockReturnValue({
    user: { id: 'u1', name: 'Demo User' },
    selectedTrust: TRUST,
    trusts: [TRUST],
    setSelectedTrust: jest.fn(),
    loadTrusts: jest.fn().mockResolvedValue([TRUST]),
    isReadOnly: false,
  });
  useLegalFacts.mockReturnValue({ data: einFact ? { facts: [einFact] } : { facts: [] }, loading: false, error: null });
  fetchWithAuth.mockResolvedValue({ ok: true, json: async () => ({ ...TRUST }) });
  return render(<ThemeProvider><SettingsPage /></ThemeProvider>);
}

describe('SettingsPage EIN conflict banner', () => {
  it('renders when a suggested EIN differs from current trust EIN', () => {
    renderWithEINFact({ field_key: 'ein', status: 'suggested', suggested_value: '48-1234567' });
    expect(screen.getByText(/Document shows different EIN/i)).toBeInTheDocument();
    const banner = screen.getByTestId('ein-conflict-banner');
    expect(banner).toBeInTheDocument();
    expect(banner.textContent).toMatch(/Confirm/i);
    expect(banner.textContent).toMatch(/Dismiss/i);
  });

  it('does NOT render when no legal fact exists', () => {
    renderWithEINFact(null);
    expect(screen.queryByText(/Document shows different EIN/i)).not.toBeInTheDocument();
  });

  it('does NOT render when suggested EIN matches current EIN', () => {
    renderWithEINFact({ field_key: 'ein', status: 'suggested', suggested_value: '12-3456789' });
    expect(screen.queryByText(/Document shows different EIN/i)).not.toBeInTheDocument();
  });

  it('does NOT render when legal fact is confirmed', () => {
    renderWithEINFact({ field_key: 'ein', status: 'confirmed', suggested_value: '48-1234567' });
    expect(screen.queryByText(/Document shows different EIN/i)).not.toBeInTheDocument();
  });
});
