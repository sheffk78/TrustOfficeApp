/**
 * AnnualMinutesPage.test.js
 * Unit tests for the annual minutes wizard page.
 * Mirrors QuarterlyMinutesPage.test.js patterns.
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
import AnnualMinutesPage from '../AnnualMinutesPage';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------
function makeAnnualScanResponse(overrides = {}) {
  return {
    trust_id: 't1',
    year: 2026,
    fiscal_period: { start: '2026-01-01', end: '2026-12-31', closed: true },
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
    quarter_totals: [
      { quarter: 1, total_income: 300, total_expenses: 100, total_distributions: 0 },
      { quarter: 2, total_income: 400, total_expenses: 150, total_distributions: 200 },
      { quarter: 3, total_income: 300, total_expenses: 100, total_distributions: 0 },
      { quarter: 4, total_income: 250, total_expenses: 50, total_distributions: 0 },
    ],
    asset_walk_list: [
      { item_id: 'aw-1', label: 'Main Residence', category: 'real_property', current_value: 450000, last_valued_date: '2025-06-01', stale: false, in_system: true },
      { item_id: 'aw-2', label: 'Checking Account', category: 'financial_accounts', current_value: 12500, last_valued_date: '2024-01-01', stale: true, in_system: true },
    ],
    quiet_year: false,
    summary: { total_income: 1250, total_expenses: 400, total_distributions: 200, asset_count: 2, total_value: 462500 },
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------
describe('AnnualMinutesPage', () => {
  beforeEach(() => {
    mockFetchWithAuth.mockReset();
  });

  it('shows loading then renders walk and activity digest', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));

    expect(screen.getByText(/Scanning trust records/i)).toBeInTheDocument();

    await waitFor(() => expect(screen.getByText('Asset Walk')).toBeInTheDocument());
    expect(screen.getByText('Main Residence')).toBeInTheDocument();
    expect(screen.getByText('Checking Account')).toBeInTheDocument();

    await waitFor(() => expect(screen.getByText('Year Activity')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Financial Activity'));
    await waitFor(() => expect(screen.getByText('Dividend from XYZ Corp')).toBeInTheDocument());
  });

  it('walk defaults to unchanged, revalued flow requires basis', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText('Main Residence')).toBeInTheDocument());

    // Tap "Enter a new value" on Main Residence (first walk item, non-stale)
    const revalueBtns = screen.getAllByRole('button', { name: /Enter a new value/i });
    fireEvent.click(revalueBtns[0]);

    await waitFor(() => expect(screen.getByText(/Basis for change/i)).toBeInTheDocument());

    // Basis buttons should be visible (requires basis selection)
    expect(screen.getByRole('button', { name: /Comparable sale/i })).toBeInTheDocument();
  });

  it('stale banner shows and ack is required for carry-forward', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText('Checking Account')).toBeInTheDocument());

    expect(screen.getAllByText(/Unreviewed for over a year/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByLabelText(/Value is unchanged despite being unreviewed for over a year/i)).toBeInTheDocument();

    // Check stale ack exists and is clickable
    const staleAck = screen.getByLabelText(/Value is unchanged despite being unreviewed for over a year/i);
    expect(staleAck).toBeInTheDocument();
    fireEvent.click(staleAck);
    // The stale banner remains visible (it is not removed after ack)
    expect(screen.getAllByText(/Unreviewed for over a year/i).length).toBeGreaterThanOrEqual(1);
  });

  it('batch affirm respects stale exclusion', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText('Main Residence')).toBeInTheDocument());

    // There should be a batch affirm for real_property (non-stale)
    const affirmBtn = screen.getByRole('button', { name: /Affirm all unchanged/i });
    expect(affirmBtn.textContent).toContain('real property');
    expect(affirmBtn.textContent).toContain('1');

    fireEvent.click(affirmBtn);
    // The non-stale real_property item should still show unchanged button active
    const unchangedBtns = screen.getAllByRole('button', { name: /Unchanged — carry forward/i });
    expect(unchangedBtns.length).toBeGreaterThanOrEqual(1);
  });

  it('reconciliation panel renders and variance gate blocks finalize', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        // Make annual totals differ from sum of quarters so variance exists
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse({ summary: { total_income: 2000, total_expenses: 500, total_distributions: 300, asset_count: 2, total_value: 462500 } }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText(/Reconciliation to Quarterly Records/i)).toBeInTheDocument());

    // Variance checkbox should appear
    expect(screen.getByLabelText(/The difference between the quarterly records and these totals is explained or corrected/i)).toBeInTheDocument();

    // Finalize should be disabled because walk not complete + variance not acked + attestation not checked
    const finalizeBtn = screen.getByRole('button', { name: /Finalize Annual Record/i });
    expect(finalizeBtn).toBeDisabled();
  });

  it('attestation gating on finalize: disabled until checked', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText(/I affirm this full-year accounting/i)).toBeInTheDocument());

    const finalizeBtn = screen.getByRole('button', { name: /Finalize Annual Record/i });
    expect(finalizeBtn).toBeDisabled();

    // Check attestation
    const attestation = screen.getByLabelText(/I affirm this full-year accounting/i);
    fireEvent.click(attestation);

    // Still disabled because walk and variance not complete
    expect(finalizeBtn).toBeDisabled();
  });

  it('quiet year screen when no walk or activity items', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse({ groups: [], asset_walk_list: [], summary: { total_income: 0, total_expenses: 0, total_distributions: 0, asset_count: 0, total_value: 0 }, quiet_year: true }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText(/Nothing happened this fiscal year/i)).toBeInTheDocument());

    // Closed year: attestation checkbox present
    expect(screen.getByLabelText(/I affirm this full-year accounting/i)).toBeInTheDocument();
    const finalizeBtn = screen.getByRole('button', { name: /Finalize Annual Record of No Activity/i });
    expect(finalizeBtn).toBeDisabled();
  });

  it('quiet-year generation payload carries quarter_totals + quiet_year (review regression: generator panel reachability)', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse({ groups: [], asset_walk_list: [], summary: { total_income: 0, total_expenses: 0, total_distributions: 0, asset_count: 0, total_value: 0 }, quiet_year: true, quarter_totals: [{ quarter: 1, total_income: 0, total_expenses: 0, total_distributions: 0 }, { quarter: 2, total_income: 0, total_expenses: 0, total_distributions: 0 }] }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      if (url === '/minutes-templates') {
        return Promise.resolve({ ok: true, json: async () => ({ generated_document: 'doc', minutes_id: 'm1' }) });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText(/Nothing happened this fiscal year/i)).toBeInTheDocument());

    fireEvent.click(screen.getByLabelText(/I affirm this full-year accounting/i));
    fireEvent.click(screen.getByRole('button', { name: /Finalize Annual Record of No Activity/i }));

    await waitFor(() => {
      const postCall = mockFetchWithAuth.mock.calls.find(([u]) => u === '/minutes-templates');
      expect(postCall).toBeTruthy();
      const body = JSON.parse(postCall[1].body);
      expect(body.template_data.quiet_year).toBe(true);
      expect(body.template_data.quarter_totals).toHaveLength(2);
    });
  });

  it('quiet year open year allows draft without attestation', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse({ groups: [], asset_walk_list: [], summary: { total_income: 0, total_expenses: 0, total_distributions: 0, asset_count: 0, total_value: 0 }, quiet_year: true, fiscal_period: { start: '2026-01-01', end: '2026-12-31', closed: false } }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText(/Nothing happened this fiscal year/i)).toBeInTheDocument());

    expect(screen.queryByLabelText(/I affirm this full-year accounting/i)).not.toBeInTheDocument();
    const draftBtn = screen.getByRole('button', { name: /Save Draft/i });
    expect(draftBtn).not.toBeDisabled();
  });

  it('shows duplicate/resume prompt when draft exists', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [
          { minutes_id: 'm-draft', template_type: 'annual_review', status: 'draft', template_data: { fiscal_year: 2026, annual_review_items: [] } },
        ] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByRole('button', { name: /Resume draft/i })).toBeInTheDocument());

    expect(screen.getByRole('button', { name: /Start fresh/i })).toBeInTheDocument();
  });

  it('shows draft watermark when year open', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse({ fiscal_period: { start: '2026-01-01', end: '2026-12-31', closed: false } }) });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText(/DRAFT — PARTIAL YEAR/i)).toBeInTheDocument());
  });

  it('duplicate warning when non-draft existing minutes exist', async () => {
    mockFetchWithAuth.mockImplementation((url) => {
      if (url.includes('/annual-scan/')) {
        return Promise.resolve({ ok: true, json: async () => makeAnnualScanResponse() });
      }
      if (url.includes('/minutes?')) {
        return Promise.resolve({ ok: true, json: async () => [
          { minutes_id: 'm-final', template_type: 'annual_review', status: 'final', template_data: { fiscal_year: 2026 } },
        ] });
      }
      return Promise.resolve({ ok: true, json: async () => ({}) });
    });

    render(React.createElement(AnnualMinutesPage));
    await waitFor(() => expect(screen.getByText(/already exists/i)).toBeInTheDocument());
  });
});
