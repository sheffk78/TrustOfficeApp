import React, { useEffect, useRef } from 'react';
import { ArrowRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { wingPointPurchaseParams, wingPointAuthRoute, wingPointPricingRoute, stashWingPointPurchaseResume, hasCompleteConnectContext } from '@/utils/wingpointPurchase';

// One plan choice + one cadence choice + one CTA. URL + session state are
// updated together, so the explicit selection cannot be overwritten by auth.
export default function WingPointActivationSelector({ user, searchParams, targetPlan, billingHint, loading, onCheckout, navigate }) {
  const wingPointPlan = targetPlan === 'wingpoint_trustee' ? 'wingpoint_trustee' : 'wingpoint';
  const wingPointPeriod = billingHint === 'annual' ? 'annual' : 'monthly';
  const isTrustee = wingPointPlan === 'wingpoint_trustee';
  const isAnnual = wingPointPeriod === 'annual';
  const planLabel = isTrustee ? 'Trustee — One Trust' : 'WingPoint Special — Unlimited Trusts';
  const price = isTrustee
    ? (isAnnual ? '$758/year ($63.17/month equivalent)' : '$79/month')
    : (isAnnual ? '$948/year ($79/month equivalent)' : '$99/month');
  const hasConnect = hasCompleteConnectContext(searchParams);
  const planRefs = useRef([]);
  const pendingPlanFocus = useRef(null);
  useEffect(() => {
    if (pendingPlanFocus.current === null) return;
    planRefs.current[pendingPlanFocus.current]?.focus();
    pendingPlanFocus.current = null;
  }, [wingPointPlan]);
  const handlePlanKeyDown = (event, index) => {
    const direction = {
      ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1,
    }[event.key];
    let nextIndex;
    if (direction) nextIndex = (index + direction + 2) % 2;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = 1;
    else return;
    event.preventDefault();
    const nextPlan = nextIndex === 0 ? 'wingpoint_trustee' : 'wingpoint';
    pendingPlanFocus.current = nextIndex;
    select(nextPlan);
  };
  const select = (nextPlan = wingPointPlan, nextBilling = wingPointPeriod) => {
    const params = wingPointPurchaseParams(searchParams);
    params.set('wp', '1'); params.set('action', 'subscribe');
    params.set('plan', nextPlan); params.set('billing', nextBilling);
    stashWingPointPurchaseResume(params);
    navigate(wingPointPricingRoute(params));
  };
  const checkout = () => {
    const params = wingPointPurchaseParams(searchParams);
    params.set('wp', '1'); params.set('action', 'subscribe');
    params.set('plan', wingPointPlan); params.set('billing', wingPointPeriod);
    stashWingPointPurchaseResume(params);
    if (user) onCheckout(wingPointPlan, wingPointPeriod);
    else navigate(wingPointAuthRoute(params));
  };
  return (
    <section className="pb-8 px-4 sm:px-8 pt-2" data-testid="wp-preselected-card">
      <div className="max-w-3xl mx-auto card-trust corner-mark p-5 sm:p-8 border border-border">
        <fieldset className="mb-6">
          <legend className="text-sm font-medium text-navy mb-2">1. Choose number of trusts</legend>
          <div className="grid sm:grid-cols-2 gap-3" role="radiogroup" aria-label="Number of trusts">
          <button ref={(element) => { planRefs.current[0] = element; }} type="button" role="radio" aria-checked={isTrustee} tabIndex={isTrustee ? 0 : -1}
            onClick={() => select('wingpoint_trustee')} onKeyDown={(event) => handlePlanKeyDown(event, 0)}
            className={`min-h-28 p-4 border-2 text-left ${isTrustee ? 'border-navy bg-navy/5' : 'border-border bg-surface'}`} data-testid="wp-plan-single-trust">
            <span className="block text-lg font-serif font-semibold text-navy">Trustee — One Trust</span>
            <span className="block text-sm text-muted-foreground mb-2">Manage one trust with the core governance tools.</span>
            <span className="block font-mono text-navy">$79/month or $758/year</span>
            <span className="block text-xs text-muted-foreground mt-1">Annual = $63.17/month equivalent.</span>
          </button>
          <button ref={(element) => { planRefs.current[1] = element; }} type="button" role="radio" aria-checked={!isTrustee} tabIndex={!isTrustee ? 0 : -1}
            onClick={() => select('wingpoint')} onKeyDown={(event) => handlePlanKeyDown(event, 1)}
            className={`min-h-28 p-4 border-2 text-left ${!isTrustee ? 'border-gold bg-gold/10' : 'border-border bg-surface'}`} data-testid="wp-plan-unlimited">
            <span className="block text-lg font-serif font-semibold text-navy">WingPoint Special — Unlimited Trusts</span>
            <span className="block text-sm text-muted-foreground mb-2">Manage unlimited trusts with the same core governance tools.</span>
            <span className="block font-mono text-navy">$99/month or $948/year</span>
            <span className="block text-xs text-muted-foreground mt-1">Annual = $79/month equivalent.</span>
          </button>
          </div>
        </fieldset>
        <fieldset className="mb-6">
          <legend className="text-sm font-medium text-navy mb-2">2. Choose billing frequency</legend>
          <div className="inline-flex min-h-12 bg-subtle-bg border border-border p-1" role="group" aria-label="Billing frequency">
            <Button type="button" variant="ghost" onClick={() => select(wingPointPlan, 'monthly')} aria-pressed={!isAnnual} className={`min-h-11 px-5 ${!isAnnual ? 'bg-navy text-white' : 'text-muted-foreground'}`} data-testid="wp-cadence-monthly">Monthly</Button>
            <Button type="button" variant="ghost" onClick={() => select(wingPointPlan, 'annual')} aria-pressed={isAnnual} className={`min-h-11 px-5 ${isAnnual ? 'bg-navy text-white' : 'text-muted-foreground'}`} data-testid="wp-cadence-annual">Annual <span className="ml-1">Save with annual</span></Button>
          </div>
        </fieldset>
        <div className="border border-border bg-subtle-bg p-4 mb-5" aria-live="polite" data-testid="wp-selection-summary">
          <p className="font-mono text-xs uppercase tracking-wider text-muted-foreground">Your selection</p>
          <p className="text-xl font-serif font-semibold text-navy mt-1">{planLabel} · {isAnnual ? 'Annual' : 'Monthly'}</p>
          <p className="font-mono text-2xl text-navy mt-1">{price}</p>
          <p className="text-sm text-muted-foreground mt-1">{isAnnual ? 'One annual charge. Cancel before renewal to avoid the next annual charge.' : 'Charged monthly. Cancel anytime.'}</p>
        </div>
        <Button onClick={checkout} disabled={loading !== null} className="w-full btn-primary text-base sm:text-lg py-6 min-h-12" data-testid="wp-confirm-plan-btn">
          {loading ? 'Opening secure checkout…' : (user ? 'Continue to secure checkout' : 'Create account or sign in')}
          <ArrowRight className="w-5 h-5 ml-2" />
        </Button>
        <p className="text-center text-sm text-muted-foreground mt-3">Your plan and billing selection are saved through account creation or sign-in. You can review before paying.</p>
        {!user && !hasConnect && <p className="text-center text-sm text-navy mt-3" data-testid="wp-connect-context-note">New to TrustOffice? Use your secure WingPoint activation link to create an account. Returning members can sign in here.</p>}
      </div>
    </section>
  );
}
