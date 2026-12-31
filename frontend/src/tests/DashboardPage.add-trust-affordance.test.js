/**
 * Regression test — a single-trust account must still see its trust roster.
 *
 * Failure this locks: the Trust Manager section rendered only at
 * trusts.length >= 2 and the "No trusts yet" empty state only at 0, so an
 * account holding EXACTLY one trust got neither — no list, no "New Trust"
 * button, and no add-trust control anywhere in the app. The fix is the roster
 * itself, not a second CTA above it.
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

// The roster's own behaviour is covered by TrustManager's suite; here we only
// care whether the dashboard chooses to render it.
jest.mock('../components/TrustManager', () => ({
  TrustManager: () => <div data-testid="trust-manager-stub" />,
}));

// These consume useAuth() directly, which isn't mounted in this unit test.
jest.mock('../components/Sidebar', () => ({ Sidebar: () => null, default: () => null }));
jest.mock('../components/AttentionPanel', () => ({ __esModule: true, default: () => null }));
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

function renderWith({ trusts }) {
  mockDashboardReturn = { ...baseDashboard, trusts, trustsLoading: false };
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

describe('Dashboard — trust roster for a single-trust account', () => {
  test('one trust still renders the Trust Manager (the only place to add another)', () => {
    renderWith({ trusts: [{ trust_id: 'trust_1', name: 'First Trust' }] });

    expect(screen.getByTestId('trust-manager-section')).toBeInTheDocument();
    expect(screen.getByTestId('trust-manager-stub')).toBeInTheDocument();
  });

  test('two or more trusts render it too', () => {
    renderWith({
      trusts: [
        { trust_id: 'trust_1', name: 'First' },
        { trust_id: 'trust_2', name: 'Second' },
      ],
    });

    expect(screen.getByTestId('trust-manager-section')).toBeInTheDocument();
  });

  test('zero trusts renders no roster, so the empty state stays in charge', () => {
    renderWith({ trusts: [] });

    expect(screen.queryByTestId('trust-manager-section')).not.toBeInTheDocument();
  });

  test('no duplicate add-trust card is invented above the roster', () => {
    // A second CTA duplicated "New Trust" and stated plan limits the frontend
    // does not actually know (trust_limit 999 is a placeholder, not a number).
    renderWith({ trusts: [{ trust_id: 'trust_1', name: 'First Trust' }] });

    expect(screen.queryByTestId('add-trust-affordance')).not.toBeInTheDocument();
    expect(screen.queryByTestId('add-trust-create-cta')).not.toBeInTheDocument();
    expect(screen.queryByTestId('add-trust-upgrade-cta')).not.toBeInTheDocument();
  });
});
