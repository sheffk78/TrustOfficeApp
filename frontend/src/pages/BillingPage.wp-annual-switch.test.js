import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import BillingPage from '@/pages/BillingPage';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';

jest.mock('@/context/AuthContext', () => ({ useAuth: jest.fn() }));
jest.mock('@/utils/api', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn() } }));

jest.mock('@/components/Sidebar', () => ({ Sidebar: () => <nav data-testid="sidebar" /> }));
jest.mock('@/components/MobileBottomNav', () => ({ MobileBottomNav: () => <nav data-testid="mobile-nav" /> }));
jest.mock('@/components/PageHelpButton', () => () => <div data-testid="page-help" />);
jest.mock('@/components/PageHeader', () => () => <div data-testid="page-header" />);
jest.mock('@/pages/billing/WingPointBanners', () => ({ actionParam, isWp }) =>
  <div data-testid="wp-banners" data-iswp={String(isWp)} />);
jest.mock('@/pages/billing/SubscriptionStatusCard', () => ({ onCancel }) =>
  <div data-testid="sub-card"><button data-testid="card-cancel-btn" onClick={onCancel}>Cancel</button></div>);
jest.mock('@/pages/billing/TierChangeSection', () => (props) => (
  <div data-testid="tier-change-section">
    <button data-testid="change-to-wingpoint-btn" onClick={() => props.onChangePlan('wingpoint', 'annual')}>Switch to Annual</button>
    <button data-testid="change-to-estate-btn" onClick={() => props.onChangePlan('estate', 'annual')}>Upgrade to Estate</button>
  </div>
));
jest.mock('@/pages/billing/BillingFAQ', () => () => <div data-testid="faq" />);
jest.mock('@/components/billing/CancelFlowModal', () => ({ open, onOpenChange }) =>
  open ? (
    <div data-testid="cancel-flow-modal-open">
      <button data-testid="modal-close-stub" onClick={() => onOpenChange(false)}>Close</button>
    </div>
  ) : null);

jest.mock('@/components/ui/button', () => ({
  Button: (props) => {
    const { children, ...rest } = props;
    return <button {...rest}>{children}</button>;
  },
  buttonVariants: () => 'mocked-button-variants',
}));

jest.mock('@/components/ui/alert-dialog', () => ({
  AlertDialog: ({ open, children, onOpenChange }) => open ? <div data-testid="alert-dialog">{children}</div> : null,
  AlertDialogContent: ({ children }) => <div data-testid="alert-dialog-content">{children}</div>,
  AlertDialogHeader: ({ children }) => <div>{children}</div>,
  AlertDialogFooter: ({ children }) => <div>{children}</div>,
  AlertDialogTitle: ({ children }) => <h2>{children}</h2>,
  AlertDialogDescription: ({ children }) => <div data-testid="alert-dialog-desc">{children}</div>,
  AlertDialogCancel: (props) => <button {...props}>Cancel</button>,
  AlertDialogAction: (props) => <button {...props} data-testid="plan-confirm-confirm">Confirm</button>,
}));

jest.mock('lucide-react', () => {
  const Stub = (props) => <span data-testid="icon" {...props} />;
  return new Proxy({}, { get: () => Stub });
});

jest.mock('@/components/Spinner', () => ({ size, className }) => <span data-testid="spinner">Spinner</span>);

const user = { email: 'a@b.com', is_wingpoint: true };
const selectedTrust = { trust_id: 't1' };

function setupMocks(subscription = null) {
  fetchWithAuth.mockImplementation(async (endpoint) => {
    if (endpoint === '/subscription') {
      return { ok: true, json: async () => subscription };
    }
    return { ok: false };
  });
  useAuth.mockReturnValue({ user, selectedTrust, loadSubscriptionState: jest.fn() });
}

async function renderBilling() {
  let cmp;
  await waitFor(() => {
    cmp = render(<BillingPage />);
  });
  return cmp;
}

