import { Link, useNavigate, useLocation } from 'react-router-dom';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { Button } from '@/components/ui/button';
import { FileText, ArrowRight } from 'lucide-react';
import PageHeader from '@/components/PageHeader';
import { TrustManager } from '@/components/TrustManager';
import BankingSummaryCard from '@/components/BankingSummaryCard';
import SpendingThresholdCard from '@/components/SpendingThresholdCard';
import { useState, useEffect, useRef } from 'react';

import { useDashboardData } from './dashboard/useDashboardData';
import { DashboardBanners } from './dashboard/DashboardBanners';
import { get2faStatus } from '@/utils/twoFactor';
import { useTwoFactorEnrollmentNag } from '@/hooks/use2faEnrollmentNag';
import { DashboardWpWelcome } from './dashboard/DashboardWpWelcome';
import { DashboardNextActionHero } from './dashboard/DashboardNextActionHero';
import { DashboardOnboardingChecklist } from './dashboard/DashboardOnboardingChecklist';
import { DashboardWeeklyBriefing } from './dashboard/DashboardWeeklyBriefing';
import { DashboardTodaysFocus } from './dashboard/DashboardTodaysFocus';
import { DashboardTaxCalendar } from './dashboard/DashboardTaxCalendar';
import { DashboardHealthScoreCard } from './dashboard/DashboardHealthScoreCard';
import { DashboardQuickActionsCard } from './dashboard/DashboardQuickActionsCard';
import DashboardOrgWorkspacesCard from './org-console/DashboardOrgWorkspacesCard';
import { DashboardTrustAdminCard } from './dashboard/DashboardTrustAdminCard';
import { DashboardRecentActivity } from './dashboard/DashboardRecentActivity';
import { DashboardWhatsNextSummary } from './dashboard/DashboardWhatsNextSummary';
import { ReviewPromptModal } from '@/components/ReviewPromptModal';
import { FeedbackPromptModal } from '@/components/FeedbackPromptModal';
import { getOnboardingProgress, computeNextAction } from './dashboard/constants';
import AttentionPanel from '@/components/AttentionPanel';

