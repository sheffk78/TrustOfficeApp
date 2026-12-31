/**
 * Regression test — single-trust accounts must have an add-trust affordance.
 *
 * Failure this locks: TrustManager renders only at trusts.length >= 2 and the
 * no-trusts empty state only at 0, so an account with EXACTLY 1 trust had no
 * add-trust control anywhere in the app.
 */
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import DashboardPage from '../pages/DashboardPage';

const mockNavigate = jest.fn();

jest.mock('react-router-dom', () => ({
  ...jest.requireActual('react-router-dom'),
  useNavigate: () => mockNavigate,
  useLocation: () => ({ pathname: '/dashboard', search: '' }),
}));

let mockDashboardReturn;
jest.mock('../pages/dashboard/useDashboardData', () => ({
  useDashboardData: () => mockDashboardReturn,
}));

// Keep the page light: the affordance under test sits above these.
jest.mock('../components/Sidebar', () => ({ Sidebar: () => null, default: () => null }));
jest.mock('../components/AttentionPanel', () => ({ __esModule: true, default: () => null }));
jest.mock('../components/TrustManager', () => ({
  TrustManager: () => <div data-testid="trust-manager-stub" />,
}));
// These all consume useAuth() directly, which isn't mounted in this unit test.
jest.mock('../components/MobileBottomNav', () => ({ MobileBottomNav: () => null, default: () => null }));
jest.mock('../components/PageHeader', () => ({ __esModule: true, default: () => null }));
jest.mock('../components/ReviewPromptModal', () => ({ ReviewPromptModal: () => null, default: () => null }));
jest.mock('../components/FeedbackPromptModal', () => ({ FeedbackPromptModal: () => null, default: () => null }));
jest.mock('../components/BankingSummaryCard', () => ({ __esModule: true, default: () => null }));
jest.mock('../components/SpendingThresholdCard', () => ({ __esModule: true, default: () => null }));
jest.mock('../pages/dashboard/DashboardBanners', () => ({ DashboardBanners: () => null }));
jest.mock('../pages/dashboard/DashboardWpWelcome', () => ({ DashboardWpWelcome: () => null }));
jest.mock('../pages/dashboard/DashboardNextActionHero', () => ({ DashboardNextActionHero: () => null }));
jest.mock('../pages/dashboard/DashboardOnboardingChecklist', () => ({ DashboardOnboardingChecklist: () => null }));
jest.mock('../pages/dashboard/DashboardWeeklyBriefing', () => ({ DashboardWeeklyBriefing: () => null }));
jest.mock('../pages/dashboard/DashboardTodaysFocus', () => ({ DashboardTodaysFocus: () => null }));
jest.mock('../pages/dashboard/DashboardTaxCalendar', () => ({ DashboardTaxCalendar: () => null }));
jest.mock('../pages/dashboard/DashboardHealthScoreCard', () => ({ DashboardHealthScoreCard: () => null }));
jest.mock('../pages/dashboard/DashboardQuickActionsCard', () => ({ DashboardQuickActionsCard: () => null }));
jest.mock('../pages/dashboard/DashboardTrustAdminCard', () => ({ DashboardTrustAdminCard: () => null }));
jest.mock('../pages/dashboard/DashboardRecentActivity', () => ({ DashboardRecentActivity: () => null }));
jest.mock('../pages/dashboard/DashboardWhatsNextSummary', () => ({ DashboardWhatsNextSummary: () => null }));
jest.mock('../pages/org-console/DashboardOrgWorkspacesCard', () => ({ __esModule: true, default: () => null }));

const baseDashboard = {
  user: { user_id: 'u1', name: 'Test', email: 't@example.com' },
  selectedTrust: { trust_id: 'trust_1', name: 'First Trust' },
  dashboard: null,
  loading: false,
  weeklyBriefing: null,
  onboardingExpanded: false,
  setOnboardingExpanded: jest.fn(),
  taxDeadlines: [],
  taxDeadlinesLoading: false,
  upgradeBannerDismissed: false,
  setUpgradeBannerDismissed: jest.fn(),
  showWpWelcome: false,
  wpBannerVisible: false,
  toggleOnboardingStep: jest.fn(),
  dismissOnboarding: jest.fn(),
  dismissWpWelcome: jest.fn(),
  goToTrustDocsFromWp: jest.fn(),
  dismissInsight: jest.fn(),
  handleCreateDemo: jest.fn(),
  restoreChecklist: jest.fn(),
};