describe('BillingPage — WingPoint annual switch', () => {
  beforeEach(() => { jest.clearAllMocks(); });

  it('monthly WP member sees switch button and preview is fetched on click', async () => {
    setupMocks({
      plan_type: 'wingpoint',
      status: 'active',
      billing_period: 'monthly',
      is_legacy_price: false,
    });

    fetchWithAuth.mockImplementation(async (endpoint, options) => {
      if (endpoint === '/subscription') {
        return { ok: true, json: async () => ({ plan_type: 'wingpoint', status: 'active', billing_period: 'monthly', is_legacy_price: false }) };
      }
      if (endpoint === '/subscription/change-plan-preview') {
        return {
          ok: true,
          json: async () => ({
            amount_due_now_cents: 84900,
            next_renewal_price_cents: 94800,
            proration_credit_cents: 0,
            explanation: 'No immediate charge surprise',
            preview_token: 'test-preview-token',
          }),
        };
      }
      return { ok: false };
    });

    await renderBilling();
    await screen.findByTestId('tier-change-section');
    fireEvent.click(screen.getByTestId('change-to-wingpoint-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('wp-preview-details')).toBeInTheDocument();
    });

    expect(screen.getByTestId('wp-preview-details')).toBeInTheDocument();
    // Verify preview structure includes amount label and annual renewal
    expect(screen.getByTestId('wp-preview-details')).toHaveTextContent(/Amount due now/i);
    expect(screen.getByTestId('wp-preview-details')).toHaveTextContent('$948.00/annual');
    expect(screen.getByTestId('wp-preview-details')).toHaveTextContent('No immediate charge surprise');
  });

  it('confirms change after preview loads and executes change-plan', async () => {
    setupMocks({
      plan_type: 'wingpoint',
      status: 'active',
      billing_period: 'monthly',
      is_legacy_price: false,
    });

    fetchWithAuth.mockImplementation(async (endpoint, options) => {
      if (endpoint === '/subscription') {
        return { ok: true, json: async () => ({ plan_type: 'wingpoint', status: 'active', billing_period: 'monthly', is_legacy_price: false }) };
      }
      if (endpoint === '/subscription/change-plan-preview') {
        return {
          ok: true,
          json: async () => ({
            amount_due_now_cents: 84900,
            next_renewal_price_cents: 94800,
            proration_credit_cents: 0,
            explanation: 'No immediate charge surprise',
            preview_token: 'test-preview-token',
          }),
        };
      }
      if (endpoint === '/subscription/change-plan') {
        return { ok: true, json: async () => ({ status: 'changed', message: 'Switched to annual' }) };
      }
      return { ok: false };
    });

    await renderBilling();
    await screen.findByTestId('tier-change-section');
    fireEvent.click(screen.getByTestId('change-to-wingpoint-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('wp-preview-details')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByTestId('plan-confirm-confirm'));
    await waitFor(() => {
      expect(fetchWithAuth).toHaveBeenCalledWith(
        '/subscription/change-plan',
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({ plan_type: 'wingpoint', billing_period: 'annual', preview_token: 'test-preview-token' }),
        })
      );
    });
  });

  it('no subscription does not show tier change section', async () => {
    setupMocks(null);
    await renderBilling();
    expect(screen.queryByTestId('tier-change-section')).not.toBeInTheDocument();
  });

  it('non-WP active member does not trigger preview on non-WP plan click', async () => {
    setupMocks({ plan_type: 'trustee', status: 'active', billing_period: 'monthly', is_legacy_price: false });
    await renderBilling();
    await screen.findByTestId('tier-change-section');

    // Click estate upgrade; should open confirm dialog without preview
    fireEvent.click(screen.getByTestId('change-to-estate-btn'));
    await waitFor(() => {
      expect(screen.getByTestId('plan-confirm-confirm')).toBeInTheDocument();
    });
    const previewCalls = fetchWithAuth.mock.calls.filter(([url]) => url === '/subscription/change-plan-preview');
    expect(previewCalls.length).toBe(0);
  });

  it('failed preview shows error and disables confirm', async () => {
    setupMocks({
      plan_type: 'wingpoint',
      status: 'active',
      billing_period: 'monthly',
      is_legacy_price: false,
    });

    fetchWithAuth.mockImplementation(async (endpoint) => {
      if (endpoint === '/subscription') {
        return { ok: true, json: async () => ({ plan_type: 'wingpoint', status: 'active', billing_period: 'monthly', is_legacy_price: false }) };
      }
      if (endpoint === '/subscription/change-plan-preview') {
        return { ok: false, json: async () => ({ detail: 'Preview failed' }) };
      }
      return { ok: false };
    });

    await renderBilling();
    await screen.findByTestId('tier-change-section');
    fireEvent.click(screen.getByTestId('change-to-wingpoint-btn'));

    await waitFor(() => {
      expect(screen.getByTestId('wp-preview-error')).toHaveTextContent('Preview failed');
    });

    expect(screen.getByTestId('plan-confirm-confirm')).toBeDisabled();
  });
});
