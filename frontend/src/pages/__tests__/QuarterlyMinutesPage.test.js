/**
 * QuarterlyMinutesPage.test.js
 * Unit tests for the quarterly minutes digest page.
 * Follows repo pattern: no JSX in jest.mock factories, mock useAuth, mock react-router-dom.
 */
import React from 'react';

// ---------------------------------------------------------------------------
// Mocks — must come before imports of mocked modules
// ---------------------------------------------------------------------------

const mockFetchWithAuth = jest.fn();
jest.mock('@/utils/api', () => ({
  fetchWithAuth: (...args) => mockFetchWithAuth(...args),
}));

jest.mock('sonner', () => ({
  toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() },
}));

jest.mock('@/utils/errors', () => ({
  showError: jest.fn(),
}));

jest.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ selectedTrust: { trust_id: 't1', name: 'Test Trust' }, isReadOnly: false }),
}));

jest.mock('react-router-dom', () => {
  const React = require('react');
  const nav = jest.fn();
  return ({
    useNavigate: () => nav,
    Link: ({ to, children, ...rest }) => React.createElement('a', { href: to, ...rest }, children),
  });
});

jest.mock('@/components/Sidebar', () => ({
  Sidebar: () => null,
}));

jest.mock('@/components/MobileBottomNav', () => ({
  MobileBottomNav: () => null,
}));

jest.mock('lucide-react', () => {
  const React = require('react');
  const Stub = (props) => React.createElement('span', { 'data-testid': props['data-testid'] || 'icon-stub' });
  return new Proxy({}, { get: () => Stub });
});

import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import QuarterlyMinutesPage from '../QuarterlyMinutesPage';

// The page derives { year, quarter } from `new Date()`, and the fixtures below
// seed 2026 Q4. Pin the clock inside that quarter so the fixture is a real
// assertion about the page's derivation, not an assumption about today's date.
// See test-utils/pin-clock.js.
const { pinClock, restoreClock } = require('../../test-utils/pin-clock');

beforeEach(() => pinClock('2026-12-31T12:00:00-07:00'));
afterEach(() => restoreClock());

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function makeScanResponse(overrides = {}) {
  return {
    trust_id: 't1',
    year: 2026,
    quarter: 4,
    period: { start: '2026-10-01', end: '2026-12-31', closed: true },
    open_overdue_quarters: [],
    groups: [
      {
        group: 'financial_activity',
        label: 'Financial Activity',
        items: [
          { item_id: 'fi-1', type: 'income', label: 'Dividend from XYZ Corp', amount: 1250.00, date: '2026-10-15', provenance: 'Transaction Ledger', source_collection: 'transactions', source_ref: 'tx-1', material: true, included_default: true },
        ],
      },
      {
        group: 'assets_safeguarding',
        label: 'Assets & Safeguarding',
        items: [],
      },
      {
        group: 'people_governance',
        label: 'People & Governance',
        items: [],
      },
      {
        group: 'structural_documentation',
        label: 'Structural & Documentation',
        items: [],
      },
      {
        group: 'compliance_external',
        label: 'Compliance & External',
        items: [],
      },
    ],
    summary: { total_income: 1250, total_expenses: 0, total_distributions: 0, asset_count: 1 },
    quiet_quarter: false,
    deduped: [],
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------
describe('QuarterlyMinutesPage', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockReset();
  });

  it('shows loading then renders digest with one item', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/quarterly-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(QuarterlyMinutesPage));

    expect(screen.getByText(/Scanning trust records/i)).toBeInTheDocument();

    await waitFor(() => expect(screen.getByText('Financial Activity')).toBeInTheDocument());
    // Accordion is collapsed by default; expand it
    fireEvent.click(screen.getByText('Financial Activity'));
    await waitFor(() => expect(screen.getByText('Dividend from XYZ Corp')).toBeInTheDocument());
  });

  it('shows overdue banner and allows switching quarter', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/quarterly-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeScanResponse({ open_overdue_quarters: [{ year: 2026, quarter: 3, task_id: 'task-1' }] }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(QuarterlyMinutesPage));

    await waitFor(() => expect(screen.getByText(/minutes are past due/i)).toBeInTheDocument());
    expect(screen.getByRole('button', { name: /Switch to Q3 2026/i })).toBeInTheDocument();
  });

  it('shows quiet quarter screen when no items', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/quarterly-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeScanResponse({ groups: [], summary: { total_income: 0, total_expenses: 0, total_distributions: 0, asset_count: 0 }, quiet_quarter: true }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(QuarterlyMinutesPage));

    await waitFor(() => expect(screen.getByText(/Nothing happened this quarter/i)).toBeInTheDocument());
    // Closed quarter: attestation required, generate button gated until checked
    expect(screen.getByRole('checkbox')).toBeInTheDocument();
    const quietFinalize = screen.getByRole('button', { name: /Quarterly Record of No Activity/i });
    expect(quietFinalize).toBeDisabled();
  });

  it('quiet quarter with open quarter allows draft without attestation', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/quarterly-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeScanResponse({ groups: [], summary: { total_income: 0, total_expenses: 0, total_distributions: 0, asset_count: 0 }, quiet_quarter: true, period: { start: '2026-01-01', end: '2026-03-31', closed: false } }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(QuarterlyMinutesPage));

    await waitFor(() => expect(screen.getByText(/Nothing happened this quarter/i)).toBeInTheDocument());
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    const draft = screen.getByRole('button', { name: /Save Draft/i });
    expect(draft).not.toBeDisabled();
  });

  it('shows draft watermark when quarter is not closed', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/quarterly-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeScanResponse({ period: { start: '2026-10-01', end: '2026-12-31', closed: false } }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(QuarterlyMinutesPage));

    await waitFor(() => expect(screen.getByText(/DRAFT — PARTIAL QUARTER/i)).toBeInTheDocument());
  });

  it('shows attestation checkbox only when quarter is closed', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/quarterly-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeScanResponse({ period: { start: '2026-10-01', end: '2026-12-31', closed: true } }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(QuarterlyMinutesPage));

    await waitFor(() => expect(screen.getByText(/I have reviewed this quarter's activity/i)).toBeInTheDocument());
  });

  it('shows duplicate warning when existing minutes exist for quarter', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/quarterly-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [{ minutes_id: 'm1', template_type: 'quarterly_review', template_data: { year: 2026, quarter: 'Q4' } }] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(QuarterlyMinutesPage));

    await waitFor(() => expect(screen.getByText(/already exists/i)).toBeInTheDocument());
  });
});
