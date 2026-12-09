import React from 'react';
import { render, screen, waitFor, act, fireEvent } from '@testing-library/react';
import GovernancePage from '@/pages/GovernancePage';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';

jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));
jest.mock('@/utils/errors', () => ({
  showError: jest.fn(),
}));
jest.mock('@/components/PageHeader', () => ({ __esModule: true, default: () => <div data-testid="page-header" /> }));
jest.mock('@/components/EducationalPanel', () => () => <div data-testid="edu" />);
jest.mock('@/components/ui/button', () => {
  const React = require('react');
  return {
    Button: ({ children, ...rest }) => <button {...rest}>{children}</button>,
  };
});

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('react-router-dom', () => ({
  Link: ({ to, children, ...rest }) => <a href={to} {...rest}>{children}</a>,
  Navigate: ({ to }) => <span data-testid="navigate">{to}</span>,
  useNavigate: () => jest.fn(),
  useParams: () => ({}),
  useSearchParams: () => [new URLSearchParams(), jest.fn()],
  useLocation: () => ({ pathname: '/', search: '' }),
  Routes: ({ children }) => <>{children}</>,
  Route: () => null,
  default: {},
}));

const RISK_FINDING = {
  type: 'missing_document',
  title: 'Schedule A (Assets) not found in Document Vault',
  detail: 'No Trust Assets found in vault',
  severity: 'high',
  penalty: 5,
  deeplink: '/schedule-a',
};

const jsonResponse = (body, ok = true) => ({ ok, json: async () => body });

describe('GovernancePage risk-finding Resolve', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    useAuth.mockReturnValue({ selectedTrust: { trust_id: 't1', trust_name: 'Test Trust' } });
    fetchWithAuth.mockImplementation((url, opts) => {
      const u = String(url);
      if (u.startsWith('/insights/resolve')) {
        return Promise.resolve(jsonResponse({
          message: 'Insight resolved',
          criterion_name: 'risk:missing_document',
          receipt: 'resolved — reviewed, no action taken',
          resolved: true,
        }));
      }
      if (u.startsWith('/insights/dismissed')) {
        return Promise.resolve(jsonResponse({ dismissed_insights: [] }));
      }
      if (u.includes('/history')) {
        return Promise.resolve(jsonResponse({ history: [] }));
      }
      if (u.startsWith('/governance/')) {
        return Promise.resolve(jsonResponse({
          total_score: 70,
          risk_penalty: 5,
          risk_findings: [RISK_FINDING],
          criteria: [],
          health_color: 'yellow',
        }));
      }
      return Promise.resolve(jsonResponse({}));
    });
  });

  it('persists the resolution and shows the receipt', async () => {
    await act(async () => {
      render(<GovernancePage />);
    });

    const resolveBtn = await screen.findByTestId('resolve-risk-missing_document');
    await act(async () => {
      fireEvent.click(resolveBtn);
    });

    await waitFor(() => {
      expect(fetchWithAuth).toHaveBeenCalledWith(
        '/insights/resolve',
        expect.objectContaining({
          method: 'POST',
          body: expect.stringContaining('risk:missing_document'),
        })
      );
    });

    const call = fetchWithAuth.mock.calls.find(([url]) => String(url).startsWith('/insights/resolve'));
    const body = JSON.parse(call[1].body);
    expect(body.trust_id).toBe('t1');
    expect(body.criterion_name).toBe('risk:missing_document');
    expect(body.alert_title).toBe('Schedule A (Assets) not found in Document Vault');

    await waitFor(() => {
      expect(toast.success).toHaveBeenCalledWith('resolved — reviewed, no action taken');
    });
  });
});

const EXEMPT_CRITERIA = [
  {
    name: 'Completed Rule',
    description: 'An applicable, satisfied rule',
    points: 15,
    max_points: 15,
    achieved: true,
    no_data: false,
    not_applicable: false,
  },
  {
    name: '508 Trust Rule',
    description: 'Only applies to another trust type',
    points: 0,
    max_points: 15,
    achieved: false,
    no_data: false,
    not_applicable: true,
  },
  {
    name: 'Insufficient Data Rule',
    description: 'Not enough information to score',
    points: 0,
    max_points: 15,
    achieved: false,
    no_data: true,
    not_applicable: false,
  },
];

function mockGovernanceCriteria(criteria, riskFindings = []) {
  fetchWithAuth.mockImplementation((url) => {
    const u = String(url);
    if (u.includes('/history')) {
      return Promise.resolve(jsonResponse({ history: [] }));
    }
    if (u.startsWith('/governance/')) {
      return Promise.resolve(jsonResponse({
        total_score: 100,
        applicable_max: 15,
        risk_penalty: 0,
        risk_findings: riskFindings,
        criteria,
        health_color: 'green',
      }));
    }
    return Promise.resolve(jsonResponse({}));
  });
}

describe('GovernancePage applicable criteria', () => {
  beforeEach(() => {
    jest.clearAllMocks();
    useAuth.mockReturnValue({ selectedTrust: { trust_id: 't1', trust_name: 'Test Trust' } });
    mockGovernanceCriteria(EXEMPT_CRITERIA);
  });

  it('hides not-applicable and no-data rows by default and reveals them in Advanced view', async () => {
    render(<GovernancePage />);

    expect(await screen.findByText('Completed Rule')).toBeInTheDocument();
    expect(screen.queryByText('508 Trust Rule')).not.toBeInTheDocument();
    expect(screen.queryByText('Insufficient Data Rule')).not.toBeInTheDocument();
    expect(screen.getByTestId('advanced-criteria-toggle').previousSibling).toHaveTextContent(
      '2 scoring rules not applicable to this trust are excluded.'
    );
    expect(screen.getByText('All applicable criteria are met. Your trust is in good standing across the rules that apply.')).toBeInTheDocument();
    expect(screen.queryByTestId('risk-overview')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Advanced view' }));

    const notApplicableRow = screen.getByTestId('governance-criterion-508 Trust Rule');
    expect(notApplicableRow).toHaveTextContent('Not applicable to this trust type');
    expect(notApplicableRow).toHaveTextContent('Excluded');
    expect(notApplicableRow).not.toHaveTextContent('0/15');
    expect(notApplicableRow.querySelector('button')).toBeNull();
    expect(screen.getByText('Insufficient Data Rule')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Hide advanced view' }));
    expect(screen.queryByText('508 Trust Rule')).not.toBeInTheDocument();
    expect(screen.queryByText('Insufficient Data Rule')).not.toBeInTheDocument();
  });

  it('excludes non-applicable and no-data rows from at-risk counts and missing points', async () => {
    mockGovernanceCriteria([
      ...EXEMPT_CRITERIA,
      {
        name: 'Incomplete Applicable Rule',
        description: 'Needs action',
        points: 5,
        max_points: 15,
        achieved: false,
        no_data: false,
        not_applicable: false,
      },
    ]);

    render(<GovernancePage />);

    expect(await screen.findByTestId('risk-overview')).toHaveTextContent(
      '10 points missing across 1 area'
    );
  });
});