function renderWith({ trusts, subscription }) {
  mockDashboardReturn = {
    ...baseDashboard,
    trusts,
    trustsLoading: false,
    subscription,
  };
  return render(
    <MemoryRouter>
      <DashboardPage />
    </MemoryRouter>
  );
}

beforeEach(() => {
  mockNavigate.mockClear();
  sessionStorage.clear();
});

describe('Dashboard — add-trust affordance for single-trust accounts', () => {
  test('one trust at its limit shows an upgrade CTA (not a dead end)', () => {
    renderWith({
      trusts: [{ trust_id: 'trust_1', name: 'First Trust' }],
      subscription: { plan_type: 'forever_free', trust_limit: 1, trust_count: 1 },
    });

    const cta = screen.getByTestId('add-trust-upgrade-cta');
    expect(cta).toBeInTheDocument();
    // Must say the real limit, not a vague "upgrade" with no number.
    // (asserted via textContent: the sentence spans several JSX text nodes)
    const affordance = screen.getByTestId('add-trust-affordance');
    expect(affordance.textContent).toMatch(/supports 1 trust/i);
    expect(affordance.textContent).toMatch(/using 1/i);
    // At the limit the wizard is a hard stop, so it must NOT be offered.
    expect(screen.queryByTestId('add-trust-create-cta')).not.toBeInTheDocument();
  });

  test('one trust below its limit offers Add Trust and routes to the wizard', () => {
    renderWith({
      trusts: [{ trust_id: 'trust_1', name: 'First Trust' }],
      subscription: { plan_type: 'estate', trust_limit: 8, trust_count: 1 },
    });

    const cta = screen.getByTestId('add-trust-create-cta');
    expect(cta).toBeInTheDocument();
    expect(screen.getByText(/supports 8 trusts/i)).toBeInTheDocument();
    cta.click();
    expect(mockNavigate).toHaveBeenCalledWith('/onboarding');
  });

  test('one trust on an unlimited plan still offers Add Trust', () => {
    renderWith({
      trusts: [{ trust_id: 'trust_1', name: 'First Trust' }],
      subscription: { plan_type: 'advisor', trust_limit: 'unlimited', trust_count: 1 },
    });

    expect(screen.getByTestId('add-trust-create-cta')).toBeInTheDocument();
    expect(screen.getByText(/unlimited trusts/i)).toBeInTheDocument();
  });

  test('placeholder subscription (limit 999, count 0) never renders "999 trusts"', () => {
    // Regression: buildAdminSubscriptionState hardcodes trust_limit 999 /
    // trust_count 0. The first shipped version printed "supports 999 trusts ·
    // 0 in use" on an account holding one trust.
    renderWith({
      trusts: [{ trust_id: 'trust_1', name: 'First Trust' }],
      subscription: { plan_type: 'forever_free', trust_limit: 999, trust_count: 0 },
    });

    const affordance = screen.getByTestId('add-trust-affordance');
    expect(affordance.textContent).not.toMatch(/999/);
    expect(affordance.textContent).not.toMatch(/0 in use/);
    // Must not claim a limit it doesn't know — "unlimited" would be a guess too.
    expect(affordance.textContent).not.toMatch(/unlimited/i);
    expect(affordance.textContent).toMatch(/Add another trust/i);
  });

  test('two or more trusts use Trust Manager instead of the affordance', () => {
    renderWith({
      trusts: [
        { trust_id: 'trust_1', name: 'First' },
        { trust_id: 'trust_2', name: 'Second' },
      ],
      subscription: { plan_type: 'estate', trust_limit: 8, trust_count: 2 },
    });

    expect(screen.getByTestId('trust-manager-section')).toBeInTheDocument();
    expect(screen.queryByTestId('add-trust-affordance')).not.toBeInTheDocument();
  });
});