export default function DashboardPage() {
  const navigate = useNavigate();
  const location = useLocation();
  // Org-view session detection (council R3, 2026-10-09): when an advisor is
  // inside a client's workspace the dashboard must present THAT client's
  // account — own-trust management UI stays hidden. Reactive to enter/exit.
  const [orgViewTick, setOrgViewTick] = useState(0);
  useEffect(() => {
    const onChange = () => setOrgViewTick((t) => t + 1);
    window.addEventListener('org_view_changed', onChange);
    return () => window.removeEventListener('org_view_changed', onChange);
  }, []);
  const orgView = (() => {
    try { return JSON.parse(sessionStorage.getItem('org_view_data') || 'null'); } catch (e) { return null; }
  })();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  void orgViewTick;
  const clientName = orgView?.client_name || '';
  const [nextActionDismissed, setNextActionDismissed] = useState(false);
  const [weeklyBriefingDismissed, setWeeklyBriefingDismissed] = useState(false);
  const {
    user,
    selectedTrust,
    trusts,
    trustsLoading,
    subscription,
    dashboard,
    loading,
    weeklyBriefing,
    onboardingExpanded,
    setOnboardingExpanded,
    taxDeadlines,
    taxDeadlinesLoading,
    upgradeBannerDismissed,
    setUpgradeBannerDismissed,
    showWpWelcome,
    wpBannerVisible,
    toggleOnboardingStep,
    dismissOnboarding,
    dismissWpWelcome,
    goToTrustDocsFromWp,
    dismissInsight,
    handleCreateDemo,
    restoreChecklist,
  } = useDashboardData();

  // Get insights from dashboard API (single source of truth)
  const insights = dashboard?.governance_insights || [];
  const onboarding = dashboard?.onboarding_state;
  const onboardingProgress = getOnboardingProgress(onboarding, selectedTrust);
  const healthScore = dashboard?.health_score;
  const stats = dashboard?.stats;
  const activities = dashboard?.recent_activity || [];
  const nextAction = computeNextAction(taxDeadlines, onboardingProgress, insights);

  // 2FA admin nag: show while an enforced-but-unenrolled account opens the
  // dashboard. Two triggers per the contract: login/me payload flags
  // needs_2fa_enrollment, or /auth/2fa/status reports enforced + not enabled.
  const [twoFaBannerVisible, setTwoFaBannerVisible] = useState(
    Boolean(user?.needs_2fa_enrollment)
  );
  useEffect(() => {
    if (user?.needs_2fa_enrollment) {
      setTwoFaBannerVisible(true);
      return;
    }
    let cancelled = false;
    get2faStatus()
      .then((status) => {
        if (!cancelled && status?.enforced && !status?.enabled) {
          setTwoFaBannerVisible(true);
        }
      })
      .catch(() => {
        // No 2FA endpoints available (or not logged in): never show the nag.
      });
    return () => { cancelled = true; };
  }, [user?.needs_2fa_enrollment, user?.user_id]);

  // Enrollment nag: shown to EVERY non-enrolled user (admins who are enforced
  // already get the persistent admin nag above, which keeps priority).
  const { visible: enrollmentNagVisible, dismiss: dismissEnrollmentNag } =
    useTwoFactorEnrollmentNag(twoFaBannerVisible);

  // Progressive disclosure gate — recommendation sections (Today's Focus,
  // Weekly Briefing, Tax Calendar) are noise for new users who haven't
  // finished Getting Started. They only appear once onboarding is complete
  // OR the user has explicitly dismissed the checklist.
  const onboardingComplete =
    onboardingProgress.completed >= onboardingProgress.total ||
    onboarding?.checklist_dismissed === true;

  // Phase-1 pinning: when onboarding is incomplete, the checklist is the sole
  // top element. Scorecard, attention panel, insights, etc collapse into one
  // "What's next" summary below it. Normal dashboard restores when complete.
  const isGettingStartedIncomplete = !onboardingComplete;

  // Review prompt: show when all onboarding steps are complete OR checklist is dismissed
  const showReviewPrompt = !loading && onboarding && (
    onboardingProgress.completed >= onboardingProgress.total ||
    onboarding.checklist_dismissed === true
  );

  // Feedback prompt: show after user has created 3+ minutes entries
  // total_decisions = minutes_records + minutes_templates counts from backend
  const showFeedbackPrompt = !loading && stats && (stats.total_decisions >= 3);

  // Determine if this is a new trust (less than 14 days old)
  const trustCreatedAt = selectedTrust?.created_at;
  const trustAgeDays = trustCreatedAt
    ? Math.floor((Date.now() - new Date(trustCreatedAt).getTime()) / (1000 * 60 * 60 * 24))
    : 0;
  const isNewTrust = trustAgeDays < 14;

  // Single-origin nav: if arriving from a trust card "Open", scroll the
  // Getting Started checklist into view so the member lands where they
  // need to act (addresses Jill's confusion, 26:48/27:14).
  const checklistRef = useRef(null);
  useEffect(() => {
    if (location.state?.fromTrustCard && checklistRef.current) {
      checklistRef.current.scrollIntoView({ behavior: 'smooth', block: 'start' });
      // Clear the flag so refresh doesn't re-scroll
      navigate(location.pathname, { replace: true, state: {} });
    }
  }, [location, navigate]);

  // Empty state - no trusts
  if (!loading && trusts.length === 0) {
    return (
      <div className="main-layout" data-testid="dashboard-page">
        <Sidebar />
        <main className="main-content">
          <div className="page-container">
            <div className="empty-state max-w-lg mx-auto mt-16">
              <div className="w-16 h-16 bg-navy/5 flex items-center justify-center mx-auto mb-6">
                <FileText className="w-8 h-8 text-navy/30" />
              </div>
              <h2 className="font-serif text-2xl text-navy mb-2">No Trusts Yet</h2>
              <p className="text-muted-foreground mb-6">
                Create your first trust to start managing governance
              </p>
              <div className="space-y-3">
                <Button onClick={() => navigate('/onboarding')} className="btn-primary">
                  Create Your First Trust
                </Button>
                <Button onClick={handleCreateDemo} variant="outline" className="btn-secondary">
                  Use Demo Data
                </Button>
              </div>
            </div>
          </div>
        </main>
      </div>
    );
  }

  return (
    <div className="main-layout" data-testid="dashboard-page">
      <Sidebar />
      <main className="main-content dot-grid">
        <DashboardBanners
          wpBannerVisible={wpBannerVisible}
          twoFaBannerVisible={twoFaBannerVisible}
          enrollmentNagVisible={enrollmentNagVisible}
          onEnrollmentNagDismiss={dismissEnrollmentNag}
        />

        <div className="page-container">
          <DashboardWpWelcome
            showWpWelcome={showWpWelcome}
            goToTrustDocsFromWp={() => goToTrustDocsFromWp(navigate)}
            dismissWpWelcome={dismissWpWelcome}
            onboardingProgress={onboardingProgress}
          />

          {/* Page Header (shared component) */}
          <PageHeader
            title="Dashboard"
            subtitle={
              orgView
              ? `${clientName || 'The client'}'s workspace — trust administration at a glance for ${selectedTrust?.name || orgView.trust_name || 'their trust'}`
              : <>Trust administration at a glance — view key metrics, upcoming deadlines, and quick actions for {selectedTrust?.name || 'your trust'}</>
            }
            help={{
              items: [
                { text: "View your trust's key metrics at a glance — defensibility score, upcoming deadlines, and recent activity" },
                { text: 'Use Quick Actions to jump to common tasks like recording a distribution or adding an asset' },
                { text: 'Complete your onboarding checklist to set up your trust profile' },
              ],
              taPrompt: 'Walk me through the Dashboard page and what I should do first',
            }}
          />

          {/* Add-Trust affordance — single-trust accounts (council fix 2026-12-30).
              Failure this prevents: Trust Manager renders only at trusts.length >= 2
              and the empty state only at 0, so a user with EXACTLY 1 trust saw no
              add-trust control anywhere in the app (Settings' dialog open-handler is
              dead code). Every single-trust plan — Trustee, free, forever_free — was
              a dead end the moment they wanted a second trust. */}
          {trusts.length === 1 && !loading && !orgView && (
            <div className="mb-8" data-testid="add-trust-affordance">
              {(() => {
                const rawLimit = subscription?.trust_limit;
                // 999 is a frontend placeholder (buildAdminSubscriptionState), NOT a
                // real entitlement, so it cannot be rendered as a number OR as
                // "unlimited" — the app doesn't actually know the limit here. Only
                // a real server value or an explicit 'unlimited' counts as known.
                const limitKnown =
                  rawLimit !== null && rawLimit !== undefined && rawLimit !== 999;
                const unlimited = limitKnown && rawLimit === 'unlimited';
                // Prefer the real loaded trust list over the placeholder counter.
                const count = trusts.length;
                const atLimit =
                  limitKnown && !unlimited && Number(rawLimit) > 0 && count >= Number(rawLimit);
                return atLimit ? (
                  <div className="card-trust flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                    <div>
                      <h3 className="font-serif text-lg text-navy">Manage multiple trusts</h3>
                      <p className="text-sm text-muted-foreground mt-1">
                        Your plan supports {rawLimit} {Number(rawLimit) === 1 ? 'trust' : 'trusts'} and you're using {count}.
                        Upgrade to add more.
                      </p>
                    </div>
                    <Button
                      className="btn-primary shrink-0"
                      onClick={() => navigate('/settings/billing?wp=1&action=upgrade')}
                      data-testid="add-trust-upgrade-cta"
                    >
                      Upgrade to add trusts
                    </Button>
                  </div>
                ) : (
                  <div className="card-trust flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                    <div>
                      <h3 className="font-serif text-lg text-navy">Add another trust</h3>
                      <p className="text-sm text-muted-foreground mt-1">
                        {unlimited
                          ? 'Your plan supports unlimited trusts.'
                          : limitKnown
                            ? `Your plan supports ${rawLimit} ${Number(rawLimit) === 1 ? 'trust' : 'trusts'} · ${count} in use.`
                            : 'Add another trust to your account.'}
                      </p>
                    </div>
                    <Button
                      className="btn-primary shrink-0"
                      onClick={() => navigate('/onboarding')}
                      data-testid="add-trust-create-cta"
                    >
                      Add Trust
                    </Button>
                  </div>
                );
              })()}
            </div>
          )}

          {/* Trust Manager Section — shown when user has 2+ trusts.
              NEVER during an org-view session (council R3, 2026-10-09): inside a
              client's workspace the dashboard reflects THEIR account only — the
              advisor's own trust roster must not render here. */}
          {trusts.length >= 2 && !loading && !orgView && (
            <div className="mb-8" data-testid="trust-manager-section">
              <TrustManager embedded />
            </div>
          )}

          <AttentionPanel />

          {loading ? (
            <div>
              <p className="text-sm text-muted-foreground mb-6" data-testid="dashboard-loading-text">
                Loading your trust dashboard…
              </p>
              <div className="card-grid">
                {[1, 2, 3].map((i) => (
                  <div key={i} className="card-trust">
                    <div className="skeleton h-6 w-32 mb-4"></div>
                    <div className="skeleton h-20 w-full"></div>
                  </div>
                ))}
              </div>
            </div>
          ) : isGettingStartedIncomplete ? (
            <>
              {/* Phase 1 — Getting Started dominates. Checklist is the sole top
                  element; everything else collapses into a single preview. */}
              <div ref={checklistRef}>
                <DashboardOnboardingChecklist
                  onboarding={onboarding}
                  onboardingProgress={onboardingProgress}
                  onboardingExpanded={onboardingExpanded}
                  setOnboardingExpanded={setOnboardingExpanded}
                  toggleOnboardingStep={toggleOnboardingStep}
                  dismissOnboarding={dismissOnboarding}
                  restoreChecklist={restoreChecklist}
                  selectedTrust={selectedTrust}
                />
              </div>

              <DashboardWhatsNextSummary
                healthScore={healthScore}
                insights={insights}
                stats={stats}
                nextAction={nextAction}
                onboardingProgress={onboardingProgress}
              />
            </>
          ) : (
            <>
              <DashboardNextActionHero
                nextAction={nextActionDismissed ? null : nextAction}
                onDismiss={() => setNextActionDismissed(true)}
              />
              <DashboardOrgWorkspacesCard />

              <DashboardOnboardingChecklist
                onboarding={onboarding}
                onboardingProgress={onboardingProgress}
                onboardingExpanded={onboardingExpanded}
                setOnboardingExpanded={setOnboardingExpanded}
                toggleOnboardingStep={toggleOnboardingStep}
                dismissOnboarding={dismissOnboarding}
                restoreChecklist={restoreChecklist}
                selectedTrust={selectedTrust}
              />

              {/* Pending Quarterly Draft Hero */}
              {dashboard?.pending_quarterly_draft && (
                <div className="mb-6 card-trust border-l-4 border-l-gold bg-gold/5" data-testid="quarterly-draft-hero">
                  <div className="flex items-center justify-between p-4">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 bg-gradient-to-br from-gold/20 to-navy/10 flex items-center justify-center">
                        <FileText className="w-5 h-5 text-gold" />
                      </div>
                      <div>
                        <h3 className="font-serif text-lg text-navy">
                          Your {dashboard.pending_quarterly_draft.quarter} minutes are drafted
                        </h3>
                        <p className="text-sm text-muted-foreground">Review and finalize when ready</p>
                      </div>
                    </div>
                    <Link
                      to={dashboard.pending_quarterly_draft.review_link}
                      className="btn btn-primary btn-sm"
                    >
                      Review now <ArrowRight className="w-4 h-4 inline ml-1" />
                    </Link>
                  </div>
                </div>
              )}

              <DashboardTodaysFocus
                insights={insights}
                healthScore={healthScore}
                dismissInsight={dismissInsight}
                nextAction={nextAction}
                trustId={selectedTrust?.trust_id}
              />

              <DashboardWeeklyBriefing
                weeklyBriefing={weeklyBriefingDismissed ? [] : weeklyBriefing}
                insights={insights}
                onDismiss={() => setWeeklyBriefingDismissed(true)}
              />

              <DashboardTaxCalendar
                selectedTrust={selectedTrust}
                taxDeadlines={taxDeadlines}
                taxDeadlinesLoading={taxDeadlinesLoading}
              />

              {/* Banking Summary + Spending Threshold Cards */}
              {selectedTrust && (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mb-8" data-testid="banking-cards-row">
                  <BankingSummaryCard />
                  <SpendingThresholdCard />
                </div>
              )}

              {/* Top Row - Governance Score & Quick Actions */}
              <div className="grid grid-cols-1 xl:grid-cols-3 gap-6 mb-8">
                <DashboardHealthScoreCard
                  dashboard={dashboard}
                  selectedTrust={selectedTrust}
                  healthScore={healthScore}
                  isNewTrust={isNewTrust}
                />
                <DashboardQuickActionsCard stats={stats} navigate={navigate} />
                <DashboardTrustAdminCard />
              </div>

              <DashboardRecentActivity activities={activities} stats={stats} />
            </>
          )}
        </div>
      </main>
      <MobileBottomNav />

      {/* Review prompt — triggers when onboarding is complete or dismissed */}
      <ReviewPromptModal show={showReviewPrompt} />

      {/* Feedback prompt — triggers after 3rd minutes entry created */}
      <FeedbackPromptModal show={showFeedbackPrompt} />
    </div>
  );
}
