import { useState, useEffect, useRef } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '@/context/AuthContext';
import { Sidebar } from '@/components/Sidebar';
import { MobileBottomNav } from '@/components/MobileBottomNav';
import { Button } from '@/components/ui/button';
import { fetchWithAuth } from '@/utils/api';
import {
  CreditCard,
  ArrowLeft,
} from 'lucide-react';
import { toast } from 'sonner';
import { showError } from '@/utils/errors';
import PageHeader from '@/components/PageHeader';
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent,
  AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from '@/components/ui/alert-dialog';

// Extracted pricing config + components (frontend/src/pages/billing/)
import { TIERS, WINGPOINT_TIER, planDisplayName, tierPriceFor } from './billing/pricingConfig';
import PlanCard from './billing/PlanCard';
import WingPointPlanCard from './billing/WingPointPlanCard';
import BillingPeriodToggle from './billing/BillingPeriodToggle';
import WingPointBanners from './billing/WingPointBanners';
import WingPointMemberBenefits from './billing/WingPointMemberBenefits';
import SubscriptionStatusCard from './billing/SubscriptionStatusCard';
import TierChangeSection from './billing/TierChangeSection';
import BillingFAQ from './billing/BillingFAQ';
import CancelFlowModal from '@/components/billing/CancelFlowModal';

// Pre-cancel discoverability note — informational only, no purchase button.
// Placed in the billing info area per Jeff's visibility requirement.
function RecordsRepositoryNote() {
  return (
    <div
      className="mt-6 p-4 border border-navy/15 bg-navy/5"
      data-testid="records-repository-note"
    >
      <p className="text-sm text-muted-foreground">
        <span className="font-medium text-navy">Records Repository</span> — keep your trust records
        archived, searchable, and exportable even after your trust dissolves. This option becomes
        available when you cancel your subscription.
      </p>
    </div>
  );
}

