import { useState, useEffect, useRef } from 'react';
import { useAuth } from '@/context/AuthContext';
import { fetchWithAuth } from '@/utils/api';
import { toast } from 'sonner';
import { showError } from '../../utils/errors';
import { trackPurchaseConversion } from '@/utils/analytics';
import { useSearchParams } from 'react-router-dom';

/**
 * Custom hook that encapsulates all dashboard data fetching and state.
 * Handles: dashboard data, tax deadlines, weekly briefing, onboarding,
 * WingPoint welcome modal, and dismissible upgrade banner.
 */
export function useDashboardData() {
  const { user, selectedTrust, trusts, trustsLoading, loadTrusts, seedDemoData, subscription } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();

  const [dashboard, setDashboard] = useState(null);
  const [loading, setLoading] = useState(true);
  const [weeklyBriefing, setWeeklyBriefing] = useState(null);

  // Onboarding accordion expansion state.
  // Mobile (2026-10-01, Jeff): phones default COLLAPSED — the expanded
  // checklist ate ~77% of the viewport (640px of 829px); desktop keeps
  // EXPANDED so new users still see Getting Started up front.
  const [onboardingExpanded, setOnboardingExpanded] = useState(
    () => (typeof window !== 'undefined' && window.innerWidth >= 768)
  );

  // Tax Calendar dashboard state
  const [taxDeadlines, setTaxDeadlines] = useState([]);
  const [taxDeadlinesLoading, setTaxDeadlinesLoading] = useState(false);

  // Dismissible upgrade banner state
  const [upgradeBannerDismissed, setUpgradeBannerDismissed] = useState(false);

  // WingPoint welcome modal state
  const [showWpWelcome, setShowWpWelcome] = useState(false);
  const [wpBannerVisible, setWpBannerVisible] = useState(false);

  // Show welcome toast after successful purchase
  useEffect(() => {
    if (searchParams.get('welcome') === 'true') {
      toast.success('Welcome to TrustOffice!', {
        description: 'Your subscription is now active. Let\'s get your trust organized.',
        duration: 6000
      });

      // Track purchase conversion for Google Ads + GA4
      trackPurchaseConversion({
        plan_type: user?.subscription?.plan_type || 'trustee',
        billing_period: user?.subscription?.billing_period || 'monthly',
        transaction_id: searchParams.get('session_id') || `checkout_${Date.now()}`,
      });

      // Remove the query param to prevent showing again on refresh
      searchParams.delete('welcome');
      setSearchParams(searchParams, { replace: true });
    }
  }, [searchParams, setSearchParams, user]);

  // WingPoint welcome modal — show ONLY for WingPoint-provisioned users
  // Triggered by ?wp=1 param (set by WingPoint redirect flow) or a wp_origin flag on the user
  useEffect(() => {
    const wpParam = searchParams.get('wp');
    const dismissed = localStorage.getItem('wp_welcome_dismissed');
    const isWpUser = user?.wp_origin === true || user?.wp_origin === 'true';

    if (wpParam === '1' || (isWpUser && !dismissed)) {
      setShowWpWelcome(true);
      setWpBannerVisible(false);
    } else if (isWpUser && dismissed) {
      setWpBannerVisible(true);
    }
  }, [searchParams, user]);

  useEffect(() => {
    if (trustsLoading) return;
    // P2a: invalidate every in-flight request that belonged to a previous
    // trust BEFORE issuing this trust's requests (see beginRequest below).
    trustSeq.current += 1;
    if (selectedTrust) {
      loadDashboardData();
      loadTaxDeadlines();
      loadWeeklyBriefing();
    } else {
      // No trust selected — stop loading to prevent blank screen
      setLoading(false);
    }
  }, [selectedTrust, trusts, trustsLoading]);

  // Stale-trust recovery (TICKET-20261001-CLIENT-GUARDS item 5): a 404
  // "Trust not found" from a trust-scoped read means the selected trust no
  // longer resolves under this session (deleted server-side, or cleared
  // between sessions). That is not an application bug — don't toast or
  // report it; reconcile the selection instead. AuthContext listens for
  // `trust_selection_invalidated`, re-runs the reconcile, and falls back to
  // a valid trust (or clears the selection cleanly).
  const reconcileStaleTrust = (status) => {
    const stillListed = (trusts || []).some(t => t && t.trust_id === selectedTrust?.trust_id);
    if (status === 404 && !stillListed) {
      window.dispatchEvent(new CustomEvent('trust_selection_invalidated'));
      return true;
    }
    return false;
  };

  // ─── P2a stale-RESPONSE guard ─────────────────────────────────────────
  // Distinct from stale SELECTION above: here the selection is valid, but a
  // slow response for trust A arrives AFTER the user switched to trust B.
  // Without a guard, A's late payload overwrites B's dashboard/deadlines/
  // briefing — the user sees another trust's numbers under B's name with no
  // error (same class of record-integrity failure as a deed filed under the
  // wrong trust). Pattern follows VaultPage's `cancelled` flag; a monotonic
  // per-loader sequence is used instead of an effect cleanup because these
  // loaders are ALSO invoked imperatively (e.g. dismissInsight -> reload), and
  // only "the newest request wins" covers both call paths.
  const reqSeq = useRef({ dashboard: 0, tax: 0, briefing: 0 });
  // Trust the latest committed switch belongs to; bumped on every change so a
  // response for a previous trust is dropped even if no new request was
  // issued for the new one (e.g. trustsLoading short-circuits the loader).
  const trustSeq = useRef(0);
  const beginRequest = (kind) => {
    const seq = ++reqSeq.current[kind];
    const tSeq = trustSeq.current;
    const isCurrent = () => seq === reqSeq.current[kind] && tSeq === trustSeq.current;
    return isCurrent;
  };

  const loadDashboardData = async () => {
    if (!selectedTrust) {
      setLoading(false);
      return;
    }

    const isCurrent = beginRequest('dashboard');
    setLoading(true);
    try {
      // Single unified API call with trust_id parameter
      const response = await fetchWithAuth(`/dashboard?trust_id=${selectedTrust.trust_id}`);
      if (!isCurrent()) return; // trust switched / superseded — drop late response
      if (response.ok) {
        const data = await response.json();
        if (!isCurrent()) return;
        setDashboard(data);
      } else {
        // Stale-selection self-heal first (no-op unless 404 + trust gone from
        // the fresh /trusts list); plain console.error otherwise.
        reconcileStaleTrust(response.status);
        console.error('Failed to load dashboard');
      }
    } catch (error) {
      if (!isCurrent()) return;
      console.error('Failed to load dashboard data:', error);
    } finally {
      if (isCurrent()) setLoading(false);
    }
  };

  // Load upcoming tax deadlines for dashboard widget
  const loadTaxDeadlines = async () => {
    if (!selectedTrust) return;
    if (selectedTrust.benevolence_enabled || ['508', '501c3'].includes(selectedTrust.tax_status)) {
      setTaxDeadlines([]);
      setTaxDeadlinesLoading(false);
      return;
    }
    const isCurrent = beginRequest('tax');
    setTaxDeadlinesLoading(true);
    try {
      const response = await fetchWithAuth(`/trusts/${selectedTrust.trust_id}/tax-calendar/upcoming?days=90`);
      if (!isCurrent()) return;
      if (response.ok) {
        const data = await response.json();
        if (!isCurrent()) return;
        setTaxDeadlines(data.upcoming || []);
      } else {
        reconcileStaleTrust(response.status);
      }
    } catch (error) {
      if (!isCurrent()) return;
      console.error('Failed to load tax deadlines:', error);
    } finally {
      if (isCurrent()) setTaxDeadlinesLoading(false);
    }
  };

  const loadWeeklyBriefing = async () => {
    if (!selectedTrust) return;
    const isCurrent = beginRequest('briefing');
    try {
      const response = await fetchWithAuth(`/ai/weekly-briefing?trust_id=${selectedTrust.trust_id}`);
      if (!isCurrent()) return;
      if (response.ok) {
        const data = await response.json();
        if (!isCurrent()) return;
        setWeeklyBriefing(data.briefing || []);
      } else {
        reconcileStaleTrust(response.status);
      }
    } catch (error) {
      if (!isCurrent()) return;
      // Silent fail — briefing is non-critical
      console.error('Failed to load weekly briefing:', error);
    }
  };

  const toggleOnboardingStep = async (field, currentValue) => {
    try {
      // The consolidated Trustee Roles step controls the required successor
      // setup flag. Preserve the optional/deferred protector decision.
      const update = field === 'trustee_roles'
        ? { successor_trustee_added: !currentValue }
        : { [field]: !currentValue };
      const res = await fetchWithAuth('/onboarding', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(update),
      });
      if (!res.ok) {
        toast.error('Failed to update. Please try again.');
        return;
      }
      // Update local state immediately
      setDashboard(prev => ({
        ...prev,
        onboarding_state: {
          ...prev.onboarding_state,
          ...(field === 'trustee_roles'
            ? { successor_trustee_added: !currentValue }
            : { [field]: !currentValue }),
        }
      }));
    } catch (error) {
      console.error('Failed to toggle onboarding step:', error);
      toast.error('Failed to update. Please try again.');
    }
  };

  const dismissOnboarding = async () => {
    try {
      const res = await fetchWithAuth('/onboarding/dismiss', { method: 'POST' });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        toast.error(errBody.detail || 'Failed to dismiss. Please try again.');
        return;
      }
      setDashboard(prev => ({
        ...prev,
        onboarding_state: { ...prev.onboarding_state, checklist_dismissed: true }
      }));
    } catch (error) {
      console.error('Failed to dismiss onboarding:', error);
      toast.error('Failed to dismiss. Please try again.');
    }
  };

  const dismissWpWelcome = () => {
    localStorage.setItem('wp_welcome_dismissed', 'true');
    setShowWpWelcome(false);
    setWpBannerVisible(true);
  };

  const goToTrustDocsFromWp = (navigate) => {
    localStorage.setItem('wp_welcome_dismissed', 'true');
    setShowWpWelcome(false);
    navigate('/vault');
  };

  const dismissInsight = async (criterionName) => {
    if (!selectedTrust) return;
    try {
      const response = await fetchWithAuth('/insights/dismiss', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          trust_id: selectedTrust.trust_id,
          criterion_name: criterionName
        })
      });
      if (response.ok) {
        toast.success('Recommendation dismissed');
        await loadDashboardData();
      } else {
        const data = await response.json();
        showError(toast, new Error(data.detail || 'Failed to dismiss'), { operation: 'dismiss', page: 'Dashboard' });
      }
    } catch (error) {
      console.error('Failed to dismiss insight:', error);
      showError(toast, error, { operation: 'dismiss', page: 'Dashboard' });
    }
  };

  const handleCreateDemo = async () => {
    setLoading(true);
    try {
      const result = await seedDemoData();
      if (result?.seeded) {
        toast.success('Demo data created successfully');
        await loadTrusts();
      } else {
        toast.info('You already have trusts. Demo data can only be created for new accounts.');
      }
    } catch (error) {
      console.error('Failed to create demo:', error);
      showError(toast, error, { operation: 'create', page: 'Dashboard' });
    } finally {
      setLoading(false);
    }
  };

  const restoreChecklist = async () => {
    try {
      const res = await fetchWithAuth('/onboarding/dismiss', { method: 'DELETE' });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        toast.error(errBody.detail || 'Failed to restore checklist.');
        return;
      }
      window.location.reload();
    } catch (error) {
      toast.error('Failed to restore checklist. Please try again.');
    }
  };

  return {
    user,
    selectedTrust,
    trusts,
    trustsLoading,
    loadTrusts,
    subscription,
    dashboard,
    setDashboard,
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
    loadDashboardData,
    toggleOnboardingStep,
    dismissOnboarding,
    dismissWpWelcome,
    goToTrustDocsFromWp,
    dismissInsight,
    handleCreateDemo,
    restoreChecklist,
  };
}