export default function BillingPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const { user, loadSubscriptionState, selectedTrust } = useAuth();
  const [subscription, setSubscription] = useState(null);
  const [loading, setLoading] = useState(true);
  const [processing, setProcessing] = useState(false);
  const [actionLoading, setActionLoading] = useState(null);
  const [cancelModalOpen, setCancelModalOpen] = useState(false);
  // Parked change-plan request for the confirm dialog (UI standard — the tier
  // card CTA opens modal confirmation instead of a browser prompt).
  const [planConfirm, setPlanConfirm] = useState(null); // { planId, period }
  // Phase 3: billing period toggle for the no-subscription plan picker
  // Default to 'annual' — shows the cheapest monthly amount with total annual savings.
  const [pickerBillingPeriod, setPickerBillingPeriod] = useState('annual');
  const [changePlanBillingPeriod, setChangePlanBillingPeriod] = useState('annual');
  // WingPoint billing-period switch preview (fetched before confirmation)
  const [planPreview, setPlanPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState(null);

  // WingPoint flow: ?plan=XX triggers auto-scroll + highlight on the matching
  // tier card; ?action=upgrade shows a contextual banner at the top.
  const targetPlan = searchParams.get('plan');
  const actionParam = searchParams.get('action');
  const wpParam = searchParams.get('wp');
  // WingPoint contextual banners should show for WingPoint customers regardless
  // of how they arrive. Only the account flag (user.is_wingpoint) drives this —
  // the ?wp=1 URL param is NOT trusted so non-WingPoint users cannot craft the
  // URL to trigger WingPoint banners. The wpParam variable is retained for
  // other/provisioning uses but does not affect isWp.
  const isWp = user?.is_wingpoint === true;
  const planCardRefs = useRef({});

  const registerCardRef = (tierId) => (el) => { planCardRefs.current[tierId] = el; };

  useEffect(() => {
    loadSubscription();
    
    // Check for payment verification
    const sessionId = searchParams.get('session_id');
    if (sessionId) {
      verifyPayment(sessionId);
    }
  }, [searchParams]);

  // Auto-scroll to the target plan card once data has loaded and the card
  // is present in the DOM.  Runs whenever loading flips to false or the
  // target plan param changes.
  useEffect(() => {
    if (!loading && targetPlan && planCardRefs.current[targetPlan]) {
      planCardRefs.current[targetPlan].scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [loading, targetPlan]);

  const loadSubscription = async () => {
    setLoading(true);
    try {
      const response = await fetchWithAuth('/subscription');
      if (response.ok) {
        const data = await response.json();
        setSubscription(data);
        if (data?.billing_period) {
          setChangePlanBillingPeriod(data.billing_period);
        }
      }
    } catch (error) {
      console.error('Failed to load subscription:', error);
    } finally {
      setLoading(false);
    }
  };

  const verifyPayment = async (sessionId) => {
    setProcessing(true);
    try {
      const response = await fetchWithAuth(`/subscription/verify-payment?session_id=${sessionId}`);
      if (response.ok) {
        const data = await response.json();
        if (data.status === 'success') {
          toast.success('Payment successful! Your subscription is now active.');
          loadSubscription();
          navigate('/settings/billing', { replace: true });
        }
      }
    } catch (error) {
      console.error('Payment verification failed:', error);
    } finally {
      setProcessing(false);
    }
  };

  const handleSubscribe = async (planId, period = 'monthly') => {
    setProcessing(true);
    try {
      const currentUrl = window.location.origin;
      const checkoutData = {
        plan_type: planId,
        billing_period: period,
        success_url: `${currentUrl}/dashboard?welcome=true`,
        cancel_url: `${currentUrl}/settings/billing`
      };
      
      // Add Rewardful referral ID for affiliate tracking
      if (typeof window !== 'undefined' && window.Rewardful && window.Rewardful.referral) {
        checkoutData.referral_id = window.Rewardful.referral;
      }
      
      const response = await fetchWithAuth('/subscription/create-checkout', {
        method: 'POST',
        body: JSON.stringify(checkoutData)
      });
      
      if (response.ok) {
        const data = await response.json();
        window.location.href = data.checkout_url;
      } else {
        showError(toast, new Error('Checkout session could not be started. Please try again or contact support@trustoffice.app.'), { operation: 'create_checkout', page: 'Billing' });
        setProcessing(false);
      }
    } catch (error) {
      showError(toast, error, { operation: 'create_checkout', page: 'Billing' });
      setProcessing(false);
    }
  };

  // The confirmation copy for a parked plan change: the exact string the old
  // browser confirm composed, including the legacy-rate warning (verbatim).
  const planChangeMessage = (planId, period = 'monthly') => {
    const legacyWarning = subscription?.is_legacy_price
      ? `\n\n⚠️ You're on a grandfathered rate. Changing plans (including switching billing period) ENDS that rate — your subscription will bill at the current listed price for ${planDisplayName(planId)}. Your rate is only protected if you keep your current plan.`
      : '';
    return `Change your plan to ${planDisplayName(planId)} (${period})? Your billing will be prorated for the remainder of your current cycle.${legacyWarning}`;
  };

  // Fetch preview for same-plan billing-period switch before confirmation
  const previewAbortRef = useRef(null);

  const fetchPlanPreview = async (planId, period) => {
    // Abort any in-flight preview request
    if (previewAbortRef.current) {
      previewAbortRef.current.abort();
    }
    const controller = new AbortController();
    previewAbortRef.current = controller;

    setPreviewLoading(true);
    setPreviewError(null);
    try {
      const response = await fetchWithAuth('/subscription/change-plan-preview', {
        method: 'POST',
        body: JSON.stringify({ plan_type: planId, billing_period: period }),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return; // ignore stale
      if (response.ok) {
        const data = await response.json();
        setPlanPreview(data);
      } else {
        const err = await response.json();
        setPreviewError(err.detail || 'Could not load preview.');
        setPlanPreview(null);
      }
    } catch (error) {
      if (error.name === 'AbortError') return;
      setPreviewError('Could not load preview. Please try again.');
      setPlanPreview(null);
    } finally {
      setPreviewLoading(false);
    }
  };

  // Phase 3: change-plan endpoint for tier upgrades/downgrades.
  // Body: { plan_type, billing_period }. Used by the existing-subscription
  // "Change Plan" buttons rendered for each tier card below. The buttons park
  // the request in planConfirm; the AlertDialog at the end of the page resumes
  // it (UI standard — modal confirm, no browser prompt). The guard keeps the
  // old pre-confirm no-op semantics when nothing is parked.
  const handleChangePlan = async (planId, period = 'monthly') => {
    if (!planConfirm) return;
    setPlanConfirm(null);
    setActionLoading('change-plan');
    try {
      // Include preview_token for same-plan billing-period switches
      const isSamePlan = subscription?.plan_type === planId;
      const body = {
        plan_type: planId,
        billing_period: period,
        ...(isSamePlan && planPreview?.preview_token ? { preview_token: planPreview.preview_token } : {}),
      };
      const response = await fetchWithAuth('/subscription/change-plan', {
        method: 'POST',
        body: JSON.stringify(body)
      });
      if (response.ok) {
        const data = await response.json();
        toast.success(data.message || `Plan changed to ${planDisplayName(planId)}.`);
        await loadSubscriptionState(user?.email);
        await loadSubscription();
      } else {
        const error = await response.json();
        showError(toast, new Error(error.detail || 'Could not change plan. Please try again or contact support@trustoffice.app.'), { operation: 'change_plan', page: 'Billing' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'change_plan', page: 'Billing' });
    } finally {
      setActionLoading(null);
    }
  };

  const handleCancelClick = () => {
    setCancelModalOpen(true);
  };

  const handleCancelComplete = async () => {
    // Reload subscription state after the modal drives the final cancel.
    try {
      await loadSubscription();
    } catch {
      // loadSubscription handles its own errors.
    }
  };

  const handleReactivate = async () => {
    setActionLoading('reactivate');
    try {
      const response = await fetchWithAuth('/subscription/reactivate', { method: 'POST' });
      if (response.ok) {
        const data = await response.json();
        toast.success(data.message);
        await loadSubscriptionState(user?.email);
        await loadSubscription();
      } else {
        const error = await response.json();
        showError(toast, new Error(error.detail || 'Could not reactivate subscription. Please try again or contact support@trustoffice.app.'), { operation: 'reactivate_subscription', page: 'Billing' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'reactivate_subscription', page: 'Billing' });
    } finally {
      setActionLoading(null);
    }
  };

  const handleManageBilling = async () => {
    setActionLoading('portal');
    try {
      const currentUrl = window.location.origin;
      const response = await fetchWithAuth('/subscription/create-portal', {
        method: 'POST',
        body: JSON.stringify({
          return_url: `${currentUrl}/settings/billing`
        })
      });
      
      if (response.ok) {
        const data = await response.json();
        window.location.href = data.portal_url;
      } else {
        const error = await response.json();
        showError(toast, new Error(error.detail || 'Could not open billing portal. Please try again or contact support@trustoffice.app.'), { operation: 'billing_portal', page: 'Billing' });
      }
    } catch (error) {
      showError(toast, error, { operation: 'billing_portal', page: 'Billing' });
    } finally {
      setActionLoading(null);
    }
  };

  const formatDate = (isoString) => {
    if (!isoString) return null;
    const date = new Date(isoString);
    return date.toLocaleDateString('en-US', { 
      year: 'numeric', 
      month: 'long', 
      day: 'numeric' 
    });
  };

  // ── Derived subscription predicates ──────────────────────────
  const isFreePlan = subscription?.plan_type === 'forever_free' || subscription?.plan_type === 'trial' || subscription?.plan_type === 'none' || subscription?.plan_type === 'free';
  const isActivePaidSubscription = subscription?.status === 'active' && !isFreePlan;
  const isCanceling = subscription?.cancel_at_period_end;

  // Trust count used for plan eligibility graying.
  // Prefer subscription.trust_count (synced with the plan), fall back to user.trust_count.
  const userTrustCount = subscription?.trust_count ?? user?.trust_count ?? 0;

  // Phase 3: tier-aware upgrade logic.
  // The backend now returns plan_type as trustee/estate/advisor, with
  // billing_period as monthly/annual. Legacy monthly/annual subscribers are
  // grandfathered as Trustee. canUpgrade is true whenever there's a higher
  // tier available (or an Estate/Advisor user can switch to annual billing).
  const currentPlanType = subscription?.plan_type;
  // Normalize legacy plan types to the Trustee tier for tier comparison.
  const normalizedPlanType =
    currentPlanType === 'monthly' || currentPlanType === 'annual' ? 'trustee' : currentPlanType;
  const currentTierIndex = TIERS.findIndex((t) => t.id === normalizedPlanType);
  const currentBillingPeriod = subscription?.billing_period || 'monthly';
  const isLegacyPlan = currentPlanType === 'monthly' || currentPlanType === 'annual';
  const legacyTrustLimit = subscription?.legacy_trust_limit;
  const isGrandfathered = isLegacyPlan && legacyTrustLimit != null;

  // There are higher tiers available OR same tier with a different billing
  // period (e.g. switch from monthly to annual).
  const canUpgrade =
    isActivePaidSubscription &&
    !isCanceling &&
    (currentTierIndex < TIERS.length - 1 || currentBillingPeriod === 'monthly');

  // Shared ref-callback factory for plan/tier cards.
  const tierCardRef = (tierId) => registerCardRef(tierId);

  return (
    <div className="main-layout" data-testid="billing-page">
      <Sidebar />
      <main className="main-content dot-grid">
        <div className="page-container max-w-4xl">
          {/* WingPoint contextual banners (upgrade / resubscribe / update_payment) */}
          <WingPointBanners actionParam={actionParam} isWp={isWp} />

          {/* Back Button */}
          <Button 
            onClick={() => navigate('/settings')}
            variant="ghost"
            className="mb-4 text-navy hover:text-navy/70"
            data-testid="back-to-settings-btn"
          >
            <ArrowLeft className="w-4 h-4 mr-2" /> Back to Settings
          </Button>

          {/* Page Header */}
          <PageHeader
            title="Billing & Subscription"
            subtitle="Manage your subscription, billing history, and payment methods — upgrade, downgrade, or cancel at any time"
            help={{
              items: [
                { text: 'Manage your subscription plan, billing history, and payment methods' },
                { text: 'Upgrade, downgrade, or cancel your plan at any time' },
                { text: 'View invoices and payment receipts' },
              ],
              taPrompt: 'Help me understand the Billing page and my subscription options',
            }}
          />

          {isWp && <WingPointMemberBenefits isActivePaidSubscription={isActivePaidSubscription} />}

          {loading ? (
            <div className="card-trust corner-mark">
              <div className="skeleton h-32 w-full"></div>
            </div>
          ) : !subscription ? (
            /* Designed empty state — no subscription data loaded, show plans below */
            <>
            <div className="card-trust corner-mark" data-testid="billing-empty-state">
              <div className="flex flex-col items-center justify-center py-16 text-center">
                <div className="w-16 h-16 flex items-center justify-center bg-navy/5 mb-4">
                  <CreditCard className="w-8 h-8 text-navy/40" />
                </div>
                <h2 className="font-serif text-2xl text-navy mb-2">No Billing Information Yet</h2>
                <p className="text-sm text-muted-foreground max-w-md mb-6">
                  You don't have a subscription or billing history yet. Choose a plan below to unlock
                  full access to TrustOffice's trust governance tools, priority support, and PDF generation.
                </p>
                <Button
                  onClick={() => {
                    const plansSection = document.querySelector('[data-testid="plan-card-trustee"]');
                    if (plansSection) plansSection.scrollIntoView({ behavior: 'smooth' });
                  }}
                  className="btn-primary"
                  data-testid="view-plans-btn"
                >
                  <CreditCard className="w-4 h-4 mr-2" />
                  View Plans
                </Button>
              </div>
            </div>
            {/* Pricing Plans for no-subscription state */}
            {user?.is_wingpoint ? (
              /* WingPoint customers: two-option purchase section ($79 Trustee + $99 WingPoint) */
              <WingPointPlanCard
                onSubscribe={handleSubscribe}
                processing={processing}
                isTargetPlan={targetPlan}
                registerCardRef={registerCardRef}
                userTrustCount={userTrustCount}
              />
            ) : (
              /* Non-WingPoint: standard 3-tier picker */
              <>
                <h3 className="font-serif text-xl text-navy mb-4">Choose a Plan</h3>
                <BillingPeriodToggle value={pickerBillingPeriod} onChange={setPickerBillingPeriod} />
                <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-8">
                  {TIERS.map(tier => (
                    <PlanCard
                      key={tier.id}
                      tier={tier}
                      billingPeriod={pickerBillingPeriod}
                      onSubscribe={handleSubscribe}
                      processing={processing}
                      isTargetPlan={targetPlan === tier.id}
                      cardRef={tierCardRef(tier.id)}
                      userTrustCount={userTrustCount}
                    />
                  ))}
                </div>
              </>
            )}
            </>
          ) : (
            <>
              {/* Current Subscription Status */}
              <SubscriptionStatusCard
                subscription={subscription}
                isFreePlan={isFreePlan}
                isActivePaidSubscription={isActivePaidSubscription}
                isCanceling={isCanceling}
                isGrandfathered={isGrandfathered}
                legacyTrustLimit={legacyTrustLimit}
                isLegacyPrice={subscription?.is_legacy_price === true}
                normalizedPlanType={normalizedPlanType}
                canUpgrade={canUpgrade}
                formatDate={formatDate}
                actionLoading={actionLoading}
                onReactivate={handleReactivate}
                onManageBilling={handleManageBilling}
                onCancel={handleCancelClick}
              />

              {/* Records Repository discoverability note (pre-cancel visibility) */}
              <RecordsRepositoryNote />

              {/* Phase 3: Tier change section for active paid subscriptions. */}
              {isActivePaidSubscription && !isCanceling && (
                <TierChangeSection
                  billingPeriod={changePlanBillingPeriod}
                  onBillingPeriodChange={setChangePlanBillingPeriod}
                  normalizedPlanType={normalizedPlanType}
                  currentTierIndex={currentTierIndex}
                  currentBillingPeriod={currentBillingPeriod}
                  targetPlan={targetPlan}
                  onChangePlan={(planId, period) => {
                    setPlanConfirm({ planId, period });
                    if (planId === 'wingpoint' && subscription?.plan_type === 'wingpoint') {
                      fetchPlanPreview(planId, period);
                    }
                  }}
                  actionLoading={actionLoading}
                  cardRef={tierCardRef}
                  userTrustCount={userTrustCount}
                  isLegacyPrice={subscription?.is_legacy_price === true}
                  isWingPointMember={isWp}
                />
              )}

              {/* Pricing Plans — Show for free plan, expired, or non-active subscriptions */}
              {(isFreePlan || !isActivePaidSubscription) && (
                user?.is_wingpoint ? (
                  /* WingPoint customers: two-option purchase section ($79 Trustee + $99 WingPoint) */
                  <WingPointPlanCard
                    onSubscribe={handleSubscribe}
                    processing={processing}
                    isTargetPlan={targetPlan}
                    registerCardRef={registerCardRef}
                    userTrustCount={userTrustCount}
                  />
                ) : (
                  /* Non-WingPoint: standard 3-tier picker */
                  <>
                    <h3 className="font-serif text-xl text-navy mb-4">Choose a Plan</h3>
                    <BillingPeriodToggle value={pickerBillingPeriod} onChange={setPickerBillingPeriod} />
                    <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-8">
                      {TIERS.map(tier => (
                        <PlanCard
                          key={tier.id}
                          tier={tier}
                          billingPeriod={pickerBillingPeriod}
                          onSubscribe={handleSubscribe}
                          processing={processing}
                          cardRef={tierCardRef(tier.id)}
                          userTrustCount={userTrustCount}
                        />
                      ))}
                    </div>
                  </>
                )
              )}

              <BillingFAQ />
            </>
          )}
        </div>
      </main>
      <MobileBottomNav />
      <CancelFlowModal
        open={cancelModalOpen}
        onOpenChange={setCancelModalOpen}
        trustId={selectedTrust?.trust_id}
        userEmail={user?.email}
        loadSubscriptionState={loadSubscriptionState}
        onComplete={handleCancelComplete}
      />
      {/* Change-plan confirmation (AlertDialog per UI standard): the tier-card
          CTA parks {planId, period} here; Cancel, Esc, or an outside click
          aborts it — the same no-op semantics as the old browser prompt. The
          description is exactly the string the browser prompt used to show. */}
      <AlertDialog open={!!planConfirm} onOpenChange={(open) => { if (!open) { setPlanConfirm(null); setPlanPreview(null); setPreviewError(null); if (previewAbortRef.current) { previewAbortRef.current.abort(); previewAbortRef.current = null; } } }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Change Your Plan</AlertDialogTitle>
            <AlertDialogDescription>
              {planConfirm ? planChangeMessage(planConfirm.planId, planConfirm.period) : ''}
              {/* WingPoint billing-period switch preview details */}
              {planConfirm?.planId === 'wingpoint' && subscription?.plan_type === 'wingpoint' && (
                <div className="mt-4 space-y-2" data-testid="wp-preview-section">
                  {previewLoading && (
                    <p className="text-sm text-muted-foreground flex items-center gap-2">
                      <span className="inline-block w-4 h-4 border-2 border-navy/30 border-t-navy rounded-full animate-spin" />
                      Calculating proration…
                    </p>
                  )}
                  {previewError && (
                    <p className="text-sm text-error" data-testid="wp-preview-error">{previewError}</p>
                  )}
                  {planPreview && (
                    <div className="p-3 bg-subtle-bg border border-border rounded-sm" data-testid="wp-preview-details">
                      <p className="text-sm font-medium text-navy">
                        {planPreview.amount_due_now_cents < 0 ? 'Credit applied: ' : 'Amount due now: '}
                        <span className="font-mono">${Math.abs(planPreview.amount_due_now_cents / 100).toFixed(2)}</span>
                      </p>
                      {planPreview.next_renewal_price_cents > 0 && (
                        <p className="text-sm text-muted-foreground">
                          Next renewal: <span className="font-mono">${(planPreview.next_renewal_price_cents / 100).toFixed(2)}/{planConfirm?.period || 'year'}</span>
                        </p>
                      )}
                      {planPreview.proration_credit_cents > 0 && (
                        <p className="text-sm text-muted-foreground">
                          Proration credit: <span className="font-mono">${(planPreview.proration_credit_cents / 100).toFixed(2)}</span>
                        </p>
                      )}
                      <p className="text-xs text-muted-foreground mt-2">
                        {planPreview.explanation}
                      </p>
                    </div>
                  )}
                </div>
              )}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel data-testid="plan-confirm-cancel">Cancel</AlertDialogCancel>
            <AlertDialogAction
              data-testid="plan-confirm-confirm"
              className="btn-primary"
              disabled={previewLoading || !!previewError || (planConfirm?.planId === 'wingpoint' && subscription?.plan_type === 'wingpoint' && !planPreview?.preview_token)}
              onClick={(e) => {
                e.preventDefault();
                handleChangePlan(planConfirm?.planId, planConfirm?.period);
              }}
            >
              Confirm
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